"""Hypothesis panel engine: causality, return mechanics, sign correctness on planted effects, event timing,
pre-registered selection and verdict rules."""

import numpy as np
import pandas as pd
import pytest

import synth
from mint.analytics.risk import CostModel
from mint.backtest import factors

NO_COST = CostModel(stt_pct=0, exchange_txn_pct=0, sebi_pct=0, stamp_duty_buy_pct=0, gst_pct_on_fees=0,
                    dp_charge_per_sell_inr=0, slippage_bps=0)
BOUNDS = {"train_end": "2025-06-30", "validation_end": "2025-12-31"}


def universe(n_inst=40, n_days=700, persistent=True, seed=5):
    """Each stock has its own drift. If persistent, past winners keep winning (a planted momentum effect)."""
    rng = np.random.default_rng(seed)
    out = {}
    for i in range(n_inst):
        mu = rng.normal(0, 0.0015) if persistent else 0.0
        steps = mu + rng.normal(0, 0.01, n_days)
        closes = 100 * np.exp(np.cumsum(steps))
        out[f"NSE:S{i:02d}"] = synth.bars_from_closes(closes, volume=2e6, spread=0.01, start="2023-01-02")
    return out


def test_horizon_return_uses_next_open_and_hth_close():
    bars = {"NSE:A": synth.bars_from_closes(np.linspace(100, 130, 260), start="2023-01-02")}
    panel = factors.build_panel(bars, min_adv_inr=0)
    r = factors.horizon_returns(panel, 250, 5, NO_COST)
    o, c = panel["open"]["NSE:A"], panel["close"]["NSE:A"]
    assert r["NSE:A"] == pytest.approx(c.iloc[254] / o.iloc[250] - 1)
    assert factors.horizon_returns(panel, 250, 5, CostModel())["NSE:A"] < r["NSE:A"]
    assert factors.horizon_returns(panel, 258, 5, NO_COST).empty  # exit beyond data


def test_features_are_causal():
    bars = universe(n_inst=3)
    p1 = factors.build_panel(bars, 0)
    shocked = {k: v.copy() for k, v in bars.items()}
    for v in shocked.values():
        v.loc[500:, ["open", "high", "low", "close"]] *= 2.0
    p2 = factors.build_panel(shocked, 0)
    for feat in ("mom_126_0", "mom_252_21", "near_high", "uptrend", "sma200"):
        pd.testing.assert_frame_equal(p1[feat].iloc[:500], p2[feat].iloc[:500])


def test_planted_momentum_is_detected_with_monotone_quintiles():
    panel = factors.build_panel(universe(persistent=True), 0)
    res = factors.run_ranking(panel, factors.RankingConfig("m", "mom_126_0", 0.2), NO_COST, BOUNDS, min_universe=30)
    st = res["splits"]["all"]
    assert st["mean_excess_pct"] > 0 and st["t_stat"] > 2
    q = st["quintile_excess_pct"]
    assert q["Q5"] > q["Q1"]


def test_no_effect_universe_gives_no_significant_excess():
    panel = factors.build_panel(universe(persistent=False, seed=9), 0)
    res = factors.run_ranking(panel, factors.RankingConfig("m", "mom_126_0", 0.2), NO_COST, BOUNDS, min_universe=30)
    assert abs(res["splits"]["all"]["t_stat"]) < 2.5


def test_boolean_filter_and_periods_do_not_overlap():
    panel = factors.build_panel(universe(), 0)
    cfg = factors.RankingConfig("u", None, None, boolean_feature="uptrend")
    res = factors.run_ranking(panel, cfg, NO_COST, BOUNDS, min_universe=30)
    dates = pd.to_datetime([p["date"] for p in res["periods"]])
    gaps = np.diff(panel.dates.get_indexer(dates))
    assert (gaps >= cfg.hold).all()


