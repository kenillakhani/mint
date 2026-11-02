from datetime import date

import pandas as pd
import pytest

import synth
from mint.analytics import setups, signals
from mint.analytics.technicals import compute_indicators

BREAKOUT = {"base_length": 20, "max_base_width_pct": 15.0, "min_volume_ratio": 1.5, "stop_atr": 1.0, "max_extension_atr": 1.5}
PULLBACK = {"max_distance_atr": 1.0, "rsi_min": 38, "rsi_max": 62, "swing_lookback": 15, "stop_buffer_atr": 0.25}


def _frame(bars: pd.DataFrame) -> pd.DataFrame:
    f = bars.copy()
    f.index = pd.to_datetime(f["date"])
    return f[["open", "high", "low", "close", "volume"]].astype(float)


def test_provisional_frame_appends_only_a_later_session():
    f = _frame(synth.uptrend_breakout())
    last = f.index[-1].date()
    q = {"ltp": 123.0, "open": 120.0, "high": 125.0, "low": 119.0, "volume": 5000, "as_of": f"{last + pd.Timedelta(days=3)}T10:15:00+05:30"}
    out, live = signals.provisional_frame(f, q)
    assert live and len(out) == len(f) + 1 and out["close"].iloc[-1] == 123.0 and out["high"].iloc[-1] == 125.0
    same_day = {**q, "as_of": f"{last}T15:30:00+05:30"}
    assert signals.provisional_frame(f, same_day)[1] is False
    assert signals.provisional_frame(f, None)[1] is False


def test_live_bar_runs_the_same_rule_code():
    """A breakout that only exists on today's live bar is found by setups.evaluate on the provisional frame."""
    f = _frame(synth.uptrend_breakout()).iloc[:-1]           # drop the breakout bar: no setup on stored data
    ind = compute_indicators(f)
    level = float(ind["high"].iloc[-20:].max())
    q = {"ltp": level * 1.01, "open": level * 0.995, "high": level * 1.012, "low": level * 0.99,
         "volume": float(f["volume"].tail(20).mean() * 3), "as_of": f"{f.index[-1].date() + pd.Timedelta(days=1)}T14:00:00+05:30"}
    out, live = signals.provisional_frame(f, q)
    p = setups.evaluate(compute_indicators(out), {"breakout": BREAKOUT, "pullback": PULLBACK, "target_projection_atr": 3.0},
                        {"min_reward_risk": 0.0, "min_adv_inr": 0, "slippage_bps": 10, "reference_position_inr": 100000,
                         "costs": {}} | _risk_costs())
    assert live and p.setup == "breakout" and p.entry == pytest.approx(q["ltp"]) and p.stop < p.entry


def _risk_costs():
    from mint.config import load_config
    return {k: v for k, v in load_config()["risk"].items() if k not in ("min_reward_risk", "min_adv_inr")}


def test_breakout_watch_needs_tight_base_just_under_the_level():
    f = _frame(synth.uptrend_breakout()).iloc[:-1]
    ind = compute_indicators(f)
    w = signals.breakout_watch(ind, BREAKOUT, watch_atr=50.0)
    assert w is not None and w["level"] >= float(ind["close"].iloc[-1]) and w["distance_atr"] >= 0
    assert signals.breakout_watch(ind, BREAKOUT, watch_atr=0.0) is None or w["distance_atr"] == 0
    wide = {**BREAKOUT, "max_base_width_pct": 0.01}
    assert signals.breakout_watch(ind, wide, watch_atr=50.0) is None


def test_price_triggers_are_facts_against_prior_sessions():
    prior = {"prev_close": 100.0, "high52": 110.0, "low20": 95.0, "avg_vol20": 1000.0}
    cfg = {"gap_pct": 3.0, "volume_multiple": 1.5}
    t = {x["signal"]: x for x in signals.price_triggers({"ltp": 112.0, "open": 104.0, "volume": 2000}, prior, cfg)}
    assert set(t) == {"new_52w_high", "gap_up", "volume_surge"} and t["gap_up"]["value"] == pytest.approx(4.0)
    down = {x["signal"] for x in signals.price_triggers({"ltp": 90.0, "open": 96.0, "volume": 100}, prior, cfg)}
    assert down == {"gap_down", "breakdown_20d"}
    assert signals.price_triggers({"ltp": 101.0, "open": 100.5, "volume": 10}, prior, cfg) == []
    assert signals.price_triggers({"ltp": None}, prior, cfg) == []


def test_quote_date_and_session_liveness():
    assert signals.quote_date({"as_of": "2026-11-02T09:54:00+05:30"}) == date(2026, 11, 2)
    assert signals.quote_date({"as_of": "2026-11-01T20:00:00+00:00"}) == date(2026, 11, 2)  # IST next day
    assert signals.is_session_live("2026-11-02T09:54:00+05:30", date(2026, 10, 30))
    assert not signals.is_session_live("2026-10-30T15:30:00+05:30", date(2026, 10, 30))


def test_ideas_labels_and_roundup_filter():
    from mint.pipeline.ideas import ROUNDUP_SYMBOLS, filter_label
    assert filter_label(["net reward/risk 1.40 < minimum 2.00"]) == "R:R below minimum"
    assert filter_label(["net reward/risk 1.4 < minimum 2.0", "20-day avg traded value ₹1.0 cr < ₹5.0 cr"]) == "R:R below minimum · Low liquidity"
    assert filter_label([]) is None and ROUNDUP_SYMBOLS == 3
