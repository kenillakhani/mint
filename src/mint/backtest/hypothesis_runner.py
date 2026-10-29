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


def run_hypotheses(index: str | None = None, echo: Callable[[str], None] | None = print, persist: bool = True) -> dict:
    cfg = load_config()
    index = index or cfg["universe"]["index"]
    bounds = cfg["backtest"]["splits"]
    costs = CostModel.from_config(cfg["risk"])
    with connect(read_only=True) as con:
        insts = repo.instruments(con, index)
        bars = {i.instrument_id: repo.bars(con, i.instrument_id) for i in insts}
        earnings = {i.instrument_id: repo.earnings(con, i.instrument_id) for i in insts}
    panel = factors.build_panel(bars, cfg["risk"]["min_adv_inr"])
    events = factors.earnings_entries(panel, earnings)
    if echo:
        echo(f"panel {len(panel.dates)} sessions x {len(panel.ids)} instruments; {len(events)} usable earnings events")
    results = {}
    cache: dict = {}
    for name, configs in factors.registry().items():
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
        if name == "H3_post_earnings_drift":
            ch = next(c for c in configs if c.name == chosen["config"])
            neg = factors.run_event(panel, events, factors.EventConfig(ch.name + "_negative", ch.min_surprise_pct, ch.hold,
                                                                        side="short_check"), costs, bounds, cache)
            entry["negative_surprise_check"] = {"config": ch.name, "splits": neg["splits"]}
            entry["surprise_quintiles_pct"] = factors.event_quintiles(panel, events, ch.hold, costs, cache)
        results[name] = entry
    run = {"run_id": new_run_id().replace("bt-", "hy-"), "created_at": datetime.now(timezone.utc).isoformat(),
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


def latest_run(con) -> dict | None:
    row = con.execute("SELECT payload FROM hypothesis_runs ORDER BY created_at DESC LIMIT 1").fetchone()
    return json.loads(row[0]) if row else None
