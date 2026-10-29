"""Data-quality checks. Each returns a list of issue dicts: {severity, check_name, detail}.
Issues are stored (data_issues table) and surfaced in the UI; they never silently alter data."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd


def _issue(severity: str, check: str, detail: str) -> dict:
    return {"severity": severity, "check_name": check, "detail": detail}


def check_bars(bars: pd.DataFrame, actions: pd.DataFrame | None = None, today: date | None = None,
               max_move: float = 0.20, stale_business_days: int = 4) -> list[dict]:
    issues: list[dict] = []
    if bars.empty:
        return [_issue("error", "no_bars", "provider returned no price bars")]
    b = bars.sort_values("date")
    dup = b["date"].duplicated().sum()
    if dup:
        issues.append(_issue("error", "duplicate_dates", f"{dup} duplicated dates"))
    bad_ohlc = b[(b["high"] < b[["open", "close"]].max(axis=1) - 1e-6) | (b["low"] > b[["open", "close"]].min(axis=1) + 1e-6)]
    if len(bad_ohlc):
        issues.append(_issue("warning", "ohlc_inconsistent", f"{len(bad_ohlc)} bars where high/low do not bound open/close, "
                                                             f"e.g. {bad_ohlc['date'].iloc[0]}"))
    nonpos = b[(b[["open", "high", "low", "close"]] <= 0).any(axis=1)]
    if len(nonpos):
        issues.append(_issue("error", "non_positive_price", f"{len(nonpos)} bars with price <= 0"))
    missing = b[b[["open", "high", "low", "close"]].isna().any(axis=1)]
    if len(missing):
        issues.append(_issue("warning", "missing_values", f"{len(missing)} bars with missing OHLC"))
    zero_vol = int((b["volume"] == 0).sum())
    if zero_vol:
        issues.append(_issue("info", "zero_volume", f"{zero_vol} bars with zero volume"))

    dates = pd.to_datetime(b["date"])
    gaps = np.busday_count(dates.iloc[:-1].values.astype("datetime64[D]"), dates.iloc[1:].values.astype("datetime64[D]"))
    big = np.flatnonzero(gaps > 4)
    if len(big):
        i = big[0]
        issues.append(_issue("warning", "date_gap", f"{len(big)} gaps > 4 business days, first after {b['date'].iloc[i]}"))

    split_dates = set()
    if actions is not None and not actions.empty:
        split_dates = set(actions.loc[actions["action_type"] == "split", "ex_date"])
    ret = b["close"].pct_change()
    jumps = b[(ret.abs() > max_move) & ~b["date"].isin(split_dates)]
    if len(jumps):
        issues.append(_issue("warning", "extreme_move", f"{len(jumps)} daily moves > {max_move:.0%} without a split, "
                                                        f"e.g. {jumps['date'].iloc[0]} ({ret[jumps.index[0]]:+.1%})"))
    if today is not None:
        lag = int(np.busday_count(np.datetime64(b["date"].iloc[-1]), np.datetime64(today)))
        if lag > stale_business_days:
            issues.append(_issue("warning", "stale", f"last bar {b['date'].iloc[-1]} is {lag} business days old"))
    return issues


def drop_placeholder_bars(bars: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Remove provider placeholder rows: zero volume AND open == high == low == close. Yahoo emits these for
    some NSE holidays; kept, they understate ATR and volume averages. Removal is logged, never silent."""
    if bars.empty:
        return bars, []
    flat = (bars["volume"] == 0) & (bars["open"] == bars["high"]) & (bars["high"] == bars["low"]) & (bars["low"] == bars["close"])
    if not flat.any():
        return bars, []
    dates = ", ".join(str(d) for d in bars.loc[flat, "date"].head(5))
    return bars[~flat].reset_index(drop=True), [_issue("info", "placeholder_bars_removed",
                                                       f"removed {int(flat.sum())} zero-volume flat bars ({dates})")]


def price_discontinuities(bars: pd.DataFrame, split_dates: set | None = None, threshold: float = 0.20,
                          lookback: int = 260) -> list[str]:
    """Human-readable flags for large one-day moves without a recorded split in the recent window: often a
    demerger or other corporate action the provider did not adjust (returns and 52-week levels are then distorted)."""
    b = bars.iloc[-lookback:]
    ret = b["close"].pct_change()
    hits = b[(ret.abs() > threshold) & ~b["date"].isin(split_dates or set())]
    return [f"price discontinuity {d} ({ret[i]:+.0%}): possible unadjusted corporate action - returns, RS and "
            f"52-week levels may be distorted" for i, d in zip(hits.index, hits["date"])]


def reconcile_closes(primary: pd.DataFrame, reference: pd.DataFrame, tolerance_pct: float = 0.5,
                     primary_name: str = "yahoo", reference_name: str = "nse_bhavcopy") -> tuple[list[dict], int]:
    """Compare closes on overlapping dates. Returns (issues, n_compared). Differences are reported, not resolved:
    the official exchange close is the documented tie-breaker for the latest unadjusted price."""
    m = primary[["date", "close"]].merge(reference[["date", "close"]], on="date", suffixes=("_p", "_r"))
    if m.empty:
        return [], 0
    m["diff_pct"] = (m["close_p"] / m["close_r"] - 1) * 100
    bad = m[m["diff_pct"].abs() > tolerance_pct]
    issues = []
    if len(bad):
        worst = bad.loc[bad["diff_pct"].abs().idxmax()]
        issues.append(_issue("warning", "source_conflict",
                             f"{primary_name} vs {reference_name} close differs > {tolerance_pct}% on {len(bad)}/{len(m)} "
                             f"sessions; worst {worst['date']}: {worst['close_p']:.2f} vs {worst['close_r']:.2f} "
                             f"({worst['diff_pct']:+.2f}%)"))
    return issues, len(m)
