"""Portfolio simulation of cross-sectional signals (protocol: docs/hypotheses.md, iteration 6).

Mechanics
  * Every `rebalance` sessions a selection is made from data at the close of decision date t (causal panel features).
  * Trades execute at the OPEN of t+1: the book is valued at that open, target equal weights are set, and per-side
    costs are charged on traded value (buys and sells separately). Targets are scaled by (value - costs) / value.
  * A stock without an open price on the trade day cannot be bought (its weight stays in cash) and, if held, is
    carried at its last close until it trades again.
  * NAV is marked at every close.
Benchmarks use the same engine (equal weight over all eligible stocks), so costs and timing are identical.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from mint.backtest.factors import Panel, block_bootstrap_mean, split_of

Selector = Callable[[Panel, int, pd.Series], list[str]]


@dataclass
class SimResult:
    nav: pd.Series                 # NAV at each close from the first trade day (starts near 1 - initial costs)
    decisions: list[int]           # decision-date indices
    trades: list[dict]             # per rebalance: date, n_selected, buys, sells, costs, nav_before


def simulate(panel: Panel, select: Selector, eligible: pd.DataFrame, buy_pct: float, sell_pct: float,
             rebalance: int = 21, min_universe: int = 30, start_i: int | None = None,
             tax_book=None, decision_days: list[int] | None = None) -> SimResult:
    """tax_book: an optional mint.backtest.tax.TaxBook. When given, FIFO lots track realised gains, each completed
    financial year's tax is paid at the next trade, and the open year's tax is accrued on the final NAV."""
    o = panel["open"].to_numpy(dtype=float)
    c = panel["close"].ffill(limit=None).to_numpy(dtype=float)     # carry last close for valuation
    ids = list(panel["close"].columns)
    col = {iid: k for k, iid in enumerate(ids)}
    n = len(panel.dates)
    counts = eligible.sum(axis=1).to_numpy()
    first = start_i if start_i is not None else (int(np.argmax(counts >= min_universe)) if (counts >= min_universe).any() else n)
    shares = np.zeros(len(ids))
    cash = 1.0
    nav = np.full(n, np.nan)
    decisions, trades = [], []
    next_decision = first
    started = False
    decision_set = set(decision_days or [])
    if decision_days:
        first = min(first, min(decision_days))
    for i in range(first, n):
        # trade at today's open if yesterday was a decision date
        if decisions and decisions[-1] == i - 1:
            t = i - 1
            chosen = select(panel, t, eligible.iloc[t])
            px_open = o[i]
            value_px = np.where(np.isnan(px_open), c[i - 1], px_open)          # held, untradeable: last close
            book = float(np.nansum(shares * value_px)) + cash
            if tax_book is not None:
                from mint.backtest.tax import fy_of
                due = tax_book.settle_through(fy_of(panel.dates[i].date()))
                cash -= due
                book -= due
            tradeable = [iid for iid in chosen if not math.isnan(px_open[col[iid]])]
            current = np.nan_to_num(shares * value_px)
            # untradeable holdings cannot be sold today: keep them, and split only the remaining value
            stuck = (shares > 0) & np.isnan(px_open)
            free = book - float(current[stuck].sum())
            target = np.zeros(len(ids))
            if tradeable:
                w = free / len(tradeable)
                for iid in tradeable:
                    target[col[iid]] = w
            target[stuck] = current[stuck]
            diff = target - current
            buys, sells = float(diff[diff > 0].sum()), float(-diff[diff < 0].sum())
            costs = buys * buy_pct + sells * sell_pct
            scale = (book - costs) / book if book > 0 else 0.0
            target_after = target * scale
            target_after[stuck] = current[stuck]                                  # do not rescale what we cannot trade
            with np.errstate(divide="ignore", invalid="ignore"):
                new_shares = np.where(target_after > 0, target_after / value_px, 0.0)
            if tax_book is not None:
                d = panel.dates[i].date()
                for k in np.flatnonzero(np.abs(new_shares - shares) > 1e-12):
                    if np.isnan(px_open[k]):
                        continue
                    delta = new_shares[k] - shares[k]
                    if delta < 0:
                        tax_book.sell(ids[k], -delta, float(px_open[k]), d)
                    else:
                        tax_book.buy(ids[k], delta, float(px_open[k]), d)
            shares = new_shares
            cash = book - costs - float(np.nansum(shares * value_px))
            trades.append({"date": panel.dates[i].strftime("%Y-%m-%d"), "n_selected": len(tradeable), "buys": buys,
                           "sells": sells, "costs": costs, "book": book})
            started = True
        if started:
            nav[i] = float(np.nansum(shares * c[i])) + cash
        if decision_days is not None:
            if i in decision_set and i + 1 < n:
                decisions.append(i)          # recorded schedule (paper tracking): no universe-size gate
        elif i == next_decision and i + 1 < n:
            if counts[i] >= min_universe:
                decisions.append(i)
            next_decision = i + rebalance
    s = pd.Series(nav, index=panel.dates).dropna()
    if tax_book is not None and len(s):
        from mint.backtest.tax import fy_of
        accrued = tax_book.settle_through(fy_of(s.index[-1].date()) + 1)   # open year accrued at the end
        s.iloc[-1] -= accrued
    return SimResult(nav=s, decisions=decisions, trades=trades)


# ---------------------------------------------------------------- selectors
def top_fraction(feature: str, fraction: float) -> Selector:
    def select(panel: Panel, t: int, elig: pd.Series) -> list[str]:
        sig = panel[feature].iloc[t][elig[elig].index].dropna()
        if len(sig) < 1:
            return []
        k = max(1, int(round(len(sig) * fraction)))
        return list(sig.sort_values(ascending=False, kind="stable").index[:k])
    return select


def combo(features: tuple[str, str], fraction: float) -> Selector:
    """Top fraction by the mean of the cross-sectional percentiles of two features (both required)."""
    def select(panel: Panel, t: int, elig: pd.Series) -> list[str]:
        pool = elig[elig].index
        a, b = panel[features[0]].iloc[t][pool], panel[features[1]].iloc[t][pool]
        both = a.notna() & b.notna()
        if both.sum() < 1:
            return []
        score = (a[both].rank(pct=True) + b[both].rank(pct=True)) / 2
        k = max(1, int(round(len(score) * fraction)))
        return list(score.sort_values(ascending=False, kind="stable").index[:k])
    return select


def everything() -> Selector:
    def select(panel: Panel, t: int, elig: pd.Series) -> list[str]:
        return list(elig[elig].index)
    return select


# ---------------------------------------------------------------- metrics
def summarise(nav: pd.Series, trades: list[dict], periods_per_year: float = 252.0) -> dict:
    if len(nav) < 2:
        return {}
    r = nav.pct_change().dropna()
    years = len(r) / periods_per_year
    cagr = (nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1 if years > 0 else math.nan
    vol = float(r.std(ddof=1) * math.sqrt(periods_per_year))
    sharpe = float(r.mean() / r.std(ddof=1) * math.sqrt(periods_per_year)) if r.std(ddof=1) > 0 else math.nan
    dd = float((1 - nav / nav.cummax()).max())
    tr = pd.DataFrame(trades)
    if not tr.empty:
        tr = tr[pd.to_datetime(tr["date"]).between(nav.index[0], nav.index[-1])]
    one_way = float(((tr["buys"] + tr["sells"]) / 2 / tr["book"]).iloc[1:].sum() / years) if len(tr) > 1 and years > 0 else math.nan
    drag = float((tr["costs"] / tr["book"]).sum() / years) if len(tr) and years > 0 else math.nan
    return {"cagr_pct": cagr * 100, "vol_pct": vol * 100, "sharpe": sharpe, "max_drawdown_pct": dd * 100,
            "turnover_one_way_pct_per_year": one_way * 100, "cost_drag_pct_per_year": drag * 100,
            "start": str(nav.index[0].date()), "end": str(nav.index[-1].date()), "years": round(years, 2)}


def period_excess(nav: pd.Series, bench: pd.Series, decision_dates: list[pd.Timestamp], bounds: dict) -> dict:
    """Return between consecutive decision-date closes (costs included), portfolio minus benchmark, by split."""
    rows = []
    for a, b in zip(decision_dates, decision_dates[1:]):
        if a in nav.index and b in nav.index and a in bench.index and b in bench.index:
            rows.append({"date": a, "excess": (nav[b] / nav[a] - 1) - (bench[b] / bench[a] - 1)})
    per = pd.DataFrame(rows)
    out = {}
    if per.empty:
        return out
    per["split"] = [split_of(d, bounds) for d in per["date"]]
    for s in ("all", "train", "validation", "test"):
        g = per if s == "all" else per[per["split"] == s]
        x = g["excess"].to_numpy(dtype=float)
        if len(x) < 2:
            out[s] = {"n": int(len(x))}
            continue
        sd = float(x.std(ddof=1))
        lo, hi = block_bootstrap_mean(x)
        out[s] = {"n": int(len(x)), "mean_excess_pct": float(x.mean() * 100), "ci95_pct": [lo * 100, hi * 100],
                  "t_stat": float(x.mean() / (sd / math.sqrt(len(x)))) if sd > 0 else None,
                  "hit_rate": float((x > 0).mean())}
    return out


def split_summaries(nav: pd.Series, trades: list[dict], bounds: dict) -> dict:
    out = {"all": summarise(nav, trades)}
    edges = [(None, bounds["train_end"], "train"), (bounds["train_end"], bounds["validation_end"], "validation"),
             (bounds["validation_end"], None, "test")]
    for lo, hi, name in edges:
        m = pd.Series(True, index=nav.index)
        if lo:
            m &= nav.index > pd.Timestamp(lo)
        if hi:
            m &= nav.index <= pd.Timestamp(hi)
        out[name] = summarise(nav[m], trades)
    return out


def combo_verdict(p3: dict, p1: dict, p2: dict) -> str:
    """Pre-registered (iteration 6): show COMBO only if t >= 2 vs EW, >= 2 of 3 splits positive, Sharpe > P1 and P2."""
    ex = p3["excess_vs_ew"]
    a = ex.get("all", {})
    positive = sum(1 for s in ("train", "validation", "test") if (ex.get(s, {}).get("mean_excess_pct") or -1) > 0)
    ok = (a.get("t_stat") or 0) >= 2.0 and positive >= 2 and \
        p3["metrics"]["all"]["sharpe"] > max(p1["metrics"]["all"]["sharpe"], p2["metrics"]["all"]["sharpe"])
    return "show" if ok else "hide"
