import pandas as pd
import pytest

import synth
from mint.analytics import setups
from mint.analytics.risk import CostModel, position_size, reward_risk
from mint.analytics.technicals import compute_indicators
from mint.core.models import SetupStatus


def test_reward_risk_spec_example():
    rr = reward_risk(entry=100, stop=95, target=110)  # no costs
    assert rr.reward_gross == 10 and rr.risk_gross == 5 and rr.rr_gross == 2.0 and rr.rr_net == 2.0


def test_costs_reduce_net_reward_risk():
    costs = CostModel()  # Indian delivery defaults
    rr = reward_risk(100, 95, 110, costs)
    assert rr.rr_net < rr.rr_gross
    # STT 0.1% each side + 10 bps slippage each side dominates: >= 0.4 INR round trip on 100
    assert rr.cost_to_target > 0.4
    assert costs.side_cost(100, "buy") > costs.side_cost(100, "sell") - 0.05  # stamp duty only on buy


@pytest.mark.parametrize("entry,stop,target", [(100, 100, 110), (100, 105, 110), (100, 95, 100), (100, 95, 90)])
def test_invalid_levels_rejected(entry, stop, target):
    with pytest.raises(ValueError):
        reward_risk(entry, stop, target)


def test_position_size():
    assert position_size(1000, 100, 95) == 200
    with pytest.raises(ValueError):
        position_size(1000, 100, 101)


def _evaluate(bars, cfg, **risk_overrides):
    df = bars.set_index(pd.to_datetime(bars["date"]))[["open", "high", "low", "close", "volume"]]
    risk = {**cfg["risk"], **risk_overrides}
    return setups.evaluate(compute_indicators(df), cfg["setups"], risk), compute_indicators(df)


def test_breakout_levels_follow_documented_rules(cfg):
    plan, ind = _evaluate(synth.uptrend_breakout(), cfg)
    assert plan.setup == "breakout" and plan.status == SetupStatus.QUALIFYING
    level, atr = plan.inputs["breakout_level"], plan.inputs["atr14"]
    assert plan.stop == pytest.approx(level - cfg["setups"]["breakout"]["stop_atr"] * atr, abs=0.01)
    t = plan.targets[0]
    assert t.method == "measured_move" and t.price == pytest.approx(2 * level - plan.inputs["base_low"], abs=0.01)
    assert plan.reward_risk_net >= cfg["risk"]["min_reward_risk"]
    assert plan.reward_risk_net < plan.reward_risk_gross


def test_choppy_breakout_fails_rr_filter_with_reason(cfg):
    plan, _ = _evaluate(synth.choppy_breakout(), cfg)
    assert plan.setup == "breakout" and plan.status == SetupStatus.BELOW_THRESHOLD
    assert any("reward/risk" in f for f in plan.filter_failures)
    assert plan.entry is not None and plan.stop is not None  # levels still shown, just not qualifying


def test_pullback_targets_prior_swing_high(cfg):
    plan, _ = _evaluate(synth.uptrend_pullback(), cfg)
    assert plan.setup == "pullback" and plan.status == SetupStatus.QUALIFYING
    assert plan.targets[0].method == "prior_swing_high" and plan.targets[0].structural
    assert plan.stop < plan.inputs["swing_low"]


def test_smaller_prior_high_reduces_rr_below_threshold(cfg):
    plan, _ = _evaluate(synth.uptrend_pullback(top=175.0), cfg)
    assert plan.setup == "pullback" and plan.status == SetupStatus.BELOW_THRESHOLD


def test_downtrend_has_no_setup(cfg):
    plan, _ = _evaluate(synth.downtrend(), cfg)
    assert plan.status == SetupStatus.NO_SETUP and plan.entry is None and "downtrend" in plan.rationale[0]


def test_short_history_is_incomplete_not_invented(cfg):
    plan, _ = _evaluate(synth.short_history(), cfg)
    assert plan.status == SetupStatus.INCOMPLETE and plan.entry is None and plan.targets == []


def test_illiquid_stock_fails_liquidity_filter(cfg):
    plan, _ = _evaluate(synth.uptrend_pullback(), cfg, min_adv_inr=1e12)
    assert plan.status == SetupStatus.BELOW_THRESHOLD and any("traded value" in f for f in plan.filter_failures)


def test_scheduled_event_listed_as_failure_mode(cfg):
    b = synth.uptrend_pullback()
    df = b.set_index(pd.to_datetime(b["date"]))[["open", "high", "low", "close", "volume"]]
    plan = setups.evaluate(compute_indicators(df), cfg["setups"], cfg["risk"], next_event="earnings expected 2026-11-05")
    assert "earnings expected" in plan.failure_modes[0]
