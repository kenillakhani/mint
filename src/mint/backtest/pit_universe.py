"""Point-in-time, survivorship-safe universe from the full-market NSE history (docs/hypotheses.md, iteration 7).

Steps (all causal):
  1. Canonical symbols: renamed symbols (symbol_changes) are mapped to their latest name so a company is one series.
  2. Back-adjustment: prices before an ex-date are divided by the product of parsed split/bonus/consolidation
     factors with later ex-dates (dividends ignored: price returns).
  3. Unexplained breaks (adjusted one-day close ratio < 0.5 or > 2.0 with no parsed action that day):
     'primary' splices the series (that day's move set to 0, earlier prices rescaled); 'raw' keeps it.
  4. Liquidity rank on each date: median daily traded value over the stock's last 126 sessions (needs >= 126
     sessions of history), among stocks that traded that day. U500 = ranks 1-500; PIT-ex100 = ranks 101-500.
Features match the live definitions: mom_126_21 = close 21 sessions ago / close 147 sessions ago - 1 (own sessions).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from mint.backtest.factors import Panel

BREAK_LOW, BREAK_HIGH = 0.5, 2.0


@dataclass
class PitData:
    panel: Panel
    rank: pd.DataFrame                 # liquidity rank per date x symbol (NaN = not ranked)
    breaks: pd.DataFrame               # flagged unexplained breaks: symbol, date, ratio
    diagnostics: dict


def canonical_symbols(eod: pd.DataFrame, changes: pd.DataFrame) -> pd.Series:
    """Map each (date, symbol) row to the company's latest symbol, following rename chains A->B->C."""
    nxt = {}
    for r in changes.sort_values("change_date").itertuples():
        nxt.setdefault(r.old_symbol, []).append((r.change_date, r.new_symbol))
    cache: dict = {}

    def final(sym: str, on: object) -> str:
        key = (sym, on)
        if key in cache:
            return cache[key]
        out, seen = sym, set()
        while out in nxt and out not in seen:
            seen.add(out)
            later = [n for d, n in nxt[out] if d > on]
            if not later:
                break
            out = later[0]
        cache[key] = out
        return out

    olds = set(nxt)
    canon = eod["symbol"].copy()
    mask = eod["symbol"].isin(olds)
    canon[mask] = [final(s, d) for s, d in zip(eod.loc[mask, "symbol"], eod.loc[mask, "date"])]
    return canon


def adjustment_factors(dates: pd.DatetimeIndex, actions: pd.DataFrame) -> pd.Series:
    """F_t = product of factors with ex-date after t; adjusted price = raw / F_t."""
    f = pd.Series(1.0, index=dates)
    for a in actions.itertuples():
        if a.factor and a.factor > 0 and a.factor != 1:
            f[dates < pd.Timestamp(a.ex_date)] *= float(a.factor)
    return f


def adjust_series(g: pd.DataFrame, actions: pd.DataFrame, treatment: str) -> tuple[pd.DataFrame, list[dict]]:
    """g: one symbol's rows (date-indexed, ascending) with open, close. Returns adjusted open/close and breaks."""
    f = adjustment_factors(g.index, actions)
    o, c = g["open"] / f, g["close"] / f
    ratio = c / c.shift(1)
    action_days = {pd.Timestamp(d) for d in actions["ex_date"]} if len(actions) else set()
    brk = ratio[((ratio < BREAK_LOW) | (ratio > BREAK_HIGH)) & ~ratio.index.isin(list(action_days))]
    breaks = [{"date": d, "ratio": float(v)} for d, v in brk.items()]
    if treatment == "primary" and len(brk):
        splice = pd.Series(1.0, index=g.index)
        for d, v in brk.items():
            splice[g.index < d] *= v        # rescale history so the move on d becomes zero
        o, c = o * splice, c * splice
    return pd.DataFrame({"open": o, "close": c}, index=g.index), breaks


def build(eod: pd.DataFrame, actions: pd.DataFrame, changes: pd.DataFrame, treatment: str = "primary",
          keep_rank: int = 600, min_history: int = 126) -> PitData:
    eod = eod.copy()
    eod["date"] = pd.to_datetime(eod["date"])
    eod["canon"] = canonical_symbols(eod.assign(date=eod["date"].dt.date), changes)
    actions = actions.copy()
    if len(actions):
        actions["canon"] = canonical_symbols(actions.rename(columns={"ex_date": "date"})[["symbol", "date"]], changes).values
    eod = eod.sort_values(["canon", "date"]).drop_duplicates(["canon", "date"], keep="last")
    dates = pd.DatetimeIndex(sorted(eod["date"].unique()))

    # liquidity rank (own sessions): median traded value over the last 126 sessions, needs 126 sessions of history
    tv = eod.pivot(index="date", columns="canon", values="traded_value").reindex(dates)
    traded = tv.notna()
    med = pd.DataFrame({s: tv[s].dropna().rolling(min_history, min_periods=min_history).median()
                        for s in tv.columns}).reindex(dates)
    med = med.where(traded)
    rank = med.rank(axis=1, ascending=False, method="first")
    ever = rank.columns[(rank <= keep_rank).any(axis=0)]
    rank, med, tv = rank[ever], med[ever], tv[ever]

    rows, all_breaks = {}, []
    by_sym = {k: v for k, v in eod[eod["canon"].isin(set(ever))].groupby("canon")}
    act_by = {k: v for k, v in actions.groupby("canon")} if len(actions) else {}
    empty_actions = actions.iloc[0:0] if len(actions) else pd.DataFrame(columns=["ex_date", "factor"])
    for s in ever:
        g = by_sym[s].set_index("date")[["open", "close", "traded_value"]]
        a = act_by.get(s, empty_actions)
        adj, br = adjust_series(g, a, treatment)
        all_breaks += [{"symbol": s, **b} for b in br]
        c = adj["close"]
        feat = pd.DataFrame({
            "open": adj["open"], "close": c,
            "mom_126_21": c.shift(21) / c.shift(147) - 1,
            "adv20": g["traded_value"].rolling(20, min_periods=20).mean(),
            "bars": np.arange(1, len(g) + 1, dtype=float),
        }, index=g.index)
        rows[s] = feat
    cols = list(rows)
    f = {k: pd.DataFrame({s: rows[s][k] for s in cols}).reindex(dates) for k in ("open", "close", "mom_126_21", "adv20", "bars")}
    f["adv60"] = med          # factors.liquidity_controls buckets on panel["adv60"]: here the 126-session median
    f["liq_rank"] = rank
    panel = Panel(dates, cols, f, pd.DataFrame(False, index=dates, columns=cols))
    diag = {"symbols_ranked_ever_top_%d" % keep_rank: len(cols), "sessions": len(dates),
            "first": str(dates[0].date()), "last": str(dates[-1].date()),
            "unexplained_breaks": len(all_breaks), "treatment": treatment}
    return PitData(panel, rank, pd.DataFrame(all_breaks), diag)


def eligibility(pit: PitData, lo: int, hi: int, min_adv_inr: float) -> pd.DataFrame:
    """Rank in [lo, hi] on that date, ADV20 >= min_adv, >= 147 sessions so momentum is defined."""
    r = pit.rank
    p = pit.panel
    return ((r >= lo) & (r <= hi) & (p["adv20"] >= min_adv_inr) & (p["bars"] >= 147)).fillna(False)
