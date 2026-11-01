"""Backtest engine: causality (no look-ahead), exit mechanics, statistics, baselines, persistence, UI."""

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

import synth
from mint.analytics import setups
from mint.analytics.risk import CostModel
from mint.analytics.technicals import compute_indicators, swing_points
from mint.backtest import engine, metrics
from mint.core.models import SetupStatus

NO_COST = CostModel(stt_pct=0, exchange_txn_pct=0, sebi_pct=0, stamp_duty_buy_pct=0, gst_pct_on_fees=0,
                    dp_charge_per_sell_inr=0, slippage_bps=0)


def market(seed=3, n=700):
    """Random walk with drift regimes plus the synthetic breakout/pullback episodes spliced in."""
    rng = np.random.default_rng(seed)
    steps = rng.normal(0.0006, 0.015, n)
    steps[200:350] += 0.002  # trending regime
    closes = 100 * np.exp(np.cumsum(steps))
    vols = rng.uniform(0.6e6, 1.6e6, n)
    vols[rng.choice(n, 25, replace=False)] *= 3
    return synth.bars_from_closes(closes, volumes=vols, spread=0.012)


def ind_of(bars):
    df = bars.set_index(pd.to_datetime(bars["date"]))[["open", "high", "low", "close", "volume"]]
    return compute_indicators(df)


# ---------------------------------------------------------------- causality
@pytest.mark.parametrize("t", [250, 333, 480, 699])
def test_causal_pivots_equal_pivots_on_truncated_history(t):
    ind = ind_of(market())
    full = swing_points(ind)
    pd.testing.assert_frame_equal(engine.causal_pivots(full, t), swing_points(ind.iloc[: t + 1]))


@pytest.mark.parametrize("bars_fn", [market, synth.uptrend_breakout, synth.uptrend_pullback])
def test_signals_match_brute_force_live_evaluation(cfg, bars_fn):
    """The prefilter + causal pivots must produce exactly what the live code yields bar by bar on truncated data."""
    ind = ind_of(bars_fn())
    fast = engine.detect_signals(ind, cfg["setups"], cfg["risk"])
    brute = {}
    for t in range(setups.MIN_BARS - 1, len(ind)):
        plan = setups.evaluate(ind.iloc[: t + 1], cfg["setups"], cfg["risk"])
        if plan.status in (SetupStatus.QUALIFYING, SetupStatus.BELOW_THRESHOLD):
            brute[t] = plan
    assert fast.keys() == brute.keys()
    for t in fast:
        assert (fast[t].setup, fast[t].stop, fast[t].targets[0].price, fast[t].status) == \
               (brute[t].setup, brute[t].stop, brute[t].targets[0].price, brute[t].status)
    if bars_fn is not market:
        assert fast, "fixture should produce at least one setup"


def test_future_bars_cannot_change_past_signals(cfg):
    bars = market()
    cut = 500
    a = engine.detect_signals(ind_of(bars), cfg["setups"], cfg["risk"])
    shocked = bars.copy()
    shocked.loc[cut + 1 :, ["open", "high", "low", "close"]] *= 1.6  # rewrite the future
    b = engine.detect_signals(ind_of(shocked), cfg["setups"], cfg["risk"])
    assert {t for t in a if t <= cut} == {t for t in b if t <= cut}


# ---------------------------------------------------------------- exit mechanics
def arrays(rows):
    o, h, l, c = (np.array(x, dtype=float) for x in zip(*rows))
    return o, h, l, c


def sim(rows, stop=95.0, target=110.0, max_hold=5, mode="next_open", costs=NO_COST):
    o, h, l, c = arrays(rows)
    return engine.simulate_trade(o, h, l, c, 0, stop, target, max_hold, costs, mode)


SIGNAL = (100, 101, 99, 100)  # signal bar: close 100 -> planned risk 5


def test_target_hit():
    r = sim([SIGNAL, (100, 104, 99, 103), (103, 111, 102, 108)])
    assert r["exit_reason"] == "target" and r["exit_price"] == 110 and r["r_net"] == pytest.approx(2.0)
    assert r["bars_held"] == 2


def test_stop_hit_and_same_bar_tie_counts_as_stop():
    assert sim([SIGNAL, (100, 101, 94, 96)])["r_net"] == pytest.approx(-1.0)
    tie = sim([SIGNAL, (100, 112, 94, 100)])
    assert tie["exit_reason"] == "stop"


