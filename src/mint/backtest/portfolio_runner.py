"""Runs the pre-registered iteration-6 portfolio simulation (docs/hypotheses.md) and stores the result."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable

import pandas as pd

from mint import __version__
from mint.analytics.risk import CostModel
from mint.backtest import factors
from mint.backtest import fundamental_features as ff
from mint.backtest import portfolio as pf
from mint.backtest.engine import new_run_id
from mint.backtest.hypothesis_runner import load_filed_quarters, registry_commit
from mint.backtest.tax import TaxBook
from mint.config import load_config
from mint.pipeline.ingest import BENCHMARK_ID
from mint.storage import repo
from mint.storage.db import connect

PORTFOLIOS = {
    "P1_MOM10": lambda: pf.top_fraction("mom_126_21", 0.10),
    "P2_GROW20": lambda: pf.top_fraction("rev_yoy", 0.20),
    "P3_COMBO10": lambda: pf.combo(("mom_126_21", "rev_yoy"), 0.10),
}


def cost_pcts(cfg: dict) -> tuple[float, float]:
    c = CostModel.from_config(cfg["risk"])
    p = 1000.0
    return (c.side_cost(p, "buy") + c.slip(p)) / p, (c.side_cost(p, "sell") + c.slip(p)) / p


def run_portfolios(echo: Callable[[str], None] | None = print, persist: bool = True) -> dict:
    cfg = load_config()
    bounds = cfg["backtest"]["splits"]
    buy_pct, sell_pct = cost_pcts(cfg)
    with connect(read_only=True) as con:
        insts = repo.instruments(con, "NIFTY 500")
        ids = [i.instrument_id for i in insts]
        n100 = {i.instrument_id for i in repo.instruments(con, "NIFTY 100")}
        bars = {i: repo.bars(con, i) for i in ids}
        quarters = load_filed_quarters(con, ids)
        bench = repo.bars(con, BENCHMARK_ID)
    panel = factors.build_panel(bars, cfg["risk"]["min_adv_inr"])
    ff.add_to_panel(panel, quarters, {}, {})
    if echo:
        echo(f"panel {len(panel.dates)} sessions x {len(panel.ids)} stocks; costs buy {buy_pct:.4%} sell {sell_pct:.4%}")
    universes = {"ex100": panel.eligible.copy(), "N500": panel.eligible.copy()}
    for iid in n100:
        if iid in universes["ex100"].columns:
            universes["ex100"][iid] = False
    out: dict = {}
    for uname, elig in universes.items():
        # common start: first date where every portfolio's signal exists for >= 30 eligible stocks
        have = elig & panel["mom_126_21"].notna() & panel["rev_yoy"].notna()
        counts = have.sum(axis=1)
        start = int((counts >= 30).to_numpy().argmax())
        ew = pf.simulate(panel, pf.everything(), elig, buy_pct, sell_pct, start_i=start)
        cap = cfg.get("portfolio", {}).get("notional_capital_inr", 1_000_000)
        ew_tax = pf.simulate(panel, pf.everything(), elig, buy_pct, sell_pct, start_i=start,
                             tax_book=TaxBook(notional_capital_inr=cap))
        dec_dates = [panel.dates[i] for i in ew.decisions]
        res = {"EW": {"metrics": pf.split_summaries(ew.nav, ew.trades, bounds), "nav": _weekly(ew.nav),
                      "post_tax": {"metrics": pf.summarise(ew_tax.nav, ew_tax.trades)}}}
        for name, make in PORTFOLIOS.items():
            sim = pf.simulate(panel, make(), elig, buy_pct, sell_pct, start_i=start)
            book = TaxBook(notional_capital_inr=cap)
            taxed = pf.simulate(panel, make(), elig, buy_pct, sell_pct, start_i=start, tax_book=book)
            res[name] = {"metrics": pf.split_summaries(sim.nav, sim.trades, bounds),
                         "post_tax": {"metrics": pf.summarise(taxed.nav, taxed.trades),
                                      "excess_vs_ew": pf.period_excess(taxed.nav, ew_tax.nav, dec_dates, bounds),
                                      "tax_paid_by_fy": {str(k): round(v, 5) for k, v in book.paid.items()},
                                      "notional_capital_inr": cap},
                         "excess_vs_ew": pf.period_excess(sim.nav, ew.nav, dec_dates, bounds),
                         "avg_holdings": float(pd.DataFrame(sim.trades)["n_selected"].mean()) if sim.trades else None,
                         "nav": _weekly(sim.nav)}
            if echo:
                m, e = res[name]["metrics"]["all"], res[name]["excess_vs_ew"].get("all", {})
                echo(f"  {uname} {name}: CAGR {m.get('cagr_pct', float('nan')):.1f}% Sharpe {m.get('sharpe', float('nan')):.2f} "
                     f"maxDD {m.get('max_drawdown_pct', float('nan')):.1f}% turnover {m.get('turnover_one_way_pct_per_year', float('nan')):.0f}%/y "
                     f"drag {m.get('cost_drag_pct_per_year', float('nan')):.2f}%/y | vs EW {e.get('mean_excess_pct', float('nan')):+.2f}%/period t={e.get('t_stat')}")
        b = bench.set_index(pd.to_datetime(bench["date"]))["close"]
        b = b[b.index >= ew.nav.index[0]]
        res["NIFTY50"] = {"metrics": {"all": pf.summarise(b / b.iloc[0], [])}, "nav": _weekly(b / b.iloc[0])}
        res["decision"] = {
            "combo": pf.combo_verdict(res["P3_COMBO10"], res["P1_MOM10"], res["P2_GROW20"]),
            "negative_net_excess": [k for k in ("P1_MOM10", "P2_GROW20")
                                    if (res[k]["excess_vs_ew"].get("all", {}).get("mean_excess_pct") or 0) < 0],
        }
        out[uname] = res
    run = {"run_id": new_run_id().replace("bt-", "pf-"), "created_at": datetime.now(timezone.utc).isoformat(),
           "code_version": __version__, "registry_commit": registry_commit(), "bounds": bounds,
           "costs": {"buy_pct": buy_pct, "sell_pct": sell_pct}, "universes": out,
           "primary_universe": "ex100"}
    if persist:
        with connect() as con:
            con.execute("INSERT INTO portfolio_runs VALUES (?, ?, ?, ?)",
                        [run["run_id"], datetime.now(timezone.utc), run["registry_commit"],
                         json.dumps(repo._json_safe(run), allow_nan=False)])
    return run


def _weekly(nav: pd.Series) -> list[dict]:
    w = nav.resample("W-FRI").last().dropna()
    return [{"time": d.strftime("%Y-%m-%d"), "value": round(float(v), 5)} for d, v in w.items()]


def latest_run(con) -> dict | None:
    row = con.execute("SELECT payload FROM portfolio_runs ORDER BY created_at DESC LIMIT 1").fetchone()
    return json.loads(row[0]) if row else None
