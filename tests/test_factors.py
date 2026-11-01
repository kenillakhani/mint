"""Hypothesis panel engine: causality, return mechanics, sign correctness on planted effects, event timing,
pre-registered selection and verdict rules."""

from datetime import date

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
    assert c.get("/lab/hypotheses").status_code == 200  # empty state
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
    page = c.get("/lab/hypotheses")
    assert page.status_code == 200 and "Pre-registered protocol" in page.text and run["run_id"] in page.text


# ---------------------------------------------------------------- iteration 5 mechanics
def size_universe(n_inst=60, n_days=600, seed=4):
    """Planted SIZE effect only: illiquid (low-volume) stocks drift up faster. No other signal exists."""
    rng = np.random.default_rng(seed)
    out = {}
    for i in range(n_inst):
        vol = 2e6 * (1 + i)                         # liquidity rises with i
        mu = 0.0015 * (1 - i / n_inst)              # less liquid -> higher drift
        closes = 100 * np.exp(np.cumsum(mu + rng.normal(0, 0.01, n_days)))
        out[f"NSE:S{i:02d}"] = synth.bars_from_closes(closes, volume=vol, spread=0.01, start="2023-01-02")
    return out


def test_liquidity_matched_control_removes_a_pure_size_effect():
    panel = factors.build_panel(size_universe(), 0)
    panel.f["small"] = -panel["adv60"]   # a "signal" that is nothing but smallness
    plain = factors.run_ranking(panel, factors.RankingConfig("u", "small", 0.2), NO_COST, BOUNDS, min_universe=30)
    matched = factors.run_ranking(panel, factors.RankingConfig("m", "small", 0.2, control="liquidity"), NO_COST, BOUNDS,
                                  min_universe=30)
    assert plain["splits"]["all"]["t_stat"] > 3          # universe control mistakes size for signal
    assert abs(matched["splits"]["all"]["mean_excess_pct"]) < plain["splits"]["all"]["mean_excess_pct"] / 3


def test_liquidity_controls_are_bucket_means():
    panel = factors.build_panel(size_universe(n_inst=20), 0)
    t = 400
    rets = pd.Series(np.arange(20, dtype=float), index=panel.ids)
    ctrl = factors.liquidity_controls(panel, t, rets)
    liq = panel["adv60"].iloc[t]
    bucket = pd.qcut(liq.rank(method="first"), 5, labels=False)
    for iid in panel.ids:
        assert ctrl[iid] == pytest.approx(rets[bucket[bucket == bucket[iid]].index].mean())


def test_excluded_instruments_are_never_eligible():
    bars = universe(n_inst=35)
    panel = factors.build_panel(bars, 0, exclude_ids={"NSE:S00", "NSE:S01"})
    assert not panel.eligible["NSE:S00"].any() and panel.eligible["NSE:S02"].any()
    res = factors.run_ranking(panel, factors.RankingConfig("m", "mom_126_0", 0.2), NO_COST, BOUNDS, min_universe=30)
    assert res["splits"]["all"]["n"] > 0


def _gap_panel():
    bars = {"NSE:A": synth.bars_from_closes(np.linspace(100, 120, 300), start="2024-01-01")}
    return factors.build_panel(bars, 0)


@pytest.mark.parametrize("hour,minute,offset", [(8, 30, 0), (12, 0, 1), (21, 40, 1)])
def test_gap_reaction_session_depends_on_dissemination_time(hour, minute, offset):
    panel = _gap_panel()
    d = panel.dates[250]
    t = pd.Timestamp(d.date()).tz_localize("Asia/Kolkata") + pd.Timedelta(hours=hour, minutes=minute)
    ev = factors.gap_events(panel, pd.DataFrame({"instrument_id": ["NSE:A"], "period_end": [date(2024, 9, 30)],
                                                 "disseminated_at": [t]}))
    r = ev.iloc[0]
    assert r["reaction_i"] == 250 + offset and r["entry_i"] == r["reaction_i"] + 1
    o, c = panel["open"]["NSE:A"].iloc[r["reaction_i"]], panel["close"]["NSE:A"].iloc[r["reaction_i"] - 1]
    assert r["surprise_pct"] == pytest.approx((o / c - 1) * 100)


def test_gap_events_use_earliest_filing_of_the_quarter():
    panel = _gap_panel()
    t1 = pd.Timestamp(panel.dates[200].date()).tz_localize("Asia/Kolkata") + pd.Timedelta(hours=20)
    t2 = t1 + pd.Timedelta(days=3)
    f = pd.DataFrame({"instrument_id": ["NSE:A", "NSE:A"], "period_end": [date(2024, 6, 30)] * 2,
                      "disseminated_at": [t2, t1]})
    ev = factors.gap_events(panel, f)
    assert len(ev) == 1 and ev.iloc[0]["reaction_i"] == 201


def test_negative_side_selection():
    panel = factors.build_panel(universe(n_inst=35), 0)
    ev = pd.DataFrame([{"instrument_id": "NSE:S00", "event_date": panel.dates[400], "entry_i": 402, "surprise_pct": -8.0},
                       {"instrument_id": "NSE:S01", "event_date": panel.dates[400], "entry_i": 402, "surprise_pct": 8.0}])
    neg = factors.run_event(panel, ev, factors.EventConfig("n", 5, 21, side="neg"), NO_COST, BOUNDS)
    pos = factors.run_event(panel, ev, factors.EventConfig("p", 5, 21, side="pos"), NO_COST, BOUNDS)
    assert neg["events"] == 1 and pos["events"] == 1


@pytest.mark.parametrize("means,t,expected", [
    ((0.5, 0.3, 0.2, -0.1), 2.5, "supported"), ((0.5, 0.3, -0.2, -0.1), 2.5, "inconclusive"),
    ((0.5, 0.3, 0.2, 0.1), 1.2, "inconclusive"), ((-0.1, 0.3, 0.2, 0.1), 2.5, "not supported"),
])
def test_confirmatory_verdict(means, t, expected):
    a, tr, va, te = means
    res = {"splits": {"all": {"n": 80, "mean_excess_pct": a, "t_stat": t}, "train": {"mean_excess_pct": tr},
                      "validation": {"mean_excess_pct": va}, "test": {"mean_excess_pct": te}}}
    assert factors.verdict_confirmatory(res) == expected


def test_registry_iteration5_matches_preregistration():
    reg = factors.registry_iteration5()
    assert {k: len(v) for k, v in reg.items()} == {"H1r_momentum_confirm": 1, "H5r_fundamental_momentum_confirm": 1,
                                                   "H9a_negative_sue_reversal": 2, "H9b_negative_gap_reversal": 2}
    assert reg["H1r_momentum_confirm"][0].feature == "mom_126_21" and reg["H1r_momentum_confirm"][0].top_fraction == 0.1
    assert all(c.control == "liquidity" for v in reg.values() for c in v)