def test_gap_through_stop_loses_more_than_1r():
    r = sim([SIGNAL, (100, 102, 99, 101), (90, 92, 88, 91)])
    assert r["exit_reason"] == "gap_stop" and r["exit_price"] == 90 and r["r_net"] == pytest.approx(-2.0)


def test_gap_above_target_exits_at_open():
    r = sim([SIGNAL, (100, 102, 99, 101), (115, 116, 113, 114)])
    assert r["exit_reason"] == "gap_target" and r["exit_price"] == 115


def test_entry_gap_skips_trade():
    assert sim([SIGNAL, (94, 96, 93, 95)])["exit_reason"] == "skipped_gap_below_stop"
    assert sim([SIGNAL, (111, 112, 110, 111)])["exit_reason"] == "skipped_gap_above_target"


def test_time_exit_and_censoring():
    flat = [(100, 101, 99, 100)] * 4
    r = sim([SIGNAL] + flat, max_hold=3)
    assert r["exit_reason"] == "time" and r["bars_held"] == 3
    assert sim([SIGNAL] + flat[:2], max_hold=3)["exit_reason"] == "censored"
    assert sim([SIGNAL])["exit_reason"] == "censored"  # no next bar to enter


def test_r_uses_planned_risk_not_fill_risk():
    # next open 96 is just above the stop: risk at fill is 1, planned risk is 5
    r = sim([SIGNAL, (96, 111, 95.5, 110)])
    assert r["r_net"] == pytest.approx((110 - 96) / 5)


def test_signal_close_mode_and_costs():
    rows = [SIGNAL, (100, 111, 99, 108)]
    free = sim(rows, mode="signal_close")
    paid = sim(rows, mode="signal_close", costs=CostModel())
    assert free["r_net"] == pytest.approx(2.0) and paid["r_net"] < free["r_net"]


# ---------------------------------------------------------------- statistics
def trades_frame(rs, months=None):
    n = len(rs)
    months = months or [f"2024-{(i % 12) + 1:02d}" for i in range(n)]
    return pd.DataFrame({"r_net": rs, "ret_net_pct": rs, "bars_held": [5] * n, "exit_reason": ["target"] * n,
                         "signal_date": [f"{m}-15" for m in months], "exit_date": [f"{m}-20" for m in months],
                         "discontinuity": [False] * n, "planned_rr_net": [2.0] * n})


def test_summary_statistics_hand_values():
    s = metrics.summarize(trades_frame([2.0, -1.0, -1.0, 2.0, -1.0]))
    assert s["n"] == 5 and s["win_rate"] == pytest.approx(0.4) and s["expectancy_r"] == pytest.approx(0.2)
    assert s["profit_factor"] == pytest.approx(4 / 3) and s["breakeven_win_rate_at_avg_rr"] == pytest.approx(1 / 3)
    lo, hi = s["expectancy_ci95"]
    assert lo <= 0.2 <= hi


def test_max_drawdown_and_no_loss_profit_factor():
    assert metrics.max_drawdown_r(pd.Series([1.0, -1.0, -1.0, 2.0]), pd.Series(["a", "b", "c", "d"])) == 2.0
    assert metrics.summarize(trades_frame([1.0, 2.0]))["profit_factor"] is None


def test_clustered_ci_is_wider_than_naive_when_trades_cluster():
    rs = [1.0] * 20 + [-1.0] * 20
    clustered = trades_frame(rs, months=["2024-01"] * 20 + ["2024-02"] * 20)
    lo, hi = metrics.summarize(clustered)["expectancy_ci95"]
    assert hi - lo > 1.5  # two clusters -> almost no information, unlike 40 independent trades


def test_bootstrap_diff_sign():
    a, b = trades_frame([1.0] * 12), trades_frame([0.0] * 12)
    point, lo, hi = metrics.cluster_bootstrap_diff(a, b)
    assert point == 1.0 and lo == pytest.approx(1.0) and hi == pytest.approx(1.0)


# ---------------------------------------------------------------- orchestration
@pytest.fixture()
def universe(cfg):
    series = {"NSE:AAA": synth.uptrend_breakout(), "NSE:BBB": market(1, 256), "NSE:CCC": market(2, 256),
              "NSE:DDD": synth.uptrend_pullback()}
    prepared = [engine.prepare(k, v, None, cfg["setups"], cfg["risk"]) for k, v in series.items()]
    params = engine.BacktestParams(index="T", max_hold=10, baseline_samples=2, seed=11, setups_cfg=cfg["setups"],
                                   risk_cfg=cfg["risk"])
    return prepared, params


