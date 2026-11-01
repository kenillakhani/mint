"""Runs the pre-registered hypothesis registry (docs/hypotheses.md) and stores every configuration's results.

Selection uses TRAIN statistics only; validation and test numbers of non-chosen configurations are stored for
transparency but never used to choose. The registry's git commit is recorded with each run.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from typing import Callable

from mint import __version__
from mint.analytics.risk import CostModel
from mint.backtest import factors
from mint.backtest.engine import new_run_id
from mint.config import PROJECT_ROOT, load_config
from mint.storage import repo
from mint.storage.db import connect


def registry_commit() -> str | None:
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%h", "--", "docs/hypotheses.md"], cwd=PROJECT_ROOT,
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def load_filed_quarters(con, ids: list[str]) -> dict:
    """One row per (instrument, quarter) from parsed exchange filings, wide on the metrics the features need."""
    df = con.execute("""
        SELECT f.instrument_id, f.period_end, f.basis, f.disseminated_at, ff.metric, ff.value
        FROM filings f JOIN filed_financials ff USING (filing_id)
        WHERE f.status = 'parsed' AND ff.period_kind = 'Q'
          AND ff.metric IN ('revenue', 'net_income', 'operating_income', 'shares_outstanding')
    """).df()
    out = {}
    if df.empty:
        return out
    df["basis"] = df["basis"].fillna("unknown")
    w = df.pivot_table(index=["instrument_id", "period_end", "basis", "disseminated_at"], columns="metric", values="value").reset_index()
    for iid, g in w.groupby("instrument_id"):
        if iid in ids:
            out[iid] = g.drop(columns="instrument_id").reset_index(drop=True)
    return out


def run_hypotheses(index: str | None = None, echo: Callable[[str], None] | None = print, persist: bool = True,
                   registry: str = "iteration3") -> dict:
    cfg = load_config()
    index = index or cfg["universe"]["index"]
    bounds = cfg["backtest"]["splits"]
    costs = CostModel.from_config(cfg["risk"])
    with connect(read_only=True) as con:
        insts = repo.instruments(con, index)
        bars = {i.instrument_id: repo.bars(con, i.instrument_id) for i in insts}
        earnings = {i.instrument_id: repo.earnings(con, i.instrument_id) for i in insts}
        quarters = load_filed_quarters(con, [i.instrument_id for i in insts]) if registry == "iteration4" else {}
        actions = {i.instrument_id: con.execute("SELECT ex_date, action_type, value FROM corporate_actions "
                                                "WHERE instrument_id = ?", [i.instrument_id]).df() for i in insts}
        snaps = {i.instrument_id: repo.latest_snapshot(con, i.instrument_id).get("market_cap") for i in insts}
    panel = factors.build_panel(bars, cfg["risk"]["min_adv_inr"])
    diag = {}
    if registry == "iteration4":
        from mint.backtest import fundamental_features as ff
        diag = ff.add_to_panel(panel, quarters, actions, {k: v for k, v in snaps.items() if v})
        events = ff.sue_events(panel, quarters)
    else:
        events = factors.earnings_entries(panel, earnings)
    if echo:
        echo(f"panel {len(panel.dates)} sessions x {len(panel.ids)} instruments; {len(events)} events; {diag}")
    results = {}
    cache: dict = {}
    for name, configs in factors.REGISTRIES[registry]().items():
        rows = []
        for c in configs:
            if isinstance(c, factors.EventConfig):
                res = factors.run_event(panel, events, c, costs, bounds, cache)
            else:
                res = factors.run_ranking(panel, c, costs, bounds)
            rows.append({"config": c.name, **res})
            if echo:
                tr = res["splits"].get("train", {})
                echo(f"  {name} {c.name}: train n={tr.get('n')} mean={tr.get('mean_excess_pct', float('nan')):+.2f}% t={tr.get('t_stat')}")
        chosen = max(rows, key=lambda r: r["splits"].get("train", {}).get("mean_excess_pct", float("-inf")))
        entry = {"configs": rows, "chosen": chosen["config"], "verdict": factors.verdict(chosen)}
        if name in ("H3_post_earnings_drift", "H6_sue_drift"):
            ch = next(c for c in configs if c.name == chosen["config"])
            neg = factors.run_event(panel, events, factors.EventConfig(ch.name + "_negative", ch.min_surprise_pct, ch.hold,
                                                                        side="short_check"), costs, bounds, cache)
            entry["negative_surprise_check"] = {"config": ch.name, "splits": neg["splits"]}
            entry["surprise_quintiles_pct"] = factors.event_quintiles(panel, events, ch.hold, costs, cache)
        results[name] = entry
    run = {"run_id": new_run_id().replace("bt-", "hy-"), "registry": registry, "diagnostics": diag,
           "created_at": datetime.now(timezone.utc).isoformat(),
           "code_version": __version__, "registry_commit": registry_commit(), "index": index, "bounds": bounds,
           "panel": {"sessions": len(panel.dates), "instruments": len(panel.ids), "first": str(panel.dates[0].date()),
                     "last": str(panel.dates[-1].date()), "earnings_events": len(events)},
           "results": results}
    if persist:
        with connect() as con:
            con.execute("INSERT INTO hypothesis_runs VALUES (?, ?, ?, ?, ?)",
                        [run["run_id"], datetime.now(timezone.utc), __version__, run["registry_commit"],
                         json.dumps(repo._json_safe(run), allow_nan=False)])
    return run


def latest_runs(con) -> list[dict]:
    """Latest run per registry (runs before iteration 4 carry no registry tag: iteration3)."""
    out = {}
    for (payload,) in con.execute("SELECT payload FROM hypothesis_runs ORDER BY created_at DESC").fetchall():
        run = json.loads(payload)
        out.setdefault(run.get("registry", "iteration3"), run)
    return [out[k] for k in sorted(out)]


def latest_run(con) -> dict | None:
    runs = latest_runs(con)
    return runs[-1] if runs else None
