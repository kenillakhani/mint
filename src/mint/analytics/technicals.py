"""Deterministic technical indicators on daily OHLCV.

Input frames are indexed by date (ascending) with columns open, high, low, close, volume.
Definitions follow the standard references (Wilder 1978 for RSI/ATR; Appel for MACD) and are
unit-tested against hand-computed values in tests/test_technicals.py.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def wilder_smooth(s: pd.Series, n: int) -> pd.Series:
    """Wilder's smoothing: seed with the simple mean of the first n values, then
    x_t = x_{t-1} + (v_t - x_{t-1}) / n."""
    values = s.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    valid = np.flatnonzero(~np.isnan(values))
    if len(valid) < n:
        return pd.Series(out, index=s.index)
    start = valid[0]
    seed_end = start + n
    if np.isnan(values[start:seed_end]).any():
        return pd.Series(out, index=s.index)
    out[seed_end - 1] = values[start:seed_end].mean()
    for i in range(seed_end, len(values)):
        v = values[i]
        out[i] = out[i - 1] if np.isnan(v) else out[i - 1] + (v - out[i - 1]) / n
    return pd.Series(out, index=s.index)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = wilder_smooth(gain.iloc[1:], n).reindex(close.index)
    avg_loss = wilder_smooth(loss.iloc[1:], n).reindex(close.index)
    rs = avg_gain / avg_loss
    out = 100 - 100 / (1 + rs)
    # All-gain windows: avg_loss == 0 -> RSI 100; flat windows (both 0) -> 50 by convention.
    out = out.where(avg_loss != 0, 100.0)
    out = out.where(~((avg_gain == 0) & (avg_loss == 0)), 50.0)
    return out.where(avg_gain.notna())


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    ranges = pd.concat(
        [df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()], axis=1
    )
    tr = ranges.max(axis=1, skipna=True)
    tr.iloc[0] = df["high"].iloc[0] - df["low"].iloc[0]
    return tr


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return wilder_smooth(true_range(df), n)


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def pct_return(close: pd.Series, n: int) -> pd.Series:
    return close / close.shift(n) - 1


def swing_points(df: pd.DataFrame, k: int = 3) -> pd.DataFrame:
    """Fractal pivots: a swing high is a bar whose high is the maximum of the 2k+1 bars centred on it
    (likewise lows); with equal highs inside the window (double tops) only the first bar counts.
    The last k bars can never be confirmed pivots - this avoids look-ahead."""
    highs, lows = df["high"].to_numpy(), df["low"].to_numpy()
    is_high = np.zeros(len(df), dtype=bool)
    is_low = np.zeros(len(df), dtype=bool)
    for i in range(k, len(df) - k):
        window_h = highs[i - k : i + k + 1]
        window_l = lows[i - k : i + k + 1]
        if highs[i] == window_h.max() and int(np.argmax(window_h)) == k:
            is_high[i] = True
        if lows[i] == window_l.min() and int(np.argmin(window_l)) == k:
            is_low[i] = True
    return pd.DataFrame({"swing_high": is_high, "swing_low": is_low}, index=df.index)


def relative_strength(close: pd.Series, benchmark: pd.Series, n: int) -> pd.Series:
    """Excess return over n bars vs benchmark (aligned on dates; missing benchmark dates forward-filled
    at most 3 sessions)."""
    bench = benchmark.reindex(close.index).ffill(limit=3)
    return pct_return(close, n) - pct_return(bench, n)


def compute_indicators(df: pd.DataFrame, benchmark_close: pd.Series | None = None) -> pd.DataFrame:
    """Full indicator frame used by setups, scoring and charts."""
    out = df.copy()
    c = out["close"]
    out["sma20"] = sma(c, 20)
    out["sma50"] = sma(c, 50)
    out["sma200"] = sma(c, 200)
    out["ema20"] = ema(c, 20)
    out["rsi14"] = rsi(c, 14)
    out["atr14"] = atr(out, 14)
    out = out.join(macd(c))
    out["vol_avg20"] = sma(out["volume"], 20)
    out["vol_ratio"] = out["volume"] / out["vol_avg20"].shift(1)
    out["traded_value"] = out["close"] * out["volume"]
    out["adv20_value"] = sma(out["traded_value"], 20)
    out["high_252"] = out["high"].rolling(252, min_periods=200).max()
    out["low_252"] = out["low"].rolling(252, min_periods=200).min()
    for n in (5, 21, 63, 126):
        out[f"ret_{n}"] = pct_return(c, n)
    # 126-session return ending 21 sessions ago: the momentum form supported out of sample (docs/hypotheses.md, H1r)
    out["mom_126_21"] = c.shift(21) / c.shift(147) - 1
    if benchmark_close is not None:
        out["rs_63"] = relative_strength(c, benchmark_close, 63)
        out["rs_126"] = relative_strength(c, benchmark_close, 126)
    return out


def trend_state(row: pd.Series, sma200_slope: float | None) -> str:
    """Coarse classification of the latest bar. Returns 'uptrend', 'downtrend', 'sideways' or 'unknown'."""
    c, s50, s200 = row.get("close"), row.get("sma50"), row.get("sma200")
    if any(pd.isna(x) for x in (c, s50, s200)):
        return "unknown"
    if c > s50 > s200 and (sma200_slope or 0) > 0:
        return "uptrend"
    if c < s50 < s200 and (sma200_slope or 0) < 0:
        return "downtrend"
    return "sideways"
