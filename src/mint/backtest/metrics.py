"""Backtest statistics.

R multiple = net P&L per share / planned risk per share (entry - stop). Expectancy = mean R.
Confidence intervals use a CLUSTER bootstrap over signal months: trades in the same month share market
conditions, so resampling individual trades would overstate precision.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from mint.backtest.engine import CLOSED


def closed(trades: pd.DataFrame) -> pd.DataFrame:
    return trades[trades["exit_reason"].isin(CLOSED)]


def max_drawdown_r(r: pd.Series, exit_dates: pd.Series) -> float:
    """Peak-to-trough of cumulative R with trades ordered by exit date (1R risked per trade)."""
    if r.empty:
        return 0.0
    cum = r.loc[exit_dates.sort_values(kind="stable").index].cumsum()
    return float((cum.cummax() - cum).max())


def cluster_bootstrap_mean(r: np.ndarray, clusters: np.ndarray, n_boot: int = 2000, seed: int = 7) -> tuple[float, float]:
    if len(r) < 2:
        return (math.nan, math.nan)
    rng = np.random.default_rng(seed)
    labels = np.unique(clusters)
    groups = [r[clusters == g] for g in labels]
    sums = np.array([g.sum() for g in groups])
    counts = np.array([len(g) for g in groups])
    idx = rng.integers(0, len(labels), size=(n_boot, len(labels)))
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(lo), float(hi)


def cluster_bootstrap_diff(a: pd.DataFrame, b: pd.DataFrame, n_boot: int = 2000, seed: int = 7) -> tuple[float, float, float]:
    """Mean R(a) - mean R(b) with months resampled jointly (keeps the regime pairing of signals and controls)."""
    if a.empty or b.empty:
        return (math.nan, math.nan, math.nan)
    ma, mb = a["signal_date"].str[:7].to_numpy(), b["signal_date"].str[:7].to_numpy()
    labels = np.unique(np.r_[ma, mb])
    pos = {m: i for i, m in enumerate(labels)}
    def agg(df, months):
        s, c = np.zeros(len(labels)), np.zeros(len(labels))
        np.add.at(s, [pos[m] for m in months], df["r_net"].to_numpy())
        np.add.at(c, [pos[m] for m in months], 1)
        return s, c
    sa, ca = agg(a, ma)
    sb, cb = agg(b, mb)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(labels), size=(n_boot, len(labels)))
    with np.errstate(invalid="ignore", divide="ignore"):
        diffs = sa[idx].sum(1) / ca[idx].sum(1) - sb[idx].sum(1) / cb[idx].sum(1)
    diffs = diffs[~np.isnan(diffs)]
    point = a["r_net"].mean() - b["r_net"].mean()
    lo, hi = np.percentile(diffs, [2.5, 97.5]) if len(diffs) else (math.nan, math.nan)
    return float(point), float(lo), float(hi)


def summarize(trades: pd.DataFrame, seed: int = 7) -> dict:
    all_n = len(trades)
    c = closed(trades)
    out = {"signals": all_n, "n": len(c),
           "skipped_gap": int(trades["exit_reason"].astype(str).str.startswith("skipped").sum()),
           "censored": int((trades["exit_reason"] == "censored").sum())}
    if c.empty:
        return out
    r = c["r_net"].astype(float)
    wins, losses = r[r > 0], r[r <= 0]
    lo, hi = cluster_bootstrap_mean(r.to_numpy(), c["signal_date"].str[:7].to_numpy(), seed=seed)
    sd = float(r.std(ddof=1)) if len(r) > 1 else math.nan
    reasons = c["exit_reason"].value_counts(normalize=True)
    out.update({
        "win_rate": float((r > 0).mean()),
        "expectancy_r": float(r.mean()), "expectancy_ci95": [lo, hi],
        "median_r": float(r.median()), "std_r": sd,
        "t_stat_naive": float(r.mean() / (sd / math.sqrt(len(r)))) if len(r) > 1 and sd > 0 else None,
        "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else None,
        "avg_win_r": float(wins.mean()) if len(wins) else None, "avg_loss_r": float(losses.mean()) if len(losses) else None,
        "avg_ret_pct": float(c["ret_net_pct"].mean()),
        "avg_bars_held": float(c["bars_held"].mean()),
        "exit_target": float(reasons.get("target", 0) + reasons.get("gap_target", 0)),
        "exit_stop": float(reasons.get("stop", 0) + reasons.get("gap_stop", 0)),
        "exit_time": float(reasons.get("time", 0)),
        "gap_through_stop": int((c["exit_reason"] == "gap_stop").sum()),
        "worst_r": float(r.min()),
        "max_drawdown_r": max_drawdown_r(r, c["exit_date"]),
        "with_discontinuity": int(c["discontinuity"].sum()),
        "months": int(c["signal_date"].str[:7].nunique()),
    })
    if "planned_rr_net" in c and c["planned_rr_net"].notna().any():
        rr = float(c["planned_rr_net"].mean())
        out["avg_planned_rr_net"] = rr
        out["breakeven_win_rate_at_avg_rr"] = 1 / (1 + rr)
    return out


GROUP_ORDER = ["setup", "stream", "split"]


def summary_table(trades: pd.DataFrame, seed: int = 7) -> list[dict]:
    """One row per (setup, stream, split incl. 'all') with signal stats, both baselines and the edge vs each."""
    rows = []
    if trades.empty:
        return rows
    for (setup, stream), g in trades.groupby(["setup", "stream"], sort=True):
        for split in ("all", "train", "validation", "test"):
            s = g if split == "all" else g[g["split"] == split]
            sig = s[s["variant"] == "signal"]
            if sig.empty:
                continue
            row = {"setup": setup, "stream": stream, "split": split, "signal": summarize(sig, seed)}
            for base in ("random_same_date", "uptrend_same_date"):
                b = s[s["variant"] == base]
                row[base] = summarize(b, seed)
                row[f"edge_vs_{base}"] = cluster_bootstrap_diff(closed(sig), closed(b), seed=seed)
            rows.append(row)
    return rows