def test_earnings_entry_is_second_session_after_event_ist_date():
    bars = {"NSE:A": synth.bars_from_closes(np.linspace(100, 120, 300), start="2023-01-02")}
    panel = factors.build_panel(bars, 0)
    event_day = panel.dates[260]  # a session date
    # 06:00 US/Eastern on that date = 15:30 IST, same IST date
    t = pd.Timestamp(event_day.date()).tz_localize("America/New_York") + pd.Timedelta(hours=6)
    earnings = {"NSE:A": pd.DataFrame({"event_time": [t, t + pd.Timedelta(hours=2)], "eps_estimate": [10.0, 10.0],
                                       "eps_reported": [12.0, 12.0], "surprise_pct": [20.0, 20.0]})}
    ev = factors.earnings_entries(panel, earnings)
    assert len(ev) == 1  # near-duplicate timestamps collapse
    assert ev.iloc[0]["entry_i"] == 262  # first session after = 261, entry on the second = 262


def test_event_selection_threshold_and_control():
    panel = factors.build_panel(universe(n_inst=35), 0)
    rows = [{"instrument_id": "NSE:S00", "event_date": panel.dates[400], "entry_i": 402, "surprise_pct": 15.0},
            {"instrument_id": "NSE:S01", "event_date": panel.dates[400], "entry_i": 402, "surprise_pct": 2.0}]
    events = pd.DataFrame(rows)
    res = factors.run_event(panel, events, factors.EventConfig("k5", 5, 21), NO_COST, BOUNDS)
    assert res["events"] == 1
    rets = factors.horizon_returns(panel, 402, 21, NO_COST)
    elig = panel.eligible.iloc[401]
    control = rets[[i for i in rets.index if elig[i]]].mean()
    assert res["periods"][0]["excess"] == pytest.approx(rets["NSE:S00"] - control, abs=1e-6)


def test_block_bootstrap_is_deterministic_and_brackets_mean():
    x = np.random.default_rng(1).normal(0.01, 0.02, 60)
    a, b = factors.block_bootstrap_mean(x), factors.block_bootstrap_mean(x)
    assert a == b and a[0] < x.mean() < a[1]


def _chosen(train_t, train_mean, val, test):
    return {"splits": {"train": {"n": 50, "t_stat": train_t, "mean_excess_pct": train_mean},
                       "validation": {"n": 20, "mean_excess_pct": val}, "test": {"n": 20, "mean_excess_pct": test}}}


@pytest.mark.parametrize("t,val,test,expected", [
    (2.5, 0.3, 0.2, "supported"), (2.5, -0.1, 0.2, "inconclusive"), (2.5, 0.3, -0.2, "inconclusive"),
    (1.5, 0.3, 0.2, "not supported"),
])
def test_preregistered_verdict_rule(t, val, test, expected):
    assert factors.verdict(_chosen(t, 0.5, val, test)) == expected


def test_registry_matches_preregistration():
    reg = factors.registry()
    assert {k: len(v) for k, v in reg.items()} == {"H1_momentum": 8, "H2_near_52w_high": 2,
                                                   "H3_post_earnings_drift": 4, "H4_trend_filter": 1}


def test_hypotheses_page_renders(db):
    from fastapi.testclient import TestClient
    from mint.backtest.hypothesis_runner import run_hypotheses
    from mint.core.models import Instrument, Provenance
    from mint.storage import repo
    from mint.storage.db import connect
    from mint.web.app import app
    from datetime import datetime, timezone
    c = TestClient(app)
    assert c.get("/hypotheses").status_code == 200  # empty state
    prov = Provenance(source="yahoo", retrieved_at=datetime.now(timezone.utc))
    bars = universe(n_inst=35, n_days=600)
    insts = [Instrument(instrument_id=k, exchange="NSE", symbol=k[4:], name=k) for k in bars]
    from mint.config import load_config
    with connect() as con:
        repo.upsert_instruments(con, insts, prov, index_name=load_config()["universe"]["index"])
        for k, b in bars.items():
            repo.upsert_bars(con, k, b, "split_adjusted", prov)
    run = run_hypotheses(echo=None)
    assert set(run["results"]) == set(factors.registry())
    page = c.get("/hypotheses")
    assert page.status_code == 200 and "Pre-registered protocol" in page.text and run["run_id"] in page.text
