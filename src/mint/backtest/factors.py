"""Panel tests for ranking and event hypotheses (protocol: docs/hypotheses.md, pre-registered).

A ranking hypothesis selects stocks on rebalance dates from causal features; an event hypothesis selects stocks
after an event. Both hold for a fixed horizon (entry next session's open, exit at the close of the H-th session)
and are compared with the equal-weight average of all eligible stocks over the SAME dates with the SAME costs.

Panel = DataFrames indexed by the union trading calendar, one column per instrument. Features are computed per
instrument on its own bars (so shifts respect that stock's trading days) and then aligned, which keeps every
value at date t a function of data up to t.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from mint.analytics.risk import CostModel
from mint.analytics.technicals import compute_indicators
from mint.backtest.metrics import cluster_bootstrap_mean
from mint.data import quality

IST = "Asia/Kolkata"


# ---------------------------------------------------------------- panel
@dataclass
class Panel:
    dates: pd.DatetimeIndex
    ids: list[str]
    f: dict[str, pd.DataFrame]   # feature name -> dates x instruments
    eligible: pd.DataFrame       # bool

    def __getitem__(self, k: str) -> pd.DataFrame:
        return self.f[k]


def _features(bars: pd.DataFrame) -> pd.DataFrame:
    b, _ = quality.drop_placeholder_bars(bars)
    df = b.copy()
    df.index = pd.to_datetime(df["date"])
    ind = compute_indicators(df[["open", "high", "low", "close", "volume"]].astype(float))
    c = ind["close"]
    out = pd.DataFrame({
        "open": ind["open"], "close": c, "atr": ind["atr14"], "adv20": ind["adv20_value"],
        "sma50": ind["sma50"], "sma200": ind["sma200"], "high252": ind["high_252"],
        "bars": np.arange(1, len(ind) + 1, dtype=float),
    }, index=ind.index)
    out["uptrend"] = ((c > ind["sma50"]) & (ind["sma50"] > ind["sma200"])
                      & (ind["sma200"] > ind["sma200"].shift(20))).astype(float)
    for L in (126, 252):
        for S in (0, 21):
            out[f"mom_{L}_{S}"] = c.shift(S) / c.shift(S + L) - 1
    out["near_high"] = c / ind["high_252"]
    out["adv60"] = ind["traded_value"].rolling(60, min_periods=60).mean()   # size proxy for matched controls
    return out


def build_panel(bars_by_id: dict[str, pd.DataFrame], min_adv_inr: float, min_bars: int = 210,
                exclude_ids: set[str] | None = None) -> Panel:
    """exclude_ids: instruments kept in the panel (prices) but never eligible (e.g. the NIFTY 100 when testing on
    the independent ex-100 universe)."""
    feats = {iid: _features(b) for iid, b in bars_by_id.items() if len(b) >= min_bars}
    ids = sorted(feats)
    dates = pd.DatetimeIndex(sorted(set().union(*[set(f.index) for f in feats.values()]))) if feats else pd.DatetimeIndex([])
    cols = next(iter(feats.values())).columns if feats else []
    f = {c: pd.DataFrame({iid: feats[iid][c] for iid in ids}).reindex(dates) for c in cols}
    eligible = ((f["bars"] >= min_bars) & f["sma200"].notna() & f["atr"].notna() & (f["adv20"] >= min_adv_inr)) \
        if feats else pd.DataFrame()
    if feats:
        eligible = eligible.fillna(False).astype(bool)
        for iid in exclude_ids or ():
            if iid in eligible.columns:
                eligible[iid] = False
    return Panel(dates, ids, f, eligible)


def liquidity_controls(panel: Panel, t: int, rets: pd.Series) -> pd.Series:
    """Per-instrument control return: equal-weight mean return of the instrument's quintile of 60-session average
    traded value among the given (eligible) stocks on decision date t. Stocks without adv60 are dropped."""
    liq = panel["adv60"].iloc[t].reindex(rets.index).dropna()
    if len(liq) < 10:
        return pd.Series(dtype=float)
    bucket = pd.qcut(liq.rank(method="first"), 5, labels=False)
    means = rets[liq.index].groupby(bucket).mean()
    return bucket.map(means).astype(float)


# ---------------------------------------------------------------- fixed-horizon returns
def horizon_returns(panel: Panel, entry_i: int, hold: int, costs: CostModel) -> pd.Series:
    """Net return per instrument for entry at the open of session `entry_i` and exit at the close of session
    entry_i + hold - 1. A stock without a bar on the entry session is excluded; a missing exit close is filled
    from at most 5 prior sessions (suspensions), otherwise excluded."""
    exit_i = entry_i + hold - 1
    if exit_i >= len(panel.dates):
        return pd.Series(dtype=float)
    entry = panel["open"].iloc[entry_i]
    closes = panel["close"].iloc[max(entry_i, exit_i - 5): exit_i + 1].ffill()
    exit_px = closes.iloc[-1]
    ok = entry.notna() & exit_px.notna() & (entry > 0)
    e, x = entry[ok].to_numpy(), exit_px[ok].to_numpy()
    buy = np.array([costs.side_cost(p, "buy") + costs.slip(p) for p in e])
    sell = np.array([costs.side_cost(p, "sell") + costs.slip(p) for p in x])
    return pd.Series((x - sell) / (e + buy) - 1, index=entry[ok].index)


# ---------------------------------------------------------------- statistics
def block_bootstrap_mean(x: np.ndarray, block: int = 3, n_boot: int = 2000, seed: int = 7) -> tuple[float, float]:
    """Moving-block bootstrap CI for the mean of a time series (keeps short-range autocorrelation)."""
    n = len(x)
    if n < 4:
        return (math.nan, math.nan)
    rng = np.random.default_rng(seed)
    nb = math.ceil(n / block)
    starts = rng.integers(0, n - block + 1, size=(n_boot, nb))
    idx = (starts[..., None] + np.arange(block)).reshape(n_boot, -1)[:, :n]
    means = x[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(lo), float(hi)


def series_stats(excess: pd.Series, selected: pd.Series | None = None, control: pd.Series | None = None,
                 clusters: np.ndarray | None = None, periods_per_year: float | None = None) -> dict:
    x = excess.dropna().to_numpy(dtype=float)
    n = len(x)
    if n == 0:
        return {"n": 0}
    sd = float(x.std(ddof=1)) if n > 1 else math.nan
    ci = cluster_bootstrap_mean(x, clusters) if clusters is not None else block_bootstrap_mean(x)
    out = {"n": n, "mean_excess_pct": float(x.mean() * 100), "ci95_pct": [ci[0] * 100, ci[1] * 100],
           "t_stat": float(x.mean() / (sd / math.sqrt(n))) if n > 1 and sd > 0 else None,
           "hit_rate": float((x > 0).mean()), "median_excess_pct": float(np.median(x) * 100)}
    if periods_per_year:
        out["annualised_excess_pct"] = float(((1 + x.mean()) ** periods_per_year - 1) * 100)
    if selected is not None:
        out["mean_selected_pct"] = float(selected.mean() * 100)
    if control is not None:
        out["mean_control_pct"] = float(control.mean() * 100)
    return out


SPLITS = ("train", "validation", "test")


def split_of(d: pd.Timestamp, bounds: dict) -> str:
    if d <= pd.Timestamp(bounds["train_end"]):
        return "train"
    if d <= pd.Timestamp(bounds["validation_end"]):
        return "validation"
    return "test"


# ---------------------------------------------------------------- ranking hypotheses
@dataclass
class RankingConfig:
    name: str
    feature: str | None           # panel feature to rank (higher = better); None with a boolean filter
    top_fraction: float | None = None
    boolean_feature: str | None = None
    hold: int = 21
    rebalance: int = 21
    control: str = "universe"     # universe (equal-weight eligible) | liquidity (matched liquidity quintile)


def run_ranking(panel: Panel, cfg: RankingConfig, costs: CostModel, bounds: dict, min_universe: int = 30) -> dict:
    n = len(panel.dates)
    counts = panel.eligible.sum(axis=1).to_numpy()
    start = int(np.argmax(counts >= min_universe)) if (counts >= min_universe).any() else n
    rows, quint = [], []
    for t in range(start, n - cfg.hold - 1, cfg.rebalance):
        rets = horizon_returns(panel, t + 1, cfg.hold, costs)
        elig = panel.eligible.iloc[t]
        pool = [i for i in rets.index if elig.get(i, False)]
        if len(pool) < min_universe:
            continue
        r = rets[pool]
        if cfg.control == "liquidity":
            ctrl = liquidity_controls(panel, t, r)
            if len(ctrl) < min_universe:
                continue
            r = r[ctrl.index]
            pool = list(ctrl.index)
        else:
            ctrl = pd.Series(float(r.mean()), index=r.index)
        control = float(r.mean())
        if cfg.boolean_feature:
            mask = panel[cfg.boolean_feature].iloc[t][pool] > 0.5
            chosen = r[mask[mask].index]
        else:
            sig = panel[cfg.feature].iloc[t][pool].dropna()
            if len(sig) < min_universe:
                continue
            k = max(1, int(round(len(sig) * cfg.top_fraction)))
            chosen = r[sig.sort_values(ascending=False).index[:k]]
            q = pd.qcut(sig.rank(method="first"), 5, labels=False)
            quint.append({"date": panel.dates[t], **{f"Q{b + 1}": float((r - ctrl)[q[q == b].index].mean()) for b in range(5)}})
        if chosen.empty:
            continue
        matched = float(ctrl[chosen.index].mean())
        rows.append({"date": panel.dates[t], "selected": float(chosen.mean()), "control": matched,
                     "excess": float((chosen - ctrl[chosen.index]).mean()), "n_selected": int(len(chosen)),
                     "n_universe": len(pool)})
    per = pd.DataFrame(rows)
    return _summarise(per, pd.DataFrame(quint), bounds, periods_per_year=252 / cfg.rebalance)


def _summarise(per: pd.DataFrame, quint: pd.DataFrame, bounds: dict, periods_per_year: float | None,
               cluster_by_month: bool = False) -> dict:
    if per.empty:
        return {"splits": {}, "periods": []}
    per = per.copy()
    per["split"] = [split_of(d, bounds) for d in per["date"]]
    out = {"splits": {}, "periods": [{"date": d.strftime("%Y-%m-%d"), "excess": round(float(e), 6), "split": s}
                                     for d, e, s in zip(per["date"], per["excess"], per["split"])]}
    for s in ("all",) + SPLITS:
        g = per if s == "all" else per[per["split"] == s]
        clusters = g["date"].dt.strftime("%Y-%m").to_numpy() if cluster_by_month else None
        st = series_stats(g["excess"], g["selected"], g["control"], clusters, periods_per_year)
        if "n_selected" in g and len(g):
            st["avg_selected"] = float(g["n_selected"].mean())
        if not quint.empty:
            qq = quint.copy()
            qq["split"] = [split_of(d, bounds) for d in qq["date"]]
            qg = qq if s == "all" else qq[qq["split"] == s]
            st["quintile_excess_pct"] = {k: float(qg[k].mean() * 100) for k in ("Q1", "Q2", "Q3", "Q4", "Q5")} if len(qg) else {}
        out["splits"][s] = st
    return out


# ---------------------------------------------------------------- event hypothesis (post-earnings drift)
@dataclass
class EventConfig:
    name: str
    min_surprise_pct: float
    hold: int
    side: str = "long"            # long|pos: surprise >= k ; short_check|neg: surprise <= -k
    control: str = "universe"     # universe | liquidity


def earnings_entries(panel: Panel, earnings: dict[str, pd.DataFrame], dedup_days: int = 5) -> pd.DataFrame:
    """One row per usable event: instrument, event IST date, entry index (2nd session after the event date),
    surprise %. Events with no estimate or no reported EPS are dropped; near-duplicate timestamps collapse."""
    rows = []
    cal = panel.dates
    for iid, e in earnings.items():
        if iid not in panel.ids or e is None or e.empty:
            continue
        ev = e.dropna(subset=["eps_reported", "eps_estimate", "surprise_pct"]).copy()
        if ev.empty:
            continue
        ev["d"] = pd.to_datetime(ev["event_time"], utc=True).dt.tz_convert(IST).dt.tz_localize(None).dt.normalize()
        ev = ev.sort_values("d")
        ev = ev[ev["d"].diff().dt.days.fillna(999) > dedup_days]
        for r in ev.itertuples():
            after = cal.searchsorted(r.d, side="right")   # first session strictly after the event date
            entry_i = after + 1                            # second session after
            if entry_i >= len(cal):
                continue
            rows.append({"instrument_id": iid, "event_date": r.d, "entry_i": int(entry_i),
                         "surprise_pct": float(r.surprise_pct)})
    return pd.DataFrame(rows)


def run_event(panel: Panel, events: pd.DataFrame, cfg: EventConfig, costs: CostModel, bounds: dict,
              cache: dict | None = None) -> dict:
    cache = {} if cache is None else cache
    rows = []
    for r in events.itertuples():
        positive = cfg.side in ("long", "pos")
        hit = r.surprise_pct >= cfg.min_surprise_pct if positive else r.surprise_pct <= -cfg.min_surprise_pct
        if not hit:
            continue
        decision_i = r.entry_i - 1
        if not panel.eligible.iloc[decision_i].get(r.instrument_id, False):
            continue
        key = (r.entry_i, cfg.hold, cfg.control)
        if key not in cache:
            rets = horizon_returns(panel, r.entry_i, cfg.hold, costs)
            elig = panel.eligible.iloc[decision_i]
            pool = rets[[i for i in rets.index if elig.get(i, False)]]
            if cfg.control == "liquidity":
                ctrl = liquidity_controls(panel, decision_i, pool)
            else:
                ctrl = pd.Series(float(pool.mean()) if len(pool) else math.nan, index=pool.index)
            cache[key] = (rets, ctrl)
        rets, ctrl = cache[key]
        if r.instrument_id not in rets.index or r.instrument_id not in ctrl.index or math.isnan(ctrl[r.instrument_id]):
            continue
        control = float(ctrl[r.instrument_id])
        sel = float(rets[r.instrument_id])
        rows.append({"date": r.event_date, "selected": sel, "control": control, "excess": sel - control,
                     "instrument_id": r.instrument_id, "surprise_pct": r.surprise_pct})
    per = pd.DataFrame(rows)
    res = _summarise(per, pd.DataFrame(), bounds, periods_per_year=None, cluster_by_month=True)
    res["events"] = len(per)
    return res


def event_quintiles(panel: Panel, events: pd.DataFrame, hold: int, costs: CostModel, cache: dict | None = None) -> dict:
    """Monotonicity check: mean excess % by surprise quintile over all usable events (pooled across splits)."""
    ev = run_event_rows(panel, events, hold, costs, cache)
    if len(ev) < 10:
        return {}
    ev["q"] = pd.qcut(ev["surprise_pct"].rank(method="first"), 5, labels=[f"Q{i}" for i in range(1, 6)])
    return {str(k): float(v * 100) for k, v in ev.groupby("q", observed=True)["excess"].mean().items()}


def run_event_rows(panel: Panel, events: pd.DataFrame, hold: int, costs: CostModel, cache: dict | None = None) -> pd.DataFrame:
    cache = {} if cache is None else cache
    rows = []
    for r in events.itertuples():
        decision_i = r.entry_i - 1
        if not panel.eligible.iloc[decision_i].get(r.instrument_id, False):
            continue
        key = (r.entry_i, hold, "rows-universe")
        if key not in cache:
            rets = horizon_returns(panel, r.entry_i, hold, costs)
            elig = panel.eligible.iloc[decision_i]
            pool = [i for i in rets.index if elig.get(i, False)]
            cache[key] = (rets, float(rets[pool].mean()) if pool else math.nan)
        rets, control = cache[key]
        if r.instrument_id in rets.index and not math.isnan(control):
            rows.append({"surprise_pct": r.surprise_pct, "excess": float(rets[r.instrument_id]) - control})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- registry (mirrors docs/hypotheses.md)
def registry_iteration4() -> dict[str, list]:
    """Mirrors the iteration-4 section of docs/hypotheses.md (pre-registered in commit 79b75c2)."""
    h5 = [RankingConfig(v, v, 0.2) for v in ("rev_yoy", "ni_yoy", "fm_composite")]
    h6 = [EventConfig(f"k{k:g}_H{H}", k, H) for k in (1.0, 2.0) for H in (21, 42)]
    h7 = [RankingConfig(v, v, 0.2) for v in ("ttm_op_margin", "ttm_net_margin")]
    h8 = [RankingConfig(v, v, 0.2) for v in ("earnings_yield", "sales_yield")]
    return {"H5_fundamental_momentum": h5, "H6_sue_drift": h6, "H7_profitability": h7, "H8_value": h8}


def registry_iteration5() -> dict[str, list]:
    """Mirrors the iteration-5 section of docs/hypotheses.md (pre-registered in commit 712f140)."""
    return {
        "H1r_momentum_confirm": [RankingConfig("L126_S21_top10", "mom_126_21", 0.1, control="liquidity")],
        "H5r_fundamental_momentum_confirm": [RankingConfig("rev_yoy", "rev_yoy", 0.2, control="liquidity")],
        "H9a_negative_sue_reversal": [EventConfig(f"k{k:g}", k, 21, side="neg", control="liquidity") for k in (1.0, 2.0)],
        "H9b_negative_gap_reversal": [EventConfig(f"x{x:g}", x, 21, side="neg", control="liquidity") for x in (3.0, 6.0)],
    }


CONFIRMATORY = {"H1r_momentum_confirm", "H5r_fundamental_momentum_confirm"}


def verdict_confirmatory(res: dict) -> str:
    """Pre-registered (iteration 5): supported = full-period mean > 0 with t >= 2 and >= 2 of 3 splits positive;
    inconclusive = full-period mean > 0 with t < 2; otherwise not supported."""
    a = res["splits"].get("all", {})
    if not a.get("n") or (a.get("mean_excess_pct") or 0) <= 0:
        return "not supported"
    positive = sum(1 for s in SPLITS if (res["splits"].get(s, {}).get("mean_excess_pct") or -1) > 0)
    if (a.get("t_stat") or 0) >= 2.0 and positive >= 2:
        return "supported"
    return "inconclusive"


def gap_events(panel: Panel, filings: pd.DataFrame) -> pd.DataFrame:
    """H9b: one event per (instrument, quarter) at the earliest dissemination across that quarter's filings.
    Reaction session R = first session whose 09:15 IST open is after the dissemination time; gap = open(R) /
    close(R-1) - 1 (in %, stored as surprise_pct); entry at the open of R+1."""
    rows = []
    if filings is None or filings.empty:
        return pd.DataFrame(rows)
    f = filings.copy()
    f["d"] = pd.to_datetime(f["disseminated_at"], utc=True).dt.tz_convert(IST)
    first = f.sort_values("d").drop_duplicates(["instrument_id", "period_end"])
    cal = panel.dates
    for r in first.itertuples():
        if r.instrument_id not in panel.ids:
            continue
        day = pd.Timestamp(r.d.date())
        i = cal.searchsorted(day, side="left")
        before_open = r.d.hour < 9 or (r.d.hour == 9 and r.d.minute < 15)
        if not (i < len(cal) and cal[i] == day and before_open):
            i = cal.searchsorted(day, side="right")
        if i < 1 or i + 1 >= len(cal):
            continue
        o, c_prev = panel["open"][r.instrument_id].iloc[i], panel["close"][r.instrument_id].iloc[i - 1]
        if pd.isna(o) or pd.isna(c_prev) or c_prev <= 0:
            continue
        rows.append({"instrument_id": r.instrument_id, "event_date": day, "entry_i": int(i + 1),
                     "surprise_pct": float((o / c_prev - 1) * 100), "reaction_i": int(i)})
    return pd.DataFrame(rows)


REGISTRIES = {"iteration3": lambda: registry(), "iteration4": lambda: registry_iteration4(),
              "iteration5": lambda: registry_iteration5()}


def registry() -> dict[str, list]:
    h1 = [RankingConfig(f"L{L}_S{S}_top{int(f * 100)}", f"mom_{L}_{S}", f) for L in (126, 252) for S in (0, 21) for f in (0.1, 0.2)]
    h2 = [RankingConfig(f"top{int(f * 100)}", "near_high", f) for f in (0.1, 0.2)]
    h3 = [EventConfig(f"k{k}_H{H}", k, H) for k in (5, 10) for H in (21, 42)]
    h4 = [RankingConfig("uptrend_all", None, None, boolean_feature="uptrend")]
    return {"H1_momentum": h1, "H2_near_52w_high": h2, "H3_post_earnings_drift": h3, "H4_trend_filter": h4}


def verdict(chosen: dict) -> str:
    """Pre-registered rule (docs/hypotheses.md)."""
    tr, va, te = (chosen["splits"].get(s, {}) for s in SPLITS)
    if not tr.get("n") or (tr.get("t_stat") or 0) < 2.0:
        return "not supported"
    if (va.get("mean_excess_pct") or -1) > 0 and (te.get("mean_excess_pct") or -1) > 0:
        return "supported"
    return "inconclusive"
