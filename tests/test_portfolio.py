"""Portfolio engine: cost accounting by hand, timing (trade at next open), causality, benchmark sanity,
turnover, decision rule."""

import numpy as np
import pandas as pd
import pytest

import synth
from mint.backtest import factors
from mint.backtest import portfolio as pf


def two_stock_panel():
    """A rises 1%/day, B flat. Opens equal the previous close (bars_from_closes)."""
    bars = {"NSE:A": synth.bars_from_closes(100 * 1.01 ** np.arange(260), start="2024-01-01"),
            "NSE:B": synth.bars_from_closes(np.full(260, 50.0), start="2024-01-01")}
    return factors.build_panel(bars, 0)


def test_initial_build_costs_and_next_open_timing():
    panel = two_stock_panel()
    elig = panel.eligible
    res = pf.simulate(panel, pf.top_fraction("mom_126_0", 0.5), elig, buy_pct=0.01, sell_pct=0.01, min_universe=2)
    d0 = res.decisions[0]
    first_trade = res.trades[0]
    assert first_trade["date"] == panel.dates[d0 + 1].strftime("%Y-%m-%d")    # trades at the NEXT session
    assert first_trade["buys"] == pytest.approx(1.0) and first_trade["costs"] == pytest.approx(0.01)
    # selected A (momentum); bought at the open of d0+1, NAV at that close = 0.99 * close/open
    o, c = panel["open"]["NSE:A"].iloc[d0 + 1], panel["close"]["NSE:A"].iloc[d0 + 1]
    assert res.nav.iloc[0] == pytest.approx(0.99 * c / o)


def test_flat_prices_zero_costs_keeps_nav_at_one():
    bars = {f"NSE:S{i}": synth.bars_from_closes(np.full(300, 100.0), start="2024-01-01") for i in range(5)}
    panel = factors.build_panel(bars, 0)
    res = pf.simulate(panel, pf.everything(), panel.eligible, 0.0, 0.0, min_universe=5)
    assert np.allclose(res.nav.to_numpy(), 1.0)


def test_unchanged_selection_has_only_drift_turnover():
    panel = two_stock_panel()
    res = pf.simulate(panel, pf.everything(), panel.eligible, 0.001, 0.001, min_universe=2)
    later = res.trades[1:]
    assert later and all((t["buys"] + t["sells"]) / t["book"] < 0.25 for t in later)  # rebalancing drift only


def test_selection_is_causal():
    bars = {f"NSE:S{i}": synth.bars_from_closes(100 * np.exp(np.cumsum(np.random.default_rng(i).normal(0.001, 0.02, 500))),
                                                start="2023-01-02") for i in range(20)}
    p1 = factors.build_panel(bars, 0)
    shocked = {k: v.copy() for k, v in bars.items()}
    for v in shocked.values():
        v.loc[400:, ["open", "high", "low", "close"]] *= np.random.default_rng(7).uniform(0.5, 2.0)
    p2 = factors.build_panel(shocked, 0)
    sel = pf.top_fraction("mom_126_0", 0.2)
    for t in (250, 300, 399):
        assert sel(p1, t, p1.eligible.iloc[t]) == sel(p2, t, p2.eligible.iloc[t])
    r1 = pf.simulate(p1, sel, p1.eligible, 0.002, 0.002, min_universe=10)
    r2 = pf.simulate(p2, sel, p2.eligible, 0.002, 0.002, min_universe=10)
    cut = p1.dates[399]
    pd.testing.assert_series_equal(r1.nav[:cut], r2.nav[:cut])


def test_combo_requires_both_features():
    panel = two_stock_panel()
    panel.f["x"] = panel["close"] * 0 + pd.DataFrame({"NSE:A": 1.0, "NSE:B": np.nan}, index=panel.dates)
    assert pf.combo(("mom_126_0", "x"), 1.0)(panel, 250, panel.eligible.iloc[250]) == ["NSE:A"]


