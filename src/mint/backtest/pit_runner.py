"""Runs the iteration-7 survivorship-safe re-test (docs/hypotheses.md) and stores the result."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable

import pandas as pd

from mint import __version__
from mint.backtest import factors
from mint.backtest import fundamental_features as ff
from mint.backtest import pit_universe as pu
from mint.backtest import portfolio as pf
from mint.backtest.engine import new_run_id
from mint.backtest.hypothesis_runner import load_filed_quarters, registry_commit
from mint.backtest.portfolio_runner import cost_pcts
from mint.config import load_config
from mint.storage import repo
from mint.storage.db import connect

UNIVERSES = {"PIT_ex100": (101, 500), "U500": (1, 500)}


def verdict(primary: dict, raw: dict) -> str:
    """Pre-registered: survives = portfolio excess t >= 2 and >= 2 of 3 splits positive (primary) and the raw
    treatment's full-period excess has the same sign; weakened = full-period excess > 0 otherwise; else fails."""
    ex = primary["excess_vs_ew"]
    a = ex.get("all", {})
    mean = a.get("mean_excess_pct")
    if mean is None or mean <= 0:
        return "fails"
    pos = sum(1 for s in ("train", "validation", "test") if (ex.get(s, {}).get("mean_excess_pct") or -1) > 0)
    raw_mean = raw["excess_vs_ew"].get("all", {}).get("mean_excess_pct")
    if (a.get("t_stat") or 0) >= 2.0 and pos >= 2 and raw_mean is not None and raw_mean > 0:
        return "survives"
    return "weakened"


def _test(panel, elig, selector, cfg_rank, costs, bounds) -> dict:
    panel.eligible = elig
    cs = factors.run_ranking(panel, cfg_rank, costs["model"], bounds)
    counts = elig.sum(axis=1)
    start = int((counts >= 30).to_numpy().argmax())
    ew = pf.simulate(panel, pf.everything(), elig, costs["buy"], costs["sell"], start_i=start)
    sim = pf.simulate(panel, selector, elig, costs["buy"], costs["sell"], start_i=start)
    dec = [panel.dates[i] for i in ew.decisions]
    return {"cross_section": {"splits": cs["splits"]},
            "metrics": pf.split_summaries(sim.nav, sim.trades, bounds),
            "ew_metrics": pf.split_summaries(ew.nav, ew.trades, bounds),
            "excess_vs_ew": pf.period_excess(sim.nav, ew.nav, dec, bounds),
            "avg_holdings": float(pd.DataFrame(sim.trades)["n_selected"].mean()) if sim.trades else None}