def test_run_controls_are_same_date_with_matched_geometry(universe):
    prepared, params = universe
    tr = engine.run(prepared, params)
    sig = tr[tr["variant"] == "signal"]
    assert not sig.empty
    ctl = tr[tr["variant"] != "signal"]
    assert not ctl.empty and set(ctl["parent"]) <= set(sig["trade_id"])
    for _, c in ctl.iterrows():
        parent = sig[sig["trade_id"] == c["parent"]].iloc[0]
        assert c["signal_date"] == parent["signal_date"] and c["instrument_id"] != parent["instrument_id"]
    assert set(tr["split"]) <= {"train", "validation", "test"}


def test_run_is_deterministic(universe):
    prepared, params = universe
    a, b = engine.run(prepared, params), engine.run(prepared, params)
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))


def test_one_open_position_per_instrument_setup_stream(universe):
    prepared, params = universe
    tr = engine.run(prepared, params)
    sig = tr[(tr["variant"] == "signal") & tr["entry_date"].notna()].sort_values("signal_date")
    for _, g in sig.groupby(["instrument_id", "setup", "stream"]):
        exits = pd.to_datetime(g["exit_date"]).shift(1)
        assert (pd.to_datetime(g["signal_date"])[1:] > exits[1:]).all()


def test_splits_are_chronological():
    tr = pd.DataFrame({"signal_date": ["2020-01-01", "2021-06-01", "2023-01-01", "2024-01-01", "2025-01-01"]})
    out = engine.assign_splits(tr, engine.BacktestParams(index="T"))
    assert list(out["split"]) == ["train", "train", "train", "validation", "test"]


# ---------------------------------------------------------------- persistence + UI
@pytest.fixture()
def seeded(db, cfg):
    from mint.core.models import Instrument, Provenance
    from mint.storage import repo
    from mint.storage.db import connect
    prov = Provenance(source="yahoo", retrieved_at=datetime.now(timezone.utc))
    series = {"AAA": synth.uptrend_breakout(), "BBB": market(1, 256), "CCC": market(2, 256), "DDD": synth.uptrend_pullback()}
    insts = [Instrument(instrument_id=f"NSE:{s}", exchange="NSE", symbol=s, name=s, industry="X") for s in series]
    with connect() as con:
        repo.upsert_instruments(con, insts, prov, index_name="T")
        for i, (s, b) in zip(insts, series.items()):
            repo.upsert_bars(con, i.instrument_id, b, "split_adjusted", prov)
    return db


def test_runner_persists_and_reloads(seeded):
    from mint.backtest.runner import list_runs, load_run, load_trades, run_backtest
    from mint.storage.db import connect
    res = run_backtest(index="T", max_hold=10, baseline_samples=2, echo=None)
    with connect(read_only=True) as con:
        runs = list_runs(con)
        run = load_run(con, res["run_id"])
        trades = load_trades(con, res["run_id"])
    assert runs[0]["run_id"] == res["run_id"] and run["fingerprint"]["sha256"]
    assert run["params"]["risk_cfg"]["min_reward_risk"] == 2.0  # config snapshot stored with the run
    assert len(trades) == len(res["trades"]) and run["summary"]["caveats"]


def test_backtest_pages_render(seeded):
    from fastapi.testclient import TestClient
    from mint.backtest.runner import run_backtest
    from mint.web.app import app
    res = run_backtest(index="T", max_hold=10, baseline_samples=2, echo=None)
    c = TestClient(app)
    assert c.get("/lab/backtests").status_code == 200
    page = c.get(f"/lab/backtests/{res['run_id']}")
    assert page.status_code == 200 and "Survivorship" in page.text
    tr = res["trades"]
    done = tr[(tr["variant"] == "signal") & tr["exit_reason"].isin(engine.CLOSED)]
    assert not done.empty, "fixture universe should yield at least one closed trade"
    setup, stream = done.iloc[0]["setup"], done.iloc[0]["stream"]
    eq = c.get(f"/lab/api/backtests/{res['run_id']}/equity", params={"setup": setup, "stream": stream})
    assert eq.status_code == 200 and eq.json()["signal"]
    assert c.get("/lab/backtests/nope").status_code == 404
