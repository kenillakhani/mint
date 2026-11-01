"""Transparent composite scoring.

Each component maps documented inputs to 0-100 with piecewise-linear scales, and explains itself.
Components without data return score=None; the composite re-normalises over available weight and
reports `coverage` so a high score on thin data is visible as such. Weights live in config/default.yaml.
The score ranks research candidates; it is not a probability of profit.
"""

from __future__ import annotations

import math

from mint.core.models import CompositeScore, Metric, ScoreComponent, SetupStatus, TradePlan


def scale(x: float | None, lo: float, hi: float) -> float | None:
    """Linear map lo->0, hi->100, clamped. Works for inverted scales (lo > hi)."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    t = (x - lo) / (hi - lo)
    return max(0.0, min(100.0, t * 100.0))


def _mean(xs: list[float | None]) -> float | None:
    vals = [x for x in xs if x is not None]
    return sum(vals) / len(vals) if vals else None


def _v(m: Metric | None) -> float | None:
    return m.value if m is not None and m.ok else None


def fundamental_quality(r: dict[str, Metric]) -> tuple[float | None, str, dict]:
    parts = {
        "roe": scale(_v(r.get("roe")), 0, 25),
        "op_margin": scale(_v(r.get("op_margin")), 0, 30),
        "debt_equity": scale(_v(r.get("debt_equity")), 2.0, 0.0),
        "interest_coverage": scale(_v(r.get("interest_coverage")), 1.5, 10),
        "cash_conversion": scale(_v(r.get("cash_conversion")), 0.3, 1.2),
    }
    s = _mean(list(parts.values()))
    used = [k for k, v in parts.items() if v is not None]
    expl = (f"Mean of {', '.join(used)} sub-scores (ROE 0-25%, op margin 0-30%, D/E 2-0x, cover 1.5-10x, OCF/NI 0.3-1.2x)"
            if used else "No profitability/balance-sheet ratios available")
    return s, expl, {k: _v(r.get(k)) for k in parts}


def fundamental_momentum(rev_yoy_percentile: float | None, rev_yoy: Metric | None) -> tuple[float | None, str, dict]:
    """Revenue growth: percentile of year-on-year revenue growth (latest quarter vs the same quarter a year earlier,
    within one reporting basis) among the universe. This is the tested form: H5r supported on the independent
    ex-100 universe (+0.65%/month, t 2.9). Redefined from a 3-part blend by user decision on 2026-11-01."""
    v = _v(rev_yoy)
    if rev_yoy_percentile is None or v is None:
        why = rev_yoy.reason if rev_yoy is not None and rev_yoy.reason else "no comparable quarter"
        return None, f"Revenue growth unavailable ({why})", {}
    period = rev_yoy.period or "latest quarter"
    return (rev_yoy_percentile, f"{period}: revenue YoY {v:+.1f}%, percentile {rev_yoy_percentile:.0f} in universe "
                                f"(tested form, H5r supported)", {"revenue_yoy_pct": v})


def earnings_surprise(surprise_pct: float | None, days_since: int | None) -> tuple[float | None, str, dict]:
    if surprise_pct is None or days_since is None or days_since > 100:
        return None, "No reported EPS vs estimate within the last 100 days", {}
    return (scale(surprise_pct, -20, 20),
            f"Last reported EPS surprise {surprise_pct:+.1f}% vs consensus ({days_since}d ago; source consensus may be thin)",
            {"surprise_pct": surprise_pct, "days_since": days_since})


def relative_strength(rs_percentile: float | None, mom_126_21: float | None) -> tuple[float | None, str, dict]:
    """Cross-sectional momentum: percentile of the 126-session return ending 21 sessions ago. Supported out of
    sample (H1r: ex-NIFTY-100 universe, liquidity-matched, +1.54%/month, t 4.3); ranks equal relative-strength ranks."""
    if rs_percentile is None or mom_126_21 is None:
        return None, "Momentum unavailable (needs 147 bars)", {}
    return (rs_percentile, f"6-month return ending 1 month ago {mom_126_21 * 100:+.1f}%, percentile {rs_percentile:.0f} "
                           f"in universe (tested form, H1r supported)", {"mom_126_21": mom_126_21})


def trend(state: str, pct_from_high: float | None) -> tuple[float | None, str, dict]:
    base = {"uptrend": 80.0, "sideways": 45.0, "downtrend": 10.0}.get(state)
    if base is None:
        return None, "Trend unknown (insufficient history)", {}
    adj = scale(pct_from_high, -30, 0)
    s = base * 0.75 + (adj or 0) * 0.25
    return s, f"Trend {state}; {pct_from_high:.1f}% from 52-week high" if pct_from_high is not None else f"Trend {state}", \
        {"state": state, "pct_from_52w_high": pct_from_high}


def setup(plan: TradePlan, min_rr: float) -> tuple[float | None, str, dict]:
    if plan.status == SetupStatus.INCOMPLETE:
        return None, "Setup could not be evaluated: " + "; ".join(plan.filter_failures), {}
    if plan.status == SetupStatus.NO_SETUP:
        return 0.0, "No rule-defined setup on the latest bar", {}
    rr = plan.reward_risk_net or 0
    if plan.status == SetupStatus.BELOW_THRESHOLD:
        return 25.0, f"{plan.setup} setup fails filters: " + "; ".join(plan.filter_failures), {"rr_net": rr}
    s = 60 + min(40.0, (rr - min_rr) * 20)
    return s, f"Qualifying {plan.setup}: net R:R {rr:.2f}", {"rr_net": rr}


def liquidity(adv_inr: float | None) -> tuple[float | None, str, dict]:
    if adv_inr is None or adv_inr <= 0 or math.isnan(adv_inr):
        return None, "Traded value unavailable", {}
    s = scale(math.log10(adv_inr), 7.0, 9.0)  # ₹1 cr -> 0, ₹100 cr -> 100
    return s, f"20-day avg traded value ₹{adv_inr / 1e7:,.1f} cr", {"adv20_inr": adv_inr}


def valuation(pe_percentile_in_peers: float | None, pe: float | None, peer_label: str) -> tuple[float | None, str, dict]:
    if pe_percentile_in_peers is None:
        return None, "P/E unavailable or undefined (e.g. losses) or too few peers", {}
    return (100 - pe_percentile_in_peers,
            f"P/E {pe:.1f}x, cheaper than {100 - pe_percentile_in_peers:.0f}% of {peer_label} (crude: ignores growth)",
            {"pe": pe})


def composite(components: dict[str, tuple[float | None, str, dict]], weights: dict[str, float],
              min_coverage: float = 0.5) -> CompositeScore:
    """Weighted mean over available components. Below `min_coverage` of the configured weight the total is
    withheld (None): a number built from one or two inputs would look more informed than it is."""
    comps, num, den, total_w = [], 0.0, 0.0, 0.0
    for name, w in weights.items():
        score, expl, ev = components.get(name, (None, "not computed", {}))
        comps.append(ScoreComponent(name=name, score=None if score is None else round(score, 1), weight=w,
                                    explanation=expl, evidence=ev))
        total_w += w
        if score is not None:
            num += score * w
            den += w
    coverage = den / total_w if total_w else 0.0
    total = round(num / den, 1) if den and coverage >= min_coverage else None
    return CompositeScore(total=total, coverage=round(coverage, 2), components=comps)


def percentile_ranks(values: dict[str, float | None]) -> dict[str, float | None]:
    """Percentile (0-100) of each value among the non-null values; ties share the average rank."""
    clean = {k: v for k, v in values.items() if v is not None and not math.isnan(v)}
    if len(clean) < 2:
        return {k: None for k in values}
    ordered = sorted(clean.values())
    out: dict[str, float | None] = {}
    for k, v in values.items():
        if k not in clean:
            out[k] = None
            continue
        below = sum(1 for x in ordered if x < v)
        equal = sum(1 for x in ordered if x == v)
        out[k] = (below + (equal - 1) / 2) / (len(ordered) - 1) * 100
    return out
