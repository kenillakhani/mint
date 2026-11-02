"""Live signal detectors around the swing-setup rules. Pure functions, no I/O.

* provisional_frame: today's live quote as a provisional daily bar, so `setups.evaluate` (the backtested rule code)
  can answer "if the session closed here, would the rule trigger, and with which levels?".
* breakout_watch / support_watch: the setup rules with one condition still missing ("setting up"): a tight base
  just under its high, or an uptrend sitting on support without the bounce bar yet. Watch items, never trade plans.
* price_triggers: plain facts about today versus prior sessions (new 52-week high, gaps, volume surge, 20-day
  breakdown). Informational; not tested as signals.

Thresholds live in config `signals:`; the setup thresholds are the same `setups:` block the live rules use.
"""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd


def quote_date(q: dict) -> date | None:
    """Session date of a live quote (its exchange timestamp, IST)."""
    ts = q.get("as_of")
    if not ts:
        return None
    try:
        t = pd.Timestamp(ts)
    except (TypeError, ValueError):
        return None
    if t.tzinfo is not None:
        t = t.tz_convert("Asia/Kolkata")
    return t.date()


def provisional_frame(bars: pd.DataFrame, q: dict | None) -> tuple[pd.DataFrame, bool]:
    """bars: date-indexed open/high/low/close/volume. Returns (frame, live). A quote for a session after the last
    stored bar is appended as that session's bar (close = last traded price, volume = volume so far); otherwise the
    stored bars are returned unchanged."""
    if not q or q.get("ltp") is None or bars.empty:
        return bars, False
    d = quote_date(q)
    if d is None or d <= bars.index[-1].date():
        return bars, False
    ltp = float(q["ltp"])
    o = float(q["open"]) if q.get("open") else ltp
    hi = max(x for x in (q.get("high"), ltp, o) if x is not None)
    lo = min(x for x in (q.get("low"), ltp, o) if x is not None)
    row = pd.DataFrame({"open": [o], "high": [float(hi)], "low": [float(lo)], "close": [ltp],
                        "volume": [float(q.get("volume") or 0.0)]}, index=pd.DatetimeIndex([pd.Timestamp(d)]))
    return pd.concat([bars[["open", "high", "low", "close", "volume"]], row]), True


def breakout_watch(ind: pd.DataFrame, breakout_cfg: dict, watch_atr: float) -> dict | None:
    """Tight base, above SMA50, close at or below the base high but within `watch_atr` ATR of it: the breakout
    rule minus the breakout itself. Mirrors detect_breakout's base definition (the N bars before the latest)."""
    n = breakout_cfg["base_length"]
    if len(ind) < n + 2:
        return None
    last = ind.iloc[-1]
    base = ind.iloc[-n - 1:-1]
    level, base_low = float(base["high"].max()), float(base["low"].min())
    close, a, s50 = float(last["close"]), last.get("atr14"), last.get("sma50")
    if pd.isna(a) or pd.isna(s50) or a <= 0 or level <= 0:
        return None
    width = (level - base_low) / level * 100
    gap = level - close
    if close > level or gap > watch_atr * float(a) or width > breakout_cfg["max_base_width_pct"] or close <= float(s50):
        return None
    return {"level": round(level, 2), "base_low": round(base_low, 2), "base_width_pct": round(width, 2),
            "distance_atr": round(gap / float(a), 2), "distance_pct": round(gap / close * 100, 2),
            "vol_ratio": None if pd.isna(last.get("vol_ratio")) else round(float(last["vol_ratio"]), 2)}


def support_watch(ind: pd.DataFrame, pullback_cfg: dict) -> dict | None:
    """Every pullback condition except the bounce bar: an established uptrend resting on SMA20/SMA50 with neutral
    RSI, still waiting for a close above the prior close."""
    if len(ind) < 22:
        return None
    last, prev = ind.iloc[-1], ind.iloc[-2]
    vals = [last.get(k) for k in ("close", "atr14", "sma20", "sma50", "sma200", "rsi14")]
    if any(pd.isna(v) for v in vals) or pd.isna(ind["sma200"].iloc[-21]):
        return None
    close, a, s20, s50, s200, r = (float(v) for v in vals)
    slope = float(ind["sma200"].iloc[-1] - ind["sma200"].iloc[-21])
    d20, d50 = abs(close - s20), abs(close - s50)
    support, dist = (s20, d20) if d20 <= d50 else (s50, d50)
    ok = (close > s200 and s50 > s200 and slope > 0 and dist / a <= pullback_cfg["max_distance_atr"]
          and close >= s50 - a and pullback_cfg["rsi_min"] <= r <= pullback_cfg["rsi_max"] and close <= float(prev["close"]))
    if not ok:
        return None
    return {"support": round(support, 2), "support_ma": "SMA20" if support == s20 else "SMA50",
            "distance_atr": round(dist / a, 2), "rsi": round(r, 1), "trigger_above": round(float(prev["close"]), 2)}


def price_triggers(q: dict, prior: dict, cfg: dict) -> list[dict]:
    """Facts about the live session versus prior sessions. prior: prev_close, high52, high20, low20, avg_vol20
    (all from sessions before the quote's session, split adjusted)."""
    out: list[dict] = []
    ltp, o, vol = q.get("ltp"), q.get("open"), q.get("volume")
    if ltp is None:
        return out
    prev = q.get("prev_close") or prior.get("prev_close")
    h52, l20, av = prior.get("high52"), prior.get("low20"), prior.get("avg_vol20")
    if h52 and ltp > h52:
        out.append({"signal": "new_52w_high", "direction": "long", "level": round(h52, 2),
                    "detail": f"Trading above the prior 52-week high of {h52:,.2f}"})
    if prev and o:
        g = (o / prev - 1) * 100
        if abs(g) >= cfg["gap_pct"]:
            out.append({"signal": "gap_up" if g > 0 else "gap_down", "direction": "long" if g > 0 else "short",
                        "level": round(prev, 2), "value": round(g, 2),
                        "detail": f"Opened {g:+.1f}% versus the previous close of {prev:,.2f}"})
    if av and vol and vol >= cfg["volume_multiple"] * av:
        out.append({"signal": "volume_surge", "direction": "neutral", "value": round(vol / av, 2),
                    "detail": f"Volume so far is {vol / av:.1f}x a full day's 20-day average"})
    if l20 and ltp < l20:
        out.append({"signal": "breakdown_20d", "direction": "short", "level": round(l20, 2),
                    "detail": f"Below the 20-day low of {l20:,.2f}"})
    return out


def is_session_live(quotes_as_of: str | None, last_stored: date | None) -> bool:
    if not quotes_as_of or last_stored is None:
        return False
    d = quote_date({"as_of": quotes_as_of})
    return bool(d and d > last_stored)


def to_date(v) -> date | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return pd.Timestamp(v).date()
