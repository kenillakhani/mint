"""Rule-defined swing setups on the latest daily bar, producing a TradePlan with levels.

Every rule is explicit and testable (see docs/strategies.md). A setup is a hypothesis about where a
trade would be invalidated and where structure suggests it could go - not a forecast.

Setups (long only, v1):
  * breakout  - close clears the high of a tight N-bar base on expanded volume, above SMA50.
                stop   = breakout level - k*ATR (failed-breakout invalidation)
                target = nearest overhead swing high if one exists below the measured move, else
                         the measured move (breakout level + base height)
  * pullback  - established uptrend, price pulls back to SMA20/SMA50, RSI neutral, bounce bar.
                stop   = lowest low of the recent swing (lookback) - buffer*ATR
                target = nearest prior swing high above entry; at all-time highs an ATR projection
                         is used and labelled non-structural.
Entry is the latest close (reference). Next-session open may differ; that gap is a stated risk.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from mint.analytics.risk import CostModel, reward_risk
from mint.analytics.technicals import swing_points, trend_state
from mint.core.models import SetupStatus, TargetLevel, TradePlan

MIN_BARS = 210
COMMON_FAILURE_MODES = [
    "Overnight gap through the stop: realised loss can exceed planned risk.",
    "Broad market (NIFTY) reversal drags most stocks regardless of setup.",
    "Rule-defined setups have no demonstrated edge until backtested (not yet done in v1).",
]


def _overhead_swing_highs(df: pd.DataFrame, piv: pd.DataFrame, above: float, lookback: int = 252) -> list[float]:
    window = df.iloc[-lookback:]
    highs = window["high"][piv["swing_high"].iloc[-lookback:]]
    return sorted(h for h in highs if h > above)


def _base_plan(setup: str, as_of: date, ref: float | None) -> TradePlan:
    return TradePlan(setup=setup, status=SetupStatus.NO_SETUP, as_of=as_of, reference_price=ref,
                     horizon="2-8 weeks (rule of thumb for daily-chart swing setups; not estimated)")


def detect_breakout(df: pd.DataFrame, piv: pd.DataFrame, cfg: dict) -> TradePlan | None:
    c = cfg["breakout"]
    n = c["base_length"]
    last = df.iloc[-1]
    base = df.iloc[-n - 1 : -1]
    level, base_low = float(base["high"].max()), float(base["low"].min())
    width_pct = (level - base_low) / level * 100
    close, a = float(last["close"]), float(last["atr14"])
    checks = {
        "close_above_base_high": close > level,
        "base_tight": width_pct <= c["max_base_width_pct"],
        "volume_expansion": bool(last["vol_ratio"] >= c["min_volume_ratio"]) if pd.notna(last["vol_ratio"]) else False,
        "above_sma50": close > float(last["sma50"]),
        "not_extended": close - level <= c["max_extension_atr"] * a,
    }
    if not all(checks.values()):
        return None
    plan = _base_plan("breakout", df.index[-1].date(), close)
    plan.entry = close
    plan.stop = round(level - c["stop_atr"] * a, 2)
    measured = level + (level - base_low)
    overhead = [h for h in _overhead_swing_highs(df.iloc[:-1], piv.iloc[:-1], close + 0.5 * a) if h < measured]
    if overhead:
        plan.targets = [TargetLevel(price=round(overhead[0], 2), method="prior_swing_high", structural=True),
                        TargetLevel(price=round(measured, 2), method="measured_move", structural=True)]
    else:
        plan.targets = [TargetLevel(price=round(measured, 2), method="measured_move", structural=True)]
    plan.rationale = [
        f"Close {close:.2f} cleared the {n}-bar base high {level:.2f}.",
        f"Base width {width_pct:.1f}% (limit {c['max_base_width_pct']}%), low {base_low:.2f}.",
        f"Volume {last['vol_ratio']:.1f}x the 20-day average.",
        f"Invalidation: close back below {level:.2f} by more than {c['stop_atr']} ATR ({a:.2f}).",
    ]
    plan.failure_modes = ["Breakouts frequently fail and reverse into the base."] + COMMON_FAILURE_MODES
    plan.inputs = {"breakout_level": level, "base_low": base_low, "base_width_pct": width_pct, "atr14": a,
                   "vol_ratio": float(last["vol_ratio"]), "checks": checks}
    return plan


def detect_pullback(df: pd.DataFrame, piv: pd.DataFrame, cfg: dict) -> TradePlan | None:
    c = cfg["pullback"]
    last, prev = df.iloc[-1], df.iloc[-2]
    close, a = float(last["close"]), float(last["atr14"])
    s20, s50, s200 = float(last["sma20"]), float(last["sma50"]), float(last["sma200"])
    sma200_slope = float(df["sma200"].iloc[-1] - df["sma200"].iloc[-21]) if pd.notna(df["sma200"].iloc[-21]) else None
    dist = min(abs(close - s20), abs(close - s50)) / a
    checks = {
        "uptrend": close > s200 and s50 > s200 and (sma200_slope or 0) > 0,
        "near_support": dist <= c["max_distance_atr"],
        "holding_sma50": close >= s50 - a,
        "rsi_neutral": c["rsi_min"] <= float(last["rsi14"]) <= c["rsi_max"],
        "bounce_bar": close > float(prev["close"]),
    }
    if not all(checks.values()):
        return None
    plan = _base_plan("pullback", df.index[-1].date(), close)
    lookback = df.iloc[-c["swing_lookback"]:]
    swing_low = float(lookback["low"].min())
    plan.entry = close
    plan.stop = round(swing_low - c["stop_buffer_atr"] * a, 2)
    overhead = _overhead_swing_highs(df.iloc[:-1], piv.iloc[:-1], close + 0.5 * a, lookback=126)
    if overhead:
        plan.targets = [TargetLevel(price=round(overhead[0], 2), method="prior_swing_high", structural=True)]
    else:
        proj = close + cfg["target_projection_atr"] * a
        plan.targets = [TargetLevel(price=round(proj, 2), method="atr_projection", structural=False)]
    plan.rationale = [
        f"Uptrend: close {close:.2f} > SMA200 {s200:.2f}, SMA50 {s50:.2f} > SMA200, SMA200 rising.",
        f"Pulled back to within {dist:.2f} ATR of SMA20/SMA50; RSI {last['rsi14']:.0f}.",
        f"Bounce: close above prior close {prev['close']:.2f}.",
        f"Invalidation: below the {c['swing_lookback']}-bar swing low {swing_low:.2f} (minus {c['stop_buffer_atr']} ATR).",
    ]
    plan.failure_modes = ["Pullback may be the start of a trend reversal rather than a pause."] + COMMON_FAILURE_MODES
    if not plan.targets[0].structural:
        plan.failure_modes.insert(0, "No overhead structure (near highs): target is an ATR projection, not a level.")
    plan.inputs = {"swing_low": swing_low, "atr14": a, "rsi14": float(last["rsi14"]), "distance_atr": dist,
                   "sma200_slope_20d": sma200_slope, "checks": checks}
    return plan


def evaluate(ind: pd.DataFrame, setup_cfg: dict, risk_cfg: dict, next_event: str | None = None,
             piv: pd.DataFrame | None = None) -> TradePlan:
    """Run setups on the latest bar of an indicator frame (from technicals.compute_indicators).

    `piv` lets the backtester pass pivots computed once on the full history and masked to what was confirmed by
    the decision bar (see backtest.causal_pivots); it must equal swing_points(ind) for the same rows."""
    as_of = ind.index[-1].date() if len(ind) else date.today()
    ref = float(ind["close"].iloc[-1]) if len(ind) else None
    if len(ind) < MIN_BARS or pd.isna(ind["sma200"].iloc[-1]) or pd.isna(ind["atr14"].iloc[-1]):
        p = _base_plan("none", as_of, ref)
        p.status = SetupStatus.INCOMPLETE
        p.filter_failures = [f"insufficient history: {len(ind)} bars (need {MIN_BARS}) or indicators unavailable"]
        return p
    piv = swing_points(ind) if piv is None else piv
    plan = detect_breakout(ind, piv, setup_cfg) or detect_pullback(ind, piv, setup_cfg)
    if plan is None:
        p = _base_plan("none", as_of, ref)
        sma200_slope = float(ind["sma200"].iloc[-1] - ind["sma200"].iloc[-21])
        p.rationale = [f"No rule-defined setup on {as_of}. Trend: {trend_state(ind.iloc[-1], sma200_slope)}."]
        return p
    return apply_risk(plan, ind.iloc[-1], risk_cfg, next_event)


def apply_risk(plan: TradePlan, last: pd.Series, risk_cfg: dict, next_event: str | None = None) -> TradePlan:
    if plan.entry is None or plan.stop is None or not plan.targets:
        plan.status = SetupStatus.INCOMPLETE
        plan.filter_failures.append("entry, stop or target could not be defined from the data")
        return plan
    t1 = plan.targets[0].price
    if not (plan.stop < plan.entry < t1):
        plan.status = SetupStatus.INCOMPLETE
        plan.filter_failures.append(f"levels inconsistent (stop {plan.stop}, entry {plan.entry}, target {t1})")
        return plan
    rr = reward_risk(plan.entry, plan.stop, t1, CostModel.from_config(risk_cfg))
    plan.reward_per_share, plan.risk_per_share = round(rr.reward_gross, 2), round(rr.risk_gross, 2)
    plan.reward_risk_gross, plan.reward_risk_net = round(rr.rr_gross, 2), round(rr.rr_net, 2)
    plan.upside_pct = round(rr.reward_gross / plan.entry * 100, 2)
    plan.downside_pct = round(rr.risk_gross / plan.entry * 100, 2)
    plan.inputs["costs_per_share"] = {"to_target": round(rr.cost_to_target, 3), "to_stop": round(rr.cost_to_stop, 3)}

    failures = []
    if rr.rr_net < risk_cfg["min_reward_risk"]:
        failures.append(f"net reward/risk {rr.rr_net:.2f} < minimum {risk_cfg['min_reward_risk']:.2f}")
    adv = last.get("adv20_value")
    if pd.isna(adv) or adv < risk_cfg["min_adv_inr"]:
        adv_txt = "unknown" if pd.isna(adv) else f"₹{adv / 1e7:.1f} cr"
        failures.append(f"20-day avg traded value {adv_txt} < ₹{risk_cfg['min_adv_inr'] / 1e7:.1f} cr")
    plan.filter_failures = failures
    plan.status = SetupStatus.BELOW_THRESHOLD if failures else SetupStatus.QUALIFYING
    if next_event:
        plan.failure_modes.insert(0, f"Scheduled event inside the holding window: {next_event}.")
    return plan
