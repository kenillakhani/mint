"""NSE results XBRL: parsing (both eras), filing-list normalisation and selection, point-in-time fundamental
features (availability cutoff, YoY, SUE, TTM, split-corrected market cap), and storage."""

import json
import math
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

import synth
from conftest import FIXTURES
from mint.backtest import factors
from mint.backtest import fundamental_features as ff
from mint.data import xbrl_results as xr

IST = ZoneInfo("Asia/Kolkata")


# ---------------------------------------------------------------- parser
def test_parse_2017_2024_era_quarter_not_ytd():
    r = xr.parse((FIXTURES / "xbrl_tcs_q3fy25_consolidated.xml").read_bytes())
    assert (r.symbol, r.basis, r.period_start, r.period_end, r.ytd_start) == \
        ("TCS", "consolidated", date(2024, 10, 1), date(2024, 12, 31), date(2024, 4, 1))
    q = r.quarter
    assert q["revenue"] == 639730000000.0 and r.ytd["revenue"] == 1908450000000.0  # quarter vs year-to-date
    assert q["net_income"] == q["net_income_owners"] == 123800000000.0       # owners' share preferred
    assert q["ebit"] == pytest.approx(166660000000.0 + 2340000000.0)
    assert q["operating_income"] == pytest.approx(166660000000.0 + 2340000000.0 - 12430000000.0)
    assert q["shares_outstanding"] == pytest.approx(3620000000.0)
    assert q["eps_diluted"] == 34.21
    assert {s["name"] for s in r.segments} >= {"Manufacturing", "Consumer Business"} and len(r.segments) == 6
    assert not r.warnings


def test_parse_integrated_filing_era():
    r = xr.parse((FIXTURES / "xbrl_integrated_tcs_q2fy27_consolidated.xml").read_bytes())
    assert (r.basis, r.period_start, r.period_end) == ("consolidated", date(2026, 7, 1), date(2026, 9, 30))
    assert r.quarter["revenue"] == 731880000000.0 and r.ytd["revenue"] == 1454630000000.0
    assert len(r.segments) == 6 and all(s["revenue"] for s in r.segments)
    assert sum(s["revenue"] for s in r.segments) == pytest.approx(r.quarter["revenue"], rel=0.02)


def test_parser_rejects_entity_expansion():
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><x>&b;</x>'
    with pytest.raises(Exception):
        xr.parse(bomb)


def _mini_xbrl(start: str | None, end: str, bank: bool = False) -> bytes:
    facts = [f'<DateOfEndOfReportingPeriod contextRef="OneD">{end}</DateOfEndOfReportingPeriod>']
    if start:
        facts.append(f'<DateOfStartOfReportingPeriod contextRef="OneD">{start}</DateOfStartOfReportingPeriod>')
    if bank:
        facts += ['<InterestEarned contextRef="OneD">100</InterestEarned>', '<ProfitLossForThePeriod contextRef="OneD">7</ProfitLossForThePeriod>']
    else:
        facts += ['<RevenueFromOperations contextRef="OneD">100</RevenueFromOperations>']
    return ('<xbrl xmlns="http://www.xbrl.org/2003/instance">' + "".join(facts) + "</xbrl>").encode()


@pytest.mark.parametrize("basis,owners,total,expected", [
    ("consolidated", 90.0, 100.0, 90.0),     # owners' share preferred
    ("consolidated", 0.0, 100.0, 100.0),     # owners reported as 0 alongside a real total: artefact -> total
    ("consolidated", 0.0, 0.0, 0.0),
    ("standalone", 0.0, 100.0, 100.0),       # standalone: owners concept does not apply
    ("consolidated", None, 100.0, 100.0),
])
def test_net_income_owners_vs_total(basis, owners, total, expected):
    m = {k: v for k, v in (("net_income_owners", owners), ("net_income_total", total)) if v is not None}
    xr._derive(m, basis, [])
    assert m["net_income"] == expected


def test_half_year_current_context_is_not_a_quarter():
    r = xr.parse(_mini_xbrl("2025-04-01", "2025-09-30"))
    assert not r.is_quarter and any("not a quarter" in w for w in r.warnings)
    assert xr.parse(_mini_xbrl("2025-07-01", "2025-09-30")).is_quarter


