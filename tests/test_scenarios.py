"""End-to-end reasoning scenarios on synthetic data (analysis pipeline + discovery with a fake AI).

The golden file pins the outputs of every scenario; a code or config change that alters them fails here and
must be reviewed, then re-baselined deliberately with:  UPDATE_GOLDEN=1 pytest tests/test_scenarios.py
"""

import json
import os
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

import synth
from conftest import FIXTURES
from mint.ai.provider import FakeProvider
from mint.core.models import Instrument
from mint.pipeline.analyze import analyze_instrument, finalize
from mint.storage import repo
from mint.storage.db import connect

NOW = datetime(2026, 10, 29, 12, tzinfo=timezone.utc)
GOLDEN = FIXTURES / "golden_scenarios.json"


def inst(sym, industry="Capital Goods"):
    return Instrument(instrument_id=f"NSE:{sym}", exchange="NSE", symbol=sym, name=sym.title(), industry=industry)


def earnings(surprise=None, days_ago=20, next_in_days=None):
    rows = []
    if surprise is not None:
        rows.append({"event_time": NOW - timedelta(days=days_ago), "eps_estimate": 10.0,
                     "eps_reported": 10 * (1 + surprise / 100), "surprise_pct": surprise})
    if next_in_days is not None:
        rows.append({"event_time": NOW + timedelta(days=next_in_days), "eps_estimate": 11.0, "eps_reported": None,
                     "surprise_pct": None})
    return pd.DataFrame(rows, columns=["event_time", "eps_estimate", "eps_reported", "surprise_pct"])


def run(cases, cfg):
    """cases: list of (instrument, bars, financials, earnings, market_cap)"""
    results = []
    for i, bars, fin, ern, mcap in cases:
        bench = synth.benchmark(len(bars))
        results.append(analyze_instrument(i, bars, bench, fin, ern, {"market_cap": mcap}, cfg, NOW))
    return {r["symbol"]: r for r in finalize(results, cfg)}


def comp(r, name):
    return next(c for c in r["score"]["components"] if c["name"] == name)["score"]


@pytest.fixture(scope="module")
def scenarios():
    from mint.config import load_config
    cfg = load_config()
    healthy = synth.healthy_company(rev_growth_q=0.08)
    cases = [
        (inst("EARNSTAR"), synth.uptrend_breakout(), synth.healthy_company(rev_growth_q=0.10), earnings(25, 20, 30), 20000.0),
        (inst("CASHBURN"), synth.uptrend_breakout(), synth.healthy_company(rev_growth_q=0.10, ocf_ratio=0.2), earnings(), 20000.0),
        (inst("GOODCO"), synth.downtrend(), healthy, earnings(5, 30), 20000.0),
        (inst("CHARTONLY"), synth.uptrend_breakout(), synth.healthy_company(net_income_sign=-1.0), earnings(), 20000.0),
        (inst("PRICEY"), synth.uptrend_pullback(), healthy, earnings(), 200000.0),
        (inst("FAIR"), synth.uptrend_pullback(), healthy, earnings(), 15000.0),
        (inst("NODATA"), synth.short_history(), pd.DataFrame(columns=healthy.columns), earnings(), None),
    ]
    return run(cases, cfg)


def test_exceptional_earnings_with_breakout(scenarios):
    r = scenarios["EARNSTAR"]
    assert r["status"] == "qualifying"
    assert comp(r, "earnings_surprise") == 100.0 and comp(r, "fundamental_momentum") > 60
    assert any("earnings expected" in f for f in r["plan"]["failure_modes"])  # upcoming results inside the window


def test_strong_revenue_but_weak_cash_conversion_scores_lower(scenarios):
    good, burn = scenarios["EARNSTAR"], scenarios["CASHBURN"]
    assert burn["fundamentals"]["ratios"]["cash_conversion"]["value"] == pytest.approx(0.2)
    assert comp(burn, "fundamental_quality") < comp(good, "fundamental_quality")


def test_good_fundamentals_weak_chart_is_not_a_trade(scenarios):
    r = scenarios["GOODCO"]
    assert r["status"] == "no_setup" and r["plan"]["entry"] is None
    assert comp(r, "trend") < 25 and comp(r, "fundamental_quality") > 50


def test_strong_chart_weak_fundamentals_is_flagged(scenarios):
    r = scenarios["CHARTONLY"]
    assert r["status"] == "qualifying"  # the chart rule alone qualifies...
    pe = r["fundamentals"]["ratios"]["pe"]
    assert pe["value"] is None and pe["status"] == "undefined"  # ...but no P/E on losses
    assert comp(r, "valuation") is None and comp(r, "fundamental_quality") < comp(scenarios["EARNSTAR"], "fundamental_quality")
    assert r["score"]["total"] < scenarios["EARNSTAR"]["score"]["total"]


def test_stretched_valuation_scores_low_against_peers(scenarios):
    assert comp(scenarios["PRICEY"], "valuation") < comp(scenarios["FAIR"], "valuation")
    assert "Capital Goods peers" in next(c for c in scenarios["PRICEY"]["score"]["components"]
                                         if c["name"] == "valuation")["explanation"]


def test_missing_data_is_incomplete_and_low_coverage(scenarios):
    r = scenarios["NODATA"]
    assert r["status"] == "incomplete" and "no fundamentals" in r["data_flags"]
    assert r["score"]["coverage"] < 0.5


