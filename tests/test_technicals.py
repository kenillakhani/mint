import numpy as np
import pandas as pd
import pytest

from mint.analytics import technicals as ta
from synth import bars_from_closes


def frame(closes, **kw):
    b = bars_from_closes(closes, **kw)
    return b.set_index(pd.to_datetime(b["date"]))[["open", "high", "low", "close", "volume"]]


def test_sma_and_ema_hand_values():
    s = pd.Series([1.0, 2, 3, 4, 5])
    assert ta.sma(s, 3).tolist()[2:] == [2.0, 3.0, 4.0]
    assert np.isnan(ta.sma(s, 3).iloc[1])
    e = ta.ema(s, 3)  # alpha = 0.5, seeded at first value
    assert e.iloc[2] == pytest.approx(2.25)
    assert e.iloc[4] == pytest.approx(4.0625)


def test_wilder_smoothing_seed_and_recursion():
    s = pd.Series([1.0, 2, 3, 4, 5, 6])
    w = ta.wilder_smooth(s, 3)
    assert np.isnan(w.iloc[1])
    assert w.iloc[2] == pytest.approx(2.0)                # seed = mean(1,2,3)
    assert w.iloc[3] == pytest.approx(2.0 + (4 - 2) / 3)  # recursion


def test_rsi_extremes_and_neutral():
    assert ta.rsi(pd.Series(np.arange(1.0, 40.0)), 14).iloc[-1] == 100.0
    assert ta.rsi(pd.Series(np.arange(40.0, 1.0, -1)), 14).iloc[-1] == pytest.approx(0.0)
    assert ta.rsi(pd.Series([10.0] * 30), 14).iloc[-1] == 50.0
    alt = pd.Series([10.0, 11.0] * 20)  # equal average gains and losses -> ~50
    assert ta.rsi(alt, 14).iloc[-1] == pytest.approx(50, abs=4)


def test_rsi_hand_computed():
    closes = pd.Series([10, 11, 10.5, 11.5, 12, 11, 11.5])
    r = ta.rsi(closes, 3)
    # deltas: +1, -0.5, +1, +.5, -1, +.5 ; seed over first 3 deltas: gain 2/3, loss 0.5/3
    g, l = 2 / 3, 0.5 / 3
    assert r.iloc[3] == pytest.approx(100 - 100 / (1 + g / l))
    g, l = g + (0.5 - g) / 3, l + (0 - l) / 3
    assert r.iloc[4] == pytest.approx(100 - 100 / (1 + g / l))


def test_true_range_uses_previous_close_gaps():
    df = pd.DataFrame({"open": [10, 15], "high": [11, 16], "low": [9, 14], "close": [10, 15]})
    tr = ta.true_range(df)
    assert tr.tolist() == [2, 6]  # gap up: high - prev close = 16 - 10


def test_atr_constant_range():
    df = frame(np.full(40, 100.0), spread=0.02)  # flat price, range 2
    assert ta.atr(df, 14).iloc[-1] == pytest.approx(2.0)


def test_swing_points_never_confirm_last_k_bars_and_handle_ties():
    closes = [1, 2, 3, 5, 3, 2, 1, 2, 3, 4]
    df = frame(closes, spread=0.0)
    piv = ta.swing_points(df, k=2)
    assert piv["swing_high"].iloc[3]
    assert not piv["swing_high"].iloc[-2:].any() and not piv["swing_low"].iloc[-2:].any()
    tie = frame([1, 2, 5, 5, 2, 1, 1], spread=0.0)
    p2 = ta.swing_points(tie, k=2)
    assert p2["swing_high"].sum() <= 1  # a double top counts once


def test_relative_strength_and_indicator_frame():
    df = frame(np.linspace(100, 150, 260))
    bench = pd.Series(np.linspace(100, 110, 260), index=df.index)
    ind = ta.compute_indicators(df, bench)
    last = ind.iloc[-1]
    assert last["rs_126"] > 0
    assert last["sma50"] > last["sma200"]
    assert ta.trend_state(last, sma200_slope=1.0) == "uptrend"
    assert ta.trend_state(pd.Series({"close": 1.0, "sma50": np.nan, "sma200": 1.0}), 1.0) == "unknown"


def test_momentum_126_skip_21_definition():
    closes = np.arange(1.0, 201.0)
    ind = ta.compute_indicators(frame(closes))
    # value at the last bar: close 21 bars ago / close 147 bars ago - 1
    assert ind["mom_126_21"].iloc[-1] == pytest.approx(closes[-22] / closes[-148] - 1)
    assert np.isnan(ind["mom_126_21"].iloc[146])   # needs 147 prior bars
