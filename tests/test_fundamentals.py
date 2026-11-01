import pandas as pd
import pytest

from mint.analytics import fundamentals as fa
from mint.core.models import MetricStatus
from synth import QUARTERS, financials, healthy_company, quarterly_series


def test_safe_ratio_rejects_invalid_denominators():
    assert fa.safe_ratio("x", 10, 0).status == MetricStatus.UNDEFINED
    neg = fa.safe_ratio("pe", 100, -5, den_label="net income")
    assert neg.status == MetricStatus.UNDEFINED and "negative" in neg.reason and neg.value is None
    assert fa.safe_ratio("x", None, 5).status == MetricStatus.UNAVAILABLE
    assert fa.safe_ratio("x", float("nan"), 5).status == MetricStatus.UNAVAILABLE
    assert fa.safe_ratio("x", 10, 4).value == 2.5


def test_growth_undefined_on_non_positive_base():
    assert fa.growth("g", 120, 100).value == pytest.approx(20.0)
    assert fa.growth("g", 50, -10).status == MetricStatus.UNDEFINED  # loss -> profit is not "+600%"
    assert fa.growth("g", 50, 0).status == MetricStatus.UNDEFINED
    assert fa.growth("g", 50, None).status == MetricStatus.UNAVAILABLE


def test_ttm_requires_four_consecutive_quarters():
    fin = financials(quarterly_series("net_income", {q: 10.0 for q in QUARTERS}))
    m = fa.ttm(fa.wide(fin, "Q"), "net_income")
    assert m.ok and m.value == 40.0 and "2026-06-30" in m.period


def test_ttm_reports_gap_instead_of_guessing():
    values = {q: 10.0 for q in QUARTERS if q != "2025-09-30"}
    m = fa.ttm(fa.wide(financials(quarterly_series("net_income", values)), "Q"), "net_income")
    assert not m.ok and "gap" in m.reason and "2025-09" in m.reason


def test_yoy_matches_same_quarter_last_year():
    rows = quarterly_series("revenue", {"2025-06-30": 100.0, "2026-03-31": 130.0, "2026-06-30": 125.0})
    qt = fa.quarterly_table(financials(rows))
    latest = qt.iloc[0]
    assert str(latest["period_end"]) == "2026-06-30"
    assert latest["revenue_yoy_pct"] == pytest.approx(25.0)
    assert latest["revenue_qoq_pct"] == pytest.approx(125 / 130 * 100 - 100)


def test_key_ratios_on_healthy_company():
    r = fa.key_ratios(healthy_company(), market_cap=20000.0)
    # FY2026: NI = 5000 * 0.2 * 0.7 = 700; average equity = (3750 + 3000) / 2
    assert r["roe"].ok and r["roe"].value == pytest.approx(700 / 3375 * 100)
    assert r["debt_equity"].value == pytest.approx(750 / 3750)
    assert r["interest_coverage"].value == pytest.approx(1000 / 20)
    assert r["pe"].ok and "TTM" in r["pe"].period
    assert r["ev_ebitda"].ok and r["enterprise_value"].value == pytest.approx(20000 + 750 - 375)


def test_pe_undefined_for_loss_making_company():
    r = fa.key_ratios(healthy_company(net_income_sign=-1.0), market_cap=20000.0)
    assert r["pe"].status == MetricStatus.UNDEFINED and r["pe"].value is None
    assert r["roe"].value < 0  # ROE can be negative; only the denominator must be valid


def test_financial_companies_get_not_meaningful_ratios():
    r = fa.key_ratios(healthy_company(), market_cap=20000.0, is_financial=True)
    for k in ("roce", "ev_ebitda", "interest_coverage", "debt_equity"):
        assert r[k].status == MetricStatus.UNDEFINED and "not meaningful" in r[k].reason
    assert r["roe"].ok
    assert fa.is_financial_industry("Financial Services") and not fa.is_financial_industry("Information Technology")


def test_zero_interest_expense_explained():
    fin = healthy_company()
    fin.loc[fin["metric"] == "interest_expense", "value"] = 0.0
    m = fa.key_ratios(fin, market_cap=1.0)["interest_coverage"]
    assert m.status == MetricStatus.UNDEFINED and m.reason == "no interest expense reported"


def test_momentum_and_margin_change():
    m = fa.latest_quarter_momentum(healthy_company(rev_growth_q=0.05))
    assert m["revenue_yoy"].value == pytest.approx((1.05 ** 4 - 1) * 100)
    assert m["op_margin_change_bps"].value == pytest.approx(0.0)


def test_empty_inputs_do_not_crash():
    empty = pd.DataFrame(columns=["period_end", "period_type", "metric", "value"])
    assert fa.quarterly_table(empty).empty
    assert not fa.latest_quarter_momentum(empty)["revenue_yoy"].ok
    assert not fa.key_ratios(empty, None)["pe"].ok


