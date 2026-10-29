"""Backtest job: load data from the DB, prepare instruments, simulate, summarise, persist the run.

Every run stores its parameters (incl. the setup/risk config snapshot), a fingerprint of the price data it used,
the split boundaries, the summary, and every trade - so any reported number can be traced and reproduced."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable

import pandas as pd

from mint import __version__
from mint.backtest import engine, metrics
from mint.config import load_config
from mint.pipeline.ingest import BENCHMARK_ID
from mint.storage import repo
from mint.storage.db import connect

CAVEATS = [
    "Survivorship bias: the universe is TODAY's index constituents applied to the past. Stocks that fell out of the "
    "index (often after declines) are missing, which flatters trend/breakout rules. Treat edges as upper bounds.",
    "Prices are Yahoo split-adjusted closes; dividends are not added to returns (slightly conservative). "
    "Unadjusted demergers create artificial gaps (trades near them are counted in 'with_discontinuity').",
    "Signals fire at the close; entry is the next session's open. Same-bar stop/target ties count as stops.",
    "Costs: Indian delivery charges + slippage (config risk.costs, risk.slippage_bps). Liquidity filter uses "
    "nominal ₹ thresholds over 10 years.",
    "Rules were fixed before this data was examined (iteration 1 config); no parameters were tuned on it. "
    "Train/validation/test splits are reported so future tuning can be confined to 'train'.",
    "Overlapping trades are correlated; CIs use a bootstrap clustered by signal month, but remain approximate.",
]


def run_backtest(index: str | None = None, max_hold: int = 40, entry: str = "next_open", baseline_samples: int = 5,
                 seed: int = 7, start: str | None = None, end: str | None = None,
                 echo: Callable[[str], None] | None = print, persist: bool = True, cost_free: bool = False) -> dict:
    """cost_free=True zeroes charges and slippage: a diagnostic for raw signal quality, never a tradable result."""
    cfg = load_config()
    risk_cfg = dict(cfg["risk"])
    if cost_free:
        risk_cfg["costs"] = {k: 0.0 for k in risk_cfg.get("costs", {})}
        risk_cfg["slippage_bps"] = 0.0
    params = engine.BacktestParams(index=index or cfg["universe"]["index"], max_hold=max_hold, entry=entry,
                                   baseline_samples=baseline_samples, seed=seed, start=start, end=end,
                                   setups_cfg=cfg["setups"], risk_cfg=risk_cfg)
    with connect(read_only=True) as con:
        insts = repo.instruments(con, params.index)
        bars = {i.instrument_id: repo.bars(con, i.instrument_id) for i in insts}
        actions = {i.instrument_id: con.execute("SELECT ex_date, action_type, value FROM corporate_actions WHERE "
                                                "instrument_id = ?", [i.instrument_id]).df() for i in insts}
        bench = repo.bars(con, BENCHMARK_ID)
    if echo:
        echo(f"preparing {len(insts)} instruments ({params.index})")
    prepared = [engine.prepare(iid, b, actions[iid], params.setups_cfg, params.risk_cfg) for iid, b in bars.items()
                if len(b) >= 210]
    trades = engine.run(prepared, params, echo=echo)
    run_id = engine.new_run_id()
    summary = {
        "rows": metrics.summary_table(trades, seed),
        "split_bounds": trades.attrs.get("split_bounds", {}),
        "benchmark": _benchmark_returns(bench, trades.attrs.get("split_bounds", {})),
        "caveats": CAVEATS,
        "instruments_used": len(prepared),
        "instruments_skipped_short_history": len(bars) - len(prepared),
    }
    result = {"run_id": run_id, "params": json.loads(engine.params_json(params)), "fingerprint": engine.data_fingerprint(bars),
              "summary": summary, "trades": trades, "code_version": __version__}
    if persist:
        save_run(result)
    return result


def _benchmark_returns(bench: pd.DataFrame, bounds: dict) -> dict:
    if bench.empty or not bounds:
        return {}
    b = bench.set_index(pd.to_datetime(bench["date"]))["close"]
    def ret(lo, hi):
        s = b[(b.index >= pd.Timestamp(lo)) & (b.index <= pd.Timestamp(hi))]
        return float(s.iloc[-1] / s.iloc[0] - 1) * 100 if len(s) > 1 else None
    return {"train": ret(bounds["start"], bounds["train_end"]), "validation": ret(bounds["train_end"], bounds["validation_end"]),
            "test": ret(bounds["validation_end"], bounds["end"]), "all": ret(bounds["start"], bounds["end"]),
            "label": "NIFTY 50 price return % over the split window"}


TRADE_COLS = ["trade_id", "parent", "instrument_id", "setup", "stream", "variant", "qualifying", "split", "signal_date",
              "entry_date", "entry", "stop", "target", "target_method", "planned_rr_net", "exit_date", "exit_price",
              "exit_reason", "bars_held", "r_net", "ret_net_pct", "discontinuity"]


def save_run(result: dict) -> None:
    trades = result["trades"].copy()
    for col in TRADE_COLS:
        if col not in trades.columns:
            trades[col] = None
    trades = trades[TRADE_COLS]
    trades.insert(0, "run_id", result["run_id"])
    with connect() as con:
        con.execute("INSERT INTO backtest_runs VALUES (?, ?, ?, ?, ?, ?)",
                    [result["run_id"], datetime.now(timezone.utc), result["code_version"], json.dumps(result["params"]),
                     json.dumps(result["fingerprint"]), json.dumps(repo._json_safe(result["summary"]), allow_nan=False)])
        if not trades.empty:
            con.register("_trades", trades)
            con.execute("INSERT INTO backtest_trades BY NAME SELECT * FROM _trades")
            con.unregister("_trades")


def list_runs(con) -> list[dict]:
    df = con.execute("SELECT run_id, created_at, code_version, params, fingerprint FROM backtest_runs ORDER BY created_at DESC").df()
    return [{**r, "params": json.loads(r["params"]), "fingerprint": json.loads(r["fingerprint"])} for r in df.to_dict("records")]


def load_run(con, run_id: str) -> dict | None:
    row = con.execute("SELECT run_id, created_at, code_version, params, fingerprint, summary FROM backtest_runs WHERE run_id = ?",
                      [run_id]).fetchone()
    if row is None:
        return None
    return {"run_id": row[0], "created_at": row[1], "code_version": row[2], "params": json.loads(row[3]),
            "fingerprint": json.loads(row[4]), "summary": json.loads(row[5])}


def load_trades(con, run_id: str) -> pd.DataFrame:
    return con.execute("SELECT * FROM backtest_trades WHERE run_id = ? ORDER BY signal_date", [run_id]).df()


def latest_evidence(con, setup: str) -> dict | None:
    """Headline evidence for the trade-plan panel: latest CANONICAL run (with costs, next-open entry; diagnostics
    such as cost-free or close-entry runs never feed the trade plan), qualifying stream, all splits."""
    canonical = [r for r in list_runs(con) if r["params"].get("entry") == "next_open"
                 and (r["params"].get("risk_cfg") or {}).get("slippage_bps", 0) > 0 and not r["params"].get("start")
                 and not r["params"].get("end")]
    if not canonical:
        return None
    run = load_run(con, canonical[0]["run_id"])
    for r in run["summary"]["rows"]:
        if r["setup"] == setup and r["stream"] == "qualifying" and r["split"] == "all":
            return {"run_id": run["run_id"], "created_at": run["created_at"], **r}
    return None