def test_summary_metrics_on_known_series():
    idx = pd.bdate_range("2024-01-01", periods=253)
    nav = pd.Series(1.001 ** np.arange(253), index=idx)
    m = pf.summarise(nav, [])
    assert m["cagr_pct"] == pytest.approx((1.001 ** 252 - 1) * 100, rel=1e-6) and m["max_drawdown_pct"] == pytest.approx(0)


def _p(t, splits_pos, sharpe):
    ex = {"all": {"t_stat": t}}
    for s, pos in zip(("train", "validation", "test"), splits_pos):
        ex[s] = {"mean_excess_pct": 0.5 if pos else -0.5}
    return {"excess_vs_ew": ex, "metrics": {"all": {"sharpe": sharpe}}}


@pytest.mark.parametrize("t,splits,sharpe,expected", [
    (2.5, (1, 1, 0), 1.2, "show"), (1.5, (1, 1, 1), 1.2, "hide"), (2.5, (1, 0, 0), 1.2, "hide"), (2.5, (1, 1, 1), 0.9, "hide"),
])
def test_combo_decision_rule(t, splits, sharpe, expected):
    p1, p2 = {"metrics": {"all": {"sharpe": 1.0}}}, {"metrics": {"all": {"sharpe": 0.8}}}
    assert pf.combo_verdict(_p(t, splits, sharpe), p1, p2) == expected


def test_runner_and_page_on_seeded_db(db):
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient
    from mint.backtest.portfolio_runner import run_portfolios
    from mint.core.models import Instrument, Provenance
    from mint.pipeline.ingest import BENCHMARK_ID
    from mint.storage import repo
    from mint.storage.db import connect
    from mint.web.app import app
    from test_filings import quarters
    rng = np.random.default_rng(3)
    prov = Provenance(source="yahoo", retrieved_at=datetime.now(timezone.utc))
    ids = [f"NSE:S{i:02d}" for i in range(70)]
    insts = [Instrument(instrument_id=i, exchange="NSE", symbol=i[4:], name=i) for i in ids]
    with connect() as con:
        repo.upsert_instruments(con, insts, prov, index_name="NIFTY 500")
        repo.upsert_instruments(con, insts[:10], prov, index_name="NIFTY 100")
        for k, i in enumerate(ids):
            closes = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.015, 900)))
            repo.upsert_bars(con, i, synth.bars_from_closes(closes, volume=2e6, start="2018-01-01"), "split_adjusted", prov)
            q = quarters(n=12, start="2018-03-31", growth=0.005 * (k % 7))
            for r in q.itertuples():
                fid = f"f{k}-{r.period_end.date()}"
                con.execute("INSERT INTO filings VALUES (?, ?, 'test', NULL, ?, 'consolidated', 'Audited', ?, NULL, 'parsed', '5', NULL, now(), 'fixture')",
                            [fid, i, r.period_end.date(), r.disseminated_at])
                for m in ("revenue", "net_income", "operating_income", "shares_outstanding"):
                    con.execute("INSERT INTO filed_financials VALUES (?, ?, ?, 'Q', 'consolidated', ?, ?, ?)",
                                [fid, i, r.period_end.date(), m, float(getattr(r, m)), r.disseminated_at])
        b = synth.bars_from_closes(np.linspace(100, 150, 900), start="2018-01-01")
        repo.upsert_bars(con, BENCHMARK_ID, b, "index_level", prov)
    run = run_portfolios(echo=None)
    assert set(run["universes"]) == {"ex100", "N500"}
    ex = run["universes"]["ex100"]
    assert ex["P1_MOM10"]["metrics"]["all"]["years"] > 0 and ex["decision"]["combo"] in ("show", "hide")
    page = TestClient(app).get("/lab/portfolio")
    assert page.status_code == 200 and "P3_COMBO10" in page.text and "Simulated history" in page.text