def test_prefer_sources_and_reconcile():
    rows = [("2026-06-30", "Q", "revenue", 100.0, "yahoo"), ("2026-06-30", "Q", "revenue", 101.0, "nse_xbrl"),
            ("2026-06-30", "Q", "net_income", 10.0, "yahoo"), ("2026-06-30", "Q", "net_income", 12.0, "nse_xbrl"),
            ("2026-03-31", "Q", "revenue", 90.0, "yahoo"), ("2026-03-31", "A", "total_equity", 500.0, "yahoo")]
    fin = pd.DataFrame(rows, columns=["period_end", "period_type", "metric", "value", "source"])
    best = fa.prefer_sources(fin)
    got = {(r.period_end, r.metric): (r.value, r.source) for r in best.itertuples()}
    assert got[("2026-06-30", "revenue")] == (101.0, "nse_xbrl")          # filing wins
    assert got[("2026-03-31", "revenue")] == (90.0, "yahoo")              # aggregator fills the gap
    assert got[("2026-03-31", "total_equity")] == (500.0, "yahoo")
    rec = fa.reconcile_sources(fin)
    assert rec["compared"] == 2 and [c["metric"] for c in rec["conflicts"]] == ["net_income"]  # 1% ok, 20% flagged


def test_consistent_basis_drops_other_basis_filing_rows():
    rows = [("2018-06-30", "Q", "revenue", 50.0, "nse_xbrl", "standalone"),
            ("2019-06-30", "Q", "revenue", 120.0, "nse_xbrl", "consolidated"),
            ("2018-06-30", "Q", "revenue", 100.0, "yahoo", "unknown")]
    fin = pd.DataFrame(rows, columns=["period_end", "period_type", "metric", "value", "source", "basis"])
    best = fa.prefer_sources(fa.consistent_basis(fin))
    got = {r.period_end: (r.value, r.source) for r in best.itertuples()}
    assert got["2018-06-30"] == (100.0, "yahoo") and got["2019-06-30"] == (120.0, "nse_xbrl")


def test_fundamental_momentum_is_revenue_yoy_percentile():
    from mint.analytics import scoring
    m = fa.growth("revenue_yoy", 125.0, 100.0, period="Q ending 2026-06-30 vs 2025-06-30")
    score, expl, ev = scoring.fundamental_momentum(80.0, m)
    assert score == 80.0 and ev == {"revenue_yoy_pct": pytest.approx(25.0)} and "H5r" in expl
    undefined = fa.growth("revenue_yoy", 50.0, -10.0)
    s2, e2, _ = scoring.fundamental_momentum(None, undefined)
    assert s2 is None and "negative" in e2  # reason carried through, nothing invented


def test_plausible_share_count_skips_mis_scaled_filing():
    """SWANCORP Jun-2026: one XBRL share count in the wrong unit (1e5x) must not become the market-cap input."""
    import pandas as pd
    from mint.pipeline.analyze import plausible_share_count
    sh = pd.DataFrame({"period_end": pd.to_datetime(["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30"]),
                       "value": [313457000.0, 313457000.0, 313457000.0, 31345688600000.0]})
    v, period, note = plausible_share_count(sh)
    assert v == 313457000.0 and str(period.date()) == "2026-03-31" and "2026-06-30" in note
    # a genuine 1:10 split is kept
    split = sh.assign(value=[1e8, 1e8, 1e8, 1e9])
    assert plausible_share_count(split)[0] == 1e9 and plausible_share_count(split)[2] is None
    assert plausible_share_count(sh.iloc[:0])[0] is None


def test_plausible_share_count_uses_eps_identity_when_history_is_mis_scaled():
    """FIVESTAR: every older filing 1e5x too large, latest correct. Net income / EPS picks the right one."""
    import pandas as pd
    from mint.pipeline.analyze import plausible_share_count
    d = pd.to_datetime(["2026-03-31", "2026-06-30", "2026-09-30"])
    sh = pd.DataFrame({"period_end": d, "value": [2.95e13, 2.95e13, 295196000.0]})
    fin = pd.DataFrame({"period_end": list(d) * 2, "period_type": "Q", "metric": ["net_income"] * 3 + ["eps_basic"] * 3,
                        "value": [2.69e9, 2.71e9, 2.99e9, 9.14, 9.19, 10.14]})
    v, period, note = plausible_share_count(sh, fin)
    assert v == 295196000.0 and period == d[2] and note is None
    bad_latest = sh.assign(value=[2.95e8, 2.95e8, 2.95e13])  # SWANCORP shape, with EPS available
    v, period, note = plausible_share_count(bad_latest, fin)
    assert v == 2.95e8 and period == d[1] and "2026-09-30" in note
