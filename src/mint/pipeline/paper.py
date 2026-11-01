"""Forward paper tracking of the pre-registered portfolios: the only genuinely out-of-sample evidence.

`record()` stores today's members of P1/P2/P3 (and the eligible universe as the EW benchmark) when no decision
exists yet or >= 21 sessions have passed since the last one. Members are frozen at decision time - later data or
code changes never rewrite the paper record. `nav()` values the recorded decisions with the backtest engine:
trades at the next session's open, equal weight, Indian costs, optional tax.
No orders are placed anywhere; this is a hypothetical record.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from mint.backtest import factors
from mint.backtest import portfolio as pf
from mint.backtest.portfolio_runner import cost_pcts
from mint.config import load_config
from mint.storage import repo
from mint.storage.db import connect

PORTFOLIOS = ("P1_MOM10", "P2_GROW20", "P3_COMBO10", "EW")
REBALANCE_SESSIONS = 21


def _sessions_between(con, a, b) -> int:
    return con.execute("SELECT count(DISTINCT date) FROM price_bars WHERE source = 'yahoo' AND date > ? AND date <= ?",
                       [a, b]).fetchone()[0]


def record(force: bool = False) -> dict:
    with connect(read_only=True) as con:
        rows = [a["payload"] for a in repo.latest_analyses(con)]
        last = con.execute("SELECT max(decision_date) FROM paper_decisions").fetchone()[0]
        as_of = max((r.get("as_of") or "" for r in rows if r.get("screen")), default=None)
        gap = _sessions_between(con, last, as_of) if last and as_of else None
    if not as_of:
        return {"recorded": False, "reason": "no analysis with screen membership (run `mint analyze`)"}
    if last is not None and not force and gap is not None and gap < REBALANCE_SESSIONS:
        return {"recorded": False, "reason": f"last decision {last}; {gap} sessions since (< {REBALANCE_SESSIONS})",
                "next_due_in_sessions": REBALANCE_SESSIONS - gap}
    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        sc = r.get("screen") or {}
        if not sc.get("eligible"):
            continue
        for p in ("P1_MOM10", "P2_GROW20", "P3_COMBO10"):
            if sc.get(p):
                out.append((as_of, p, r["instrument_id"], now))
        out.append((as_of, "EW", r["instrument_id"], now))
    with connect() as con:
        con.executemany("INSERT OR IGNORE INTO paper_decisions VALUES (?, ?, ?, ?)", out)
    counts = pd.Series([p for _, p, _, _ in out]).value_counts().to_dict()
    return {"recorded": True, "decision_date": as_of, "members": counts}


def decisions(con) -> pd.DataFrame:
    return con.execute("SELECT decision_date, portfolio, instrument_id FROM paper_decisions ORDER BY 1").df()


def nav(with_tax: bool = False) -> dict:
    cfg = load_config()
    buy, sell = cost_pcts(cfg)
    with connect(read_only=True) as con:
        dec = decisions(con)
        if dec.empty:
            return {"started": False}
        ids = sorted(dec["instrument_id"].unique())
        bars = {i: repo.bars(con, i) for i in ids}
    bars = {k: v for k, v in bars.items() if len(v)}
    panel = factors.build_panel(bars, 0, min_bars=1)
    dates = list(pd.to_datetime(sorted(dec["decision_date"].unique())))
    idx = [int(panel.dates.searchsorted(d, side="right") - 1) for d in dates]   # last session at or before decision
    members = {(p, pd.Timestamp(d)): set(g["instrument_id"]) for (p, d), g in dec.groupby(["portfolio", "decision_date"])}
    out = {"started": True, "start": str(dates[0].date()), "decisions": [str(d.date()) for d in dates],
           "last_price_date": str(panel.dates[-1].date()), "portfolios": {}}
    elig = pd.DataFrame(True, index=panel.dates, columns=panel.ids)
    for p in PORTFOLIOS:
        def select(panel_, t, _elig, p=p):
            d = dates[idx.index(t)] if t in idx else None
            return sorted(members.get((p, d), set()) & set(panel_.ids)) if d is not None else []
        tax = None
        if with_tax:
            from mint.backtest.tax import TaxBook
            tax = TaxBook(notional_capital_inr=cfg.get("portfolio", {}).get("notional_capital_inr", 1_000_000))
        sim = pf.simulate(panel, select, elig, buy, sell, decision_days=idx, start_i=idx[0], tax_book=tax)
        s = sim.nav
        out["portfolios"][p] = {"nav": [{"time": d.strftime("%Y-%m-%d"), "value": round(float(v), 5)} for d, v in s.items()],
                                "return_pct": float((s.iloc[-1] - 1) * 100) if len(s) else None,
                                "holdings": len(members.get((p, dates[-1]), set()))}
    return out
