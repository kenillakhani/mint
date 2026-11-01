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


UNIVERSE_N500, EXCLUDED_INDEX = "NIFTY 500", "NIFTY 100"
MIN_FUNDAMENTAL_COVERAGE = 200   # ex-100 instruments with >= 8 parsed quarters before H5r/H9a may run


def run_hypotheses(index: str | None = None, echo: Callable[[str], None] | None = print, persist: bool = True,
                   registry: str = "iteration3") -> dict:
    cfg = load_config()
    if registry == "iteration5":
        index = UNIVERSE_N500
    index = index or cfg["universe"]["index"]
    bounds = cfg["backtest"]["splits"]
    costs = CostModel.from_config(cfg["risk"])
    needs_filings = registry in ("iteration4", "iteration5")
    with connect(read_only=True) as con:
        insts = repo.instruments(con, index)
        ids = [i.instrument_id for i in insts]
        excluded = {i.instrument_id for i in repo.instruments(con, EXCLUDED_INDEX)} if registry == "iteration5" else set()
        bars = {i: repo.bars(con, i) for i in ids}
        earnings = {i: repo.earnings(con, i) for i in ids} if registry == "iteration3" else {}
        quarters = load_filed_quarters(con, ids) if needs_filings else {}
        filings = con.execute("SELECT instrument_id, period_end, disseminated_at FROM filings").df() \
            if registry == "iteration5" else None
        actions = {i: con.execute("SELECT ex_date, action_type, value FROM corporate_actions WHERE instrument_id = ?",
                                  [i]).df() for i in ids}
        snaps = {i: repo.latest_snapshot(con, i).get("market_cap") for i in ids}
        prior = {r.get("registry", "iteration3"): r for r in latest_runs(con)}
    panel = factors.build_panel(bars, cfg["risk"]["min_adv_inr"], exclude_ids=excluded)
    diag: dict = {}
    events: dict[str, object] = {}
    if needs_filings:
        from mint.backtest import fundamental_features as ff
        diag = ff.add_to_panel(panel, quarters, actions, {k: v for k, v in snaps.items() if v})
        sue = ff.sue_events(panel, quarters)
        events = {"H6_sue_drift": sue, "H9a_negative_sue_reversal": sue}
    if registry == "iteration5":
        events["H9b_negative_gap_reversal"] = factors.gap_events(panel, filings)
        covered = sum(1 for i, q in quarters.items() if i not in excluded and q["period_end"].nunique() >= 8)
        diag.update({"universe": f"{index} minus {EXCLUDED_INDEX}", "excluded": len(excluded),
                     "ex100_with_fundamentals": covered, "min_fundamental_coverage": MIN_FUNDAMENTAL_COVERAGE})
    if registry == "iteration3":
        events = {"H3_post_earnings_drift": factors.earnings_entries(panel, earnings)}
    if echo:
        echo(f"panel {len(panel.dates)} sessions x {len(panel.ids)} instruments; "
             f"events { {k: len(v) for k, v in events.items()} }; {diag}")
    results = {}
    cache: dict = {}
    for name, configs in factors.REGISTRIES[registry]().items():
        if registry == "iteration5" and name in ("H5r_fundamental_momentum_confirm", "H9a_negative_sue_reversal") \
                and diag.get("ex100_with_fundamentals", 0) < MIN_FUNDAMENTAL_COVERAGE:
            results[name] = {"configs": [], "chosen": None, "verdict": "pending data",
                             "note": f"needs >= {MIN_FUNDAMENTAL_COVERAGE} ex-100 stocks with >= 8 parsed quarters; "
                                     f"have {diag.get('ex100_with_fundamentals', 0)} (run `mint ingest-results`)"}
            continue
        ev = events.get(name)
        rows = []
        for c in configs:
            if isinstance(c, factors.EventConfig):
                res = factors.run_event(panel, ev, c, costs, bounds, cache)
            else:
                res = factors.run_ranking(panel, c, costs, bounds)
            rows.append({"config": c.name, **res})
            if echo:
                tr = res["splits"].get("train", {})
                echo(f"  {name} {c.name}: train n={tr.get('n')} mean={tr.get('mean_excess_pct', float('nan')):+.2f}% t={tr.get('t_stat')}")
        if name in factors.CONFIRMATORY:
            chosen = rows[0]
            entry = {"configs": rows, "chosen": chosen["config"], "verdict": factors.verdict_confirmatory(chosen),
                     "verdict_rule": "confirmatory"}
            ref = _nifty100_reference(name, prior)
            mine = chosen["splits"].get("all", {}).get("mean_excess_pct")
            if ref.get("available") and mine is not None and ref.get("mean_excess_pct") is not None:
                ref["sign_agrees"] = (mine > 0) == (ref["mean_excess_pct"] > 0)
            entry["nifty100_reference"] = ref
        else:
            chosen = max(rows, key=lambda r: r["splits"].get("train", {}).get("mean_excess_pct", float("-inf")))
            entry = {"configs": rows, "chosen": chosen["config"], "verdict": factors.verdict(chosen)}
        if name in ("H3_post_earnings_drift", "H6_sue_drift", "H9a_negative_sue_reversal", "H9b_negative_gap_reversal"):
            ch = next(c for c in configs if c.name == chosen["config"])
            other_side = "pos" if ch.side in ("neg", "short_check") else "short_check"
            opp = factors.run_event(panel, ev, factors.EventConfig(ch.name + "_opposite", ch.min_surprise_pct, ch.hold,
                                                                    side=other_side, control=ch.control),
                                    costs, bounds, cache)
            entry["negative_surprise_check" if other_side == "short_check" else "opposite_side_check"] = \
                {"config": ch.name, "splits": opp["splits"]}
            entry["surprise_quintiles_pct"] = factors.event_quintiles(panel, ev, ch.hold, costs, cache)
        results[name] = entry
    run = {"run_id": new_run_id().replace("bt-", "hy-"), "registry": registry, "diagnostics": diag,
           "created_at": datetime.now(timezone.utc).isoformat(),
           "code_version": __version__, "registry_commit": registry_commit(), "index": index, "bounds": bounds,
           "panel": {"sessions": len(panel.dates), "instruments": len(panel.ids), "first": str(panel.dates[0].date()),
                     "last": str(panel.dates[-1].date()),
                     "earnings_events": int(sum(len(v) for v in events.values()))},
           "results": results}
    if persist:
        with connect() as con:
            con.execute("INSERT INTO hypothesis_runs VALUES (?, ?, ?, ?, ?)",
                        [run["run_id"], datetime.now(timezone.utc), __version__, run["registry_commit"],
                         json.dumps(repo._json_safe(run), allow_nan=False)])
    return run


def _nifty100_reference(name: str, prior: dict) -> dict:
    """Full-period NIFTY 100 result of the same configuration (for the pre-declared sign-agreement rule)."""
    src = {"H1r_momentum_confirm": ("iteration3", "H1_momentum", "L126_S21_top10"),
           "H5r_fundamental_momentum_confirm": ("iteration4", "H5_fundamental_momentum", "rev_yoy")}[name]
    run = prior.get(src[0])
    if not run:
        return {"available": False}
    cfgs = run["results"].get(src[1], {}).get("configs", [])
    c = next((c for c in cfgs if c["config"] == src[2]), None)
    st = (c or {}).get("splits", {}).get("all", {})
    return {"available": bool(st), "run_id": run["run_id"], "mean_excess_pct": st.get("mean_excess_pct"),
            "t_stat": st.get("t_stat"), "sign_agrees": None}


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