def test_older_bank_format_without_start_date():
    r = xr.parse(_mini_xbrl(None, "2018-06-30", bank=True))
    assert r.is_bank_format and r.is_quarter and r.quarter["net_income"] == 7.0 and "revenue" not in r.quarter
    assert not xr.parse(_mini_xbrl(None, "2018-06-30")).is_quarter  # non-bank without a start date: unverifiable


def test_parser_missing_context_is_reported_not_guessed():
    r = xr.parse(b'<xbrl xmlns="http://www.xbrl.org/2003/instance"><foo contextRef="X">1</foo></xbrl>')
    assert r.period_end is None and r.quarter == {} and r.warnings


# ---------------------------------------------------------------- filing lists
def test_results_list_normalisation_and_selection():
    rows = xr.nse_results_list(json.loads((FIXTURES / "nse_results_list_tcs.json").read_text()))
    rows += xr.nse_integrated_list(json.loads((FIXTURES / "nse_integrated_list_tcs.json").read_text()))
    first = rows[0]
    assert first["disseminated_at"] == datetime(2025, 1, 9, 21, 40, 6, tzinfo=IST)  # exchdisstime, IST
    chosen = xr.choose_filings(rows)
    assert all(r["basis"] == "consolidated" for r in chosen)
    assert len({r["period_end"] for r in chosen}) == len(chosen)
    assert all(r["xbrl_url"].endswith(".xml") for r in chosen)  # old-format filings without XBRL are skipped


def test_choose_prefers_consolidated_then_earliest():
    t = lambda h: datetime(2025, 1, 10, h, tzinfo=IST)
    base = {"period_end": date(2024, 12, 31), "xbrl_url": "u.xml", "period_start": None}
    rows = [{**base, "filing_id": "s", "basis": "standalone", "disseminated_at": t(9)},
            {**base, "filing_id": "c2", "basis": "consolidated", "disseminated_at": t(12)},
            {**base, "filing_id": "c1", "basis": "consolidated", "disseminated_at": t(10)}]
    assert [r["filing_id"] for r in xr.choose_filings(rows)] == ["c1"]
    only_standalone = [rows[0]]
    assert xr.choose_filings(only_standalone)[0]["filing_id"] == "s"


def test_integrated_dissemination_is_later_of_broadcast_and_creation():
    payload = {"data": [{"type": "Integrated Filing- Financials", "seq_Id": 1, "qe_Date": "30-SEP-2026",
                         "consolidated": "Consolidated", "broadcast_Date": "08-Oct-2026 22:07:33",
                         "creation_Date": "08-Oct-2026 22:08:10", "xbrl": "https://x/a.xml"}]}
    assert xr.nse_integrated_list(payload)[0]["disseminated_at"] == datetime(2026, 10, 8, 22, 8, 10, tzinfo=IST)


# ---------------------------------------------------------------- point-in-time features
def quarters(n=14, start="2018-06-30", growth=0.03, lag_days=20, hour=20, noise=None):
    pes = pd.date_range(start, periods=n, freq="QE")
    rev = 1000 * (1 + growth) ** np.arange(n)
    ni = rev * 0.1 + (noise if noise is not None else 0)
    return pd.DataFrame({"period_end": pes,
                         "disseminated_at": [pd.Timestamp(p + pd.Timedelta(days=lag_days)).tz_localize(IST) + pd.Timedelta(hours=hour)
                                             for p in pes],
                         "revenue": rev, "net_income": ni, "operating_income": rev * 0.15, "shares_outstanding": 1e6})


def test_yoy_ttm_and_margins():
    f = ff.quarterly_features(quarters())
    last = f.iloc[-1]
    assert last["rev_yoy"] == pytest.approx(1.03 ** 4 - 1)
    assert last["ttm_op_margin"] == pytest.approx(0.15) and last["ttm_net_margin"] == pytest.approx(0.10)
    assert math.isnan(f.iloc[2]["ttm_revenue"]) and not math.isnan(f.iloc[3]["ttm_revenue"])
    assert math.isnan(f.iloc[0]["rev_yoy"])  # no comparable quarter yet


def test_ttm_undefined_across_gap():
    q = quarters().drop(index=10).reset_index(drop=True)
    f = ff.quarterly_features(q)
    assert math.isnan(f.iloc[10]["ttm_revenue"])