def test_golden_regression(scenarios):
    snap = {s: {"status": r["status"], "setup": r["plan"]["setup"], "rr_net": r["plan"]["reward_risk_net"],
                "score": r["score"]["total"], "coverage": r["score"]["coverage"]} for s, r in sorted(scenarios.items())}
    if os.environ.get("UPDATE_GOLDEN") or not GOLDEN.exists():
        GOLDEN.write_text(json.dumps(snap, indent=2) + "\n")
    assert snap == json.loads(GOLDEN.read_text())


# ---------------------------------------------------------------- event discovery (fake AI)
def _seed_universe(cfg):
    from mint.graph import store as graph
    from mint.core.models import Provenance
    prov = Provenance(source="test", retrieved_at=NOW)
    insts = [inst("RAILCO", "Capital Goods"), inst("STEELCO", "Metals & Mining"), inst("AUTOCO", "Automobile and Auto Components")]
    with connect() as con:
        repo.upsert_instruments(con, insts, prov, index_name="TEST")
        graph.seed_from_instruments(con, insts, prov)
        for i, bars in zip(insts, (synth.uptrend_breakout(), synth.downtrend(), synth.uptrend_pullback())):
            a = analyze_instrument(i, bars, None, pd.DataFrame(), earnings(), {}, cfg, NOW)
            a = finalize([a], cfg)[0]
            repo.save_analysis(con, i.instrument_id, a["as_of"], a["status"], a["score"]["total"], a)


def _impact(industries, value_chain=()):
    return {"summary": "test event", "event_type": "commodity", "novelty_assessment": "new",
            "industries": [{"industry": n, "in_provided_list": True, "direction": d, "mechanism": "m", "exposure": "direct",
                            "horizon": "quarters", "confidence": c} for n, d, c in industries],
            "value_chain": list(value_chain), "key_uncertainties": ["u"], "evidence_needed": ["e"]}


def test_commodity_move_affects_industries_in_opposite_directions(db, cfg):
    from mint.pipeline.discover import discover
    _seed_universe(cfg)
    fake = FakeProvider(default=_impact([("Metals & Mining", "positive", 0.8),
                                         ("Automobile and Auto Components", "negative", 0.6)]))
    res = discover("Steel prices rise 15% on supply curbs", provider=fake)
    dirs = {c["instrument_id"]: c["direction"] for c in res["candidates"]}
    assert dirs == {"NSE:STEELCO": "positive", "NSE:AUTOCO": "negative"}
    assert all(c["weakest_status"] == "hypothesis" for c in res["candidates"])  # never upgraded to fact
    steel = next(c for c in res["candidates"] if c["instrument_id"] == "NSE:STEELCO")
    assert steel["setup_status"] == "no_setup"  # positive exposure, but the chart is in a downtrend
    assert "<untrusted" in fake.calls[0] and "Steel prices rise" in fake.calls[0]


def test_event_without_listed_exposure_reports_gap(db, cfg):
    from mint.pipeline.discover import discover
    _seed_universe(cfg)
    fake = FakeProvider(default=_impact([("Quantum sensors", "positive", 0.3)]))
    res = discover("New quantum mission grant announced", provider=fake)
    assert res["candidates"] == [] and res["gaps"] and "Quantum sensors" in res["gaps"][0]


def test_value_chain_links_are_stored_as_speculative(db, cfg):
    from mint.graph import store as graph
    from mint.pipeline.discover import discover
    _seed_universe(cfg)
    vc = [{"upstream": "Rolling stock", "downstream": "Capital Goods", "relation": "part_of", "rationale": "r", "confidence": 0.5}]
    discover("Railway capex up", provider=FakeProvider(default=_impact([("Rolling stock", "positive", 0.7)], vc)))
    with connect() as con:
        e = graph.edges(con)
    assert set(e[e["created_by"].str.startswith("ai:")]["status"]) == {"hypothesis", "speculative"}


def test_score_withheld_when_coverage_too_low(scenarios):
    r = scenarios["NODATA"]
    assert r["score"]["total"] is None  # a liquidity-only number would look more informed than it is


def test_screen_membership_follows_preregistered_rules(cfg):
    from mint.pipeline.analyze import _screen
    rows = []
    for i in range(20):
        rows.append({"instrument_id": f"NSE:S{i:02d}", "status": "no_setup",
                     "technicals": {"adv20_value": 1e9 if i != 0 else 1.0, "mom_126_21": i / 100},
                     "fundamentals": {"momentum": {"revenue_yoy": {"value": float(20 - i)}}}})
    _screen(rows, cfg, {}, {})
    by = {r["instrument_id"]: r["screen"] for r in rows}
    assert not by["NSE:S00"]["eligible"] and not by["NSE:S00"]["P2_GROW20"]       # illiquid: never selected
    assert [k for k, v in by.items() if v["P1_MOM10"]] == ["NSE:S18", "NSE:S19"]   # top 10% of 19 eligible -> 2
    assert sorted(k for k, v in by.items() if v["P2_GROW20"]) == ["NSE:S01", "NSE:S02", "NSE:S03", "NSE:S04"]
    assert sum(v["P3_COMBO10"] for v in by.values()) == 2