def run_pit(echo: Callable[[str], None] | None = print, persist: bool = True) -> dict:
    from mint.analytics.risk import CostModel
    cfg = load_config()
    bounds = cfg["backtest"]["splits"]
    buy, sell = cost_pcts(cfg)
    costs = {"buy": buy, "sell": sell, "model": CostModel.from_config(cfg["risk"])}
    with connect(read_only=True) as con:
        eod = con.execute("SELECT date, symbol, open, close, traded_value FROM market_eod").df()
        actions = con.execute("SELECT symbol, ex_date, kind, factor FROM nse_corporate_actions WHERE factor IS NOT NULL").df()
        changes = con.execute("SELECT old_symbol, new_symbol, change_date FROM symbol_changes").df()
        prior = con.execute("SELECT payload FROM portfolio_runs ORDER BY created_at DESC LIMIT 1").fetchone()
        filed_ids = {r[0] for r in con.execute("SELECT DISTINCT instrument_id FROM filings WHERE status='parsed'").fetchall()}
    if echo:
        echo(f"market_eod rows {len(eod):,}; actions with factor {len(actions)}; symbol changes {len(changes)}")
    out: dict = {}
    diag: dict = {}
    s1_rank = factors.RankingConfig("mom_126_21_top10", "mom_126_21", 0.10, control="liquidity")
    for treatment in ("primary", "raw"):
        pit = pu.build(eod, actions, changes, treatment=treatment)
        diag[treatment] = pit.diagnostics
        if echo:
            echo(f"{treatment}: {pit.diagnostics}")
        for uname, (lo, hi) in UNIVERSES.items():
            elig = pu.eligibility(pit, lo, hi, cfg["risk"]["min_adv_inr"])
            res = _test(pit.panel, elig, pf.top_fraction("mom_126_21", 0.10), s1_rank, costs, bounds)
            out.setdefault(uname, {}).setdefault("S1_momentum", {})[treatment] = res
            if echo:
                e = res["excess_vs_ew"].get("all", {})
                echo(f"  {uname} S1 {treatment}: excess vs EW {e.get('mean_excess_pct', float('nan')):+.2f}%/period "
                     f"t={e.get('t_stat')}  CAGR {res['metrics']['all'].get('cagr_pct', float('nan')):.1f}% "
                     f"vs EW {res['ew_metrics']['all'].get('cagr_pct', float('nan')):.1f}%")
        if treatment == "primary":
            lo, hi = UNIVERSES["PIT_ex100"]
            ever = pit.rank.columns[((pit.rank >= lo) & (pit.rank <= hi)).any(axis=0)]
            covered = [s for s in ever if f"NSE:{s}" in filed_ids]
            diag["filings_coverage"] = {"symbols_ever_in_PIT_ex100": len(ever), "with_parsed_filings": len(covered),
                                        "missing_sample": [s for s in ever if f"NSE:{s}" not in filed_ids][:30]}
    verdicts = {u: verdict(out[u]["S1_momentum"]["primary"], out[u]["S1_momentum"]["raw"]) for u in out}
    shrink = {}
    if prior:
        p6 = json.loads(prior[0])["universes"]["ex100"]["P1_MOM10"]["excess_vs_ew"]["all"]["mean_excess_pct"]
        p7 = out["PIT_ex100"]["S1_momentum"]["primary"]["excess_vs_ew"].get("all", {}).get("mean_excess_pct")
        shrink["S1"] = {"iteration6_ex100": p6, "pit_ex100": p7, "ratio": (p7 / p6) if p6 and p7 is not None else None}
    cov = diag["filings_coverage"]
    s2_status = "ready" if cov["symbols_ever_in_PIT_ex100"] > 0 and \
        cov["with_parsed_filings"] == cov["symbols_ever_in_PIT_ex100"] else "pending data"
    run = {"run_id": new_run_id().replace("bt-", "pit-"), "created_at": datetime.now(timezone.utc).isoformat(),
           "code_version": __version__, "registry_commit": registry_commit(), "bounds": bounds,
           "costs": {"buy_pct": buy, "sell_pct": sell}, "diagnostics": diag, "results": out,
           "verdicts": {"S1_momentum": verdicts}, "shrinkage": shrink,
           "S2_S3_status": {"status": s2_status, **cov}}
    if persist:
        with connect() as con:
            con.execute("INSERT INTO pit_runs VALUES (?, ?, ?, ?)",
                        [run["run_id"], datetime.now(timezone.utc), run["registry_commit"],
                         json.dumps(repo._json_safe(run), allow_nan=False, default=str)])
    return run


def latest_run(con) -> dict | None:
    row = con.execute("SELECT payload FROM pit_runs ORDER BY created_at DESC LIMIT 1").fetchone()
    return json.loads(row[0]) if row else None


PIT_INDEX = "PIT_EX100_EVER"


def register_pit_universe(echo: Callable[[str], None] | None = print) -> dict:
    """Record every symbol that ever ranks 101-500 (point-in-time) as an instrument in pseudo-index PIT_EX100_EVER,
    so `mint ingest-results --index PIT_EX100_EVER` can fetch its filings. Existing instruments keep their names
    and industries; only missing ones are added (name = symbol, ISIN from the latest bhavcopy row)."""
    from mint.core.models import DataOrigin, Instrument, Provenance
    with connect(read_only=True) as con:
        eod = con.execute("SELECT date, symbol, open, close, traded_value FROM market_eod").df()
        isin = dict(con.execute("SELECT symbol, arg_max(isin, date) FROM market_eod GROUP BY 1").fetchall())
        changes = con.execute("SELECT old_symbol, new_symbol, change_date FROM symbol_changes").df()
        existing = {r[0] for r in con.execute("SELECT instrument_id FROM instruments").fetchall()}
    pit = pu.build(eod, pd.DataFrame(columns=["symbol", "ex_date", "kind", "factor"]), changes, keep_rank=500)
    lo, hi = UNIVERSES["PIT_ex100"]
    ever = list(pit.rank.columns[((pit.rank >= lo) & (pit.rank <= hi)).any(axis=0)])
    now = datetime.now(timezone.utc)
    prov = Provenance(source="nse_bhavcopy_history", retrieved_at=now, origin=DataOrigin.LIVE,
                      notes="point-in-time liquidity ranks 101-500, iteration 7")
    new = [Instrument(instrument_id=f"NSE:{s}", exchange="NSE", symbol=s, name=s, isin=isin.get(s),
                      provider_symbols={"yahoo": f"{s}.NS", "nse": s}) for s in ever if f"NSE:{s}" not in existing]
    with connect() as con:
        if new:
            repo.upsert_instruments(con, new, prov)
        con.execute("DELETE FROM index_membership WHERE index_name = ?", [PIT_INDEX])
        con.executemany("INSERT INTO index_membership VALUES (?, ?, ?, ?, ?)",
                        [(PIT_INDEX, f"NSE:{s}", prov.source, now, "live") for s in ever])
    out = {"symbols_ever_in_PIT_ex100": len(ever), "new_instruments": len(new)}
    if echo:
        echo(str(out))
    return out