def test_sue_hand_computed():
    noise = np.array([0, 3, -2, 5, 1, -4, 2, 6, -1, 3, 0, 8, 2, -3], dtype=float)
    q = quarters(noise=noise)
    f = ff.quarterly_features(q)
    ni = q["net_income"].to_numpy()
    d = ni[4:] - ni[:-4]                       # seasonal differences for quarters 4..13
    expected = d[-1] / np.std(d[-9:-1], ddof=1)  # previous 8 differences
    assert f.iloc[-1]["sue"] == pytest.approx(expected)
    assert math.isnan(f.iloc[6]["sue"])        # only 2 prior differences (< 4 required)


def test_availability_cutoff_1530_ist():
    dates = pd.bdate_range("2025-01-01", periods=30)
    d = dates[10]
    before = pd.Timestamp(d.date()).tz_localize(IST) + pd.Timedelta(hours=12)
    after = pd.Timestamp(d.date()).tz_localize(IST) + pd.Timedelta(hours=21, minutes=40)
    assert ff.effective_session(dates, before) == 10      # intraday filing: usable at that day's close
    assert ff.effective_session(dates, after) == 11       # evening filing: next session
    assert ff.effective_session(dates, before, entry_rule=True) == 11   # H6 entry: first session after the date
    weekend = pd.Timestamp("2025-01-04 10:00").tz_localize(IST)         # a Saturday
    assert dates[ff.effective_session(dates, weekend)] == pd.Timestamp("2025-01-06")


def test_split_factor_undoes_retroactive_adjustment():
    dates = pd.bdate_range("2024-01-01", periods=10)
    actions = pd.DataFrame({"ex_date": [dates[5].date()], "action_type": ["split"], "value": [5.0]})
    f = ff.split_factor(dates, actions)
    assert list(f) == [5.0] * 5 + [1.0] * 5


def _bars(n_inst=6):
    return {f"NSE:S{i}": synth.bars_from_closes(np.linspace(100, 140 + i, 900), start="2018-01-01") for i in range(n_inst)}


def _panel_with_filings(n_inst=6, disseminate_hour=20):
    bars = _bars(n_inst)
    panel = factors.build_panel(bars, 0)
    q = {k: quarters(n=12, start="2018-03-31", growth=0.01 * (i + 1), hour=disseminate_hour) for i, k in enumerate(bars)}
    return panel, q


def test_features_appear_only_after_dissemination():
    panel, q = _panel_with_filings()
    ff.add_to_panel(panel, q, {}, {})
    iid = "NSE:S0"
    first = q[iid].iloc[4]  # first quarter with a YoY comparable
    eff = ff.effective_session(panel.dates, first["disseminated_at"])
    assert math.isnan(panel["rev_yoy"][iid].iloc[eff - 1]) and not math.isnan(panel["rev_yoy"][iid].iloc[eff])


def test_future_filings_do_not_change_past_features():
    panel1, q = _panel_with_filings()
    ff.add_to_panel(panel1, q, {}, {})
    cut = panel1.dates.get_loc(panel1.dates[600])
    q2 = {k: v.copy() for k, v in q.items()}
    for v in q2.values():
        late = v["disseminated_at"] > pd.Timestamp(panel1.dates[cut].date()).tz_localize(IST) + pd.Timedelta(hours=15, minutes=30)
        v.loc[late, ["revenue", "net_income"]] *= 3.0
    panel2 = factors.build_panel(_bars(), 0)
    ff.add_to_panel(panel2, q2, {}, {})
    pd.testing.assert_frame_equal(panel1["sue"].iloc[: cut + 1], panel2["sue"].iloc[: cut + 1])
    for feat in ("rev_yoy", "ni_yoy", "ttm_net_margin"):
        pd.testing.assert_frame_equal(panel1[feat].iloc[: cut + 1], panel2[feat].iloc[: cut + 1])
        # the perturbation is real: later values differ
        assert not panel1[feat].iloc[cut + 1:].equals(panel2[feat].iloc[cut + 1:])


def test_market_cap_gate_excludes_mismatched_instruments():
    panel, q = _panel_with_filings()
    last_close = panel["close"]["NSE:S1"].iloc[-1]
    snaps = {"NSE:S0": panel["close"]["NSE:S0"].iloc[-1] * 1e6, "NSE:S1": last_close * 1e6 * 3}  # S1 off by 200%
    diag = ff.add_to_panel(panel, q, {}, snaps)
    assert list(diag["mcap_gate_excluded"]) == ["NSE:S1"]
    assert panel["earnings_yield"]["NSE:S1"].isna().all() and panel["earnings_yield"]["NSE:S0"].notna().any()


def test_sue_events_enter_after_dissemination_date():
    panel, q = _panel_with_filings()
    ev = ff.sue_events(panel, q)
    assert not ev.empty
    for r in ev.itertuples():
        assert panel.dates[r.entry_i] > r.event_date


def test_registry_iteration4_matches_preregistration():
    reg = factors.registry_iteration4()
    assert {k: len(v) for k, v in reg.items()} == {"H5_fundamental_momentum": 3, "H6_sue_drift": 4,
                                                   "H7_profitability": 2, "H8_value": 2}


# ---------------------------------------------------------------- storage
def test_store_filing_writes_point_in_time_rows(db):
    from mint.pipeline.ingest import _store_filing
    from mint.storage.db import connect
    parsed = xr.parse((FIXTURES / "xbrl_tcs_q3fy25_consolidated.xml").read_bytes())
    f = {"filing_id": "nse_results:1", "source": "nse_results", "period_start": date(2024, 10, 1),
         "period_end": date(2024, 12, 31), "basis": "consolidated", "audited": "Audited",
         "disseminated_at": datetime(2025, 1, 9, 21, 40, 6, tzinfo=IST), "xbrl_url": "https://nsearchives.nseindia.com/x.xml"}
    _store_filing("NSE:TCS", f, parsed, "parsed", [])
    with connect(read_only=True) as con:
        fin = con.execute("SELECT metric, value, available_at, source FROM financials WHERE instrument_id='NSE:TCS'").df()
        segs = con.execute("SELECT count(*) FROM filed_segments").fetchone()[0]
    rev = fin[fin["metric"] == "revenue"].iloc[0]
    assert rev["value"] == 639730000000.0 and rev["source"] == "nse_xbrl"
    assert pd.Timestamp(rev["available_at"]) == pd.Timestamp("2025-01-09 21:40:06", tz=IST)
    assert "interest_expense" in set(fin["metric"]) and segs == 6


def test_features_never_compare_across_basis():
    """Standalone quarters 2018-19, consolidated from 2019-06 at twice the size, both filed from then on.
    A cross-basis YoY would show ~+100%; within-basis YoY shows the true ~+12.6%."""
    stand = quarters(n=12, start="2018-03-31", growth=0.03).assign(basis="standalone")
    cons = quarters(n=8, start="2019-06-30", growth=0.03)
    cons["revenue"] *= 2 * (1.03 ** 5)  # consolidated level continues the same growth path, at 2x scale
    cons["net_income"] *= 2 * (1.03 ** 5)
    cons = cons.assign(basis="consolidated")
    bars = _bars(4)
    panel = factors.build_panel(bars, 0)
    q = {"NSE:S0": pd.concat([stand, cons], ignore_index=True)}
    ff.add_to_panel(panel, q, {}, {})
    yoy = panel["rev_yoy"]["NSE:S0"].dropna()
    assert yoy.max() < 0.2 and yoy.min() > 0.05   # no spurious +100% jump at the switch
    ev = ff.sue_events(panel, q)
    assert not ev.duplicated(["instrument_id", "event_date"]).any()


@pytest.mark.parametrize("owners,nci,total,expected", [
    (27.9, 25.4, 53.3, 27.9),     # BAJAJFINSV-like: identity holds -> owners' share, even at ~50%
    (73.4, 0.0, 288.3, 288.3),    # BALKRISIND Q1 FY26: NCI 0 but owners != total -> total
    (628.6, 0.0, 450.8, 450.8),   # owners above total with NCI 0 -> total
    (-4.0, -13.0, -17.0, -4.0),   # losses, identity holds -> owners
])
def test_owners_validated_by_nci_identity(owners, nci, total, expected):
    m = {"net_income_owners": owners, "net_income_nci": nci, "net_income_total": total}
    w = []
    xr._derive(m, "consolidated", w)
    assert m["net_income"] == pytest.approx(expected)
    assert bool(w) == (expected != owners)


def test_owners_above_total_without_nci_uses_total():
    m = {"net_income_owners": 628.6, "net_income_total": 450.8}
    xr._derive(m, "consolidated", [])
    assert m["net_income"] == 450.8


def test_owners_profit_implausibly_small_uses_total():
    m = {"net_income_owners": 52.7, "net_income_total": 3310.6}
    w = []
    xr._derive(m, "consolidated", w)
    assert m["net_income"] == 3310.6 and w
