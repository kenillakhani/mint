import json
from datetime import date

import pandas as pd
import pytest

from conftest import FIXTURES
from mint.data import normalize, quality
from synth import bars_from_closes


def test_yahoo_statement_to_long_picks_first_available_field_and_drops_nan():
    frame = pd.DataFrame({pd.Timestamp("2026-06-30"): [100.0, None, 10.0], pd.Timestamp("2026-03-31"): [90.0, 8.0, None]},
                         index=["Total Revenue", "Net Income Common Stockholders", "Net Income"])
    long = normalize.statement_to_long(frame, "income", "Q")
    got = {(str(r.period_end), r.metric): (r.value, r.source_field) for r in long.itertuples()}
    assert got[("2026-06-30", "revenue")] == (100.0, "Total Revenue")
    assert got[("2026-06-30", "net_income")] == (10.0, "Net Income")  # fallback field used
    assert got[("2026-03-31", "net_income")] == (8.0, "Net Income Common Stockholders")
    assert set(long["basis"]) == {"unknown"}


def test_availability_matched_to_first_earnings_event_after_period_end():
    fin = pd.DataFrame({"period_end": [date(2026, 6, 30), date(2025, 6, 30)], "metric": ["revenue", "revenue"],
                        "value": [1.0, 1.0], "period_type": ["Q", "Q"]})
    earnings = pd.DataFrame({"event_time": pd.to_datetime(["2026-07-17 09:00", "2026-04-24 09:00"], utc=True)})
    out = normalize.attach_availability(fin, earnings)
    assert str(out.loc[0, "available_at"].date()) == "2026-07-17"
    assert pd.isna(out.loc[1, "available_at"])  # no event within 120 days -> not backtest-safe, left empty
    assert out.loc[0, "available_at_method"] == "earnings_date_match"


def test_split_adjust_back_adjusts_prices_and_volume():
    bars = pd.DataFrame({"date": [date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 5)],
                         "open": [1000.0, 1010, 202], "high": [1000.0, 1010, 205], "low": [1000.0, 1010, 200],
                         "close": [1000.0, 1010, 204], "volume": [10.0, 10, 50]})
    actions = pd.DataFrame({"ex_date": [date(2026, 1, 5)], "action_type": ["split"], "value": [5.0]})
    adj = normalize.split_adjust(bars, actions)
    assert adj["close"].tolist() == [200.0, 202.0, 204.0]
    assert adj["volume"].tolist() == [50.0, 50.0, 50.0]
    with pytest.raises(ValueError):
        normalize.split_adjust(bars, pd.DataFrame({"ex_date": [date(2026, 1, 5)], "action_type": ["split"], "value": [0.0]}))


def test_nse_bhavcopy_parsing_keeps_equity_series_only():
    df = normalize.nse_bhavcopy((FIXTURES / "bhavcopy_sample_20261028.csv").read_bytes())
    assert set(df["symbol"]) == {"RELIANCE", "TCS", "HDFCBANK"}  # gold bond (GB series) excluded
    rel = df[df["symbol"] == "RELIANCE"].iloc[0]
    assert rel["close"] == 1158.00 and rel["prev_close"] == 1196.20 and str(rel["date"]) == "2026-10-28"


def test_nse_index_csv_parsing():
    df = normalize.nse_index_csv((FIXTURES / "ind_nifty50list.csv").read_bytes())
    assert len(df) == 50 and {"symbol", "industry", "isin"} <= set(df.columns)
    assert df["symbol"].str.strip().eq(df["symbol"]).all()


def test_announcements_classified_deduplicated_and_timestamped():
    items = json.loads((FIXTURES / "nse_announcements_tcs.json").read_text())
    df = normalize.nse_announcements(items + items[:2])  # duplicates from a repeated fetch
    assert len(df) == len(items)
    assert df["ann_id"].str.startswith("nse:").all()
    assert df["disseminated_at"].notna().all() and str(df["disseminated_at"].iloc[0].tzinfo) == "Asia/Kolkata"


@pytest.mark.parametrize("subject,body,category", [
    ("Outcome of Board Meeting", "Unaudited Financial Results for the quarter ended September 30, 2026", "financial_results"),
    ("Bagging/Receiving of orders/contracts", "Company has received an order worth Rs 500 crore", "order_win"),
    ("Copy of Newspaper Publication", "Newspaper publication of notice", "routine"),
    ("Analysts/Institutional Investor Meet/Con. Call Updates", "Schedule of meet", "investor_meet"),
    ("Credit Rating", "ICRA reaffirmed", "credit_rating"),
])
def test_announcement_rules(subject, body, category):
    assert normalize.classify_announcement(subject, body)[0] == category


def test_quality_checks_flag_problems():
    b = bars_from_closes([100, 101, 102, 140, 141])  # +37% jump with no split
    b = pd.concat([b, b.iloc[[-1]]])                   # duplicate date
    b.loc[b.index[1], "high"] = 50.0                   # high below close
    checks = {i["check_name"] for i in quality.check_bars(b, today=date(2030, 1, 1))}
    assert {"extreme_move", "duplicate_dates", "ohlc_inconsistent", "stale"} <= checks


def test_extreme_move_on_split_date_is_not_flagged():
    b = bars_from_closes([500, 501, 100, 101], spread=0.0)
    actions = pd.DataFrame({"ex_date": [b["date"].iloc[2]], "action_type": ["split"], "value": [5.0]})
    assert "extreme_move" not in {i["check_name"] for i in quality.check_bars(b, actions)}


def test_reconcile_reports_conflicts_without_resolving():
    a = bars_from_closes([100, 101, 102])
    r = a.copy()
    r.loc[2, "close"] = 110.0
    issues, n = quality.reconcile_closes(a, r)
    assert n == 3 and issues and issues[0]["check_name"] == "source_conflict" and "1/3" in issues[0]["detail"]
    assert quality.reconcile_closes(a, a)[0] == []


def test_placeholder_bars_removed_and_logged():
    b = bars_from_closes([100, 101, 102, 103])
    b.loc[2, ["open", "high", "low", "close", "volume"]] = [101.0, 101.0, 101.0, 101.0, 0.0]
    cleaned, issues = quality.drop_placeholder_bars(b)
    assert len(cleaned) == 3 and issues[0]["check_name"] == "placeholder_bars_removed"
    real_zero_volume = bars_from_closes([100, 101, 102]).assign(volume=0.0)  # has a range: not a placeholder
    assert len(quality.drop_placeholder_bars(real_zero_volume)[0]) == 3


def test_price_discontinuity_flagged_unless_split():
    b = bars_from_closes([300, 301, 105, 106], spread=0.0)  # -65% (e.g. unadjusted demerger)
    flags = quality.price_discontinuities(b)
    assert len(flags) == 1 and "-65%" in flags[0]
    assert quality.price_discontinuities(b, split_dates={b["date"].iloc[2]}) == []


def test_rate_limiter_is_shared_across_threads(monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor
    from mint.data.http import PoliteClient
    c = PoliteClient(min_interval=0.05)
    starts = []
    def fake_wait_and_record(_):
        c._wait()
        starts.append(time.monotonic())
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(fake_wait_and_record, range(16)))
    starts.sort()
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert min(gaps) >= 0.04  # 8 threads, still ~one request per 50 ms


def test_circuit_breaker_trips_on_429_and_fails_fast():
    import httpx
    from mint.data.http import BlockedError, PoliteClient
    calls = []
    def handler(request):
        calls.append(request.url)
        return httpx.Response(429)
    c = PoliteClient(min_interval=0, circuit_breaker=True)
    c._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(BlockedError):
        c.get("https://nsearchives.nseindia.com/a.xml")
    with pytest.raises(BlockedError):
        c.get("https://nsearchives.nseindia.com/b.xml")
    assert len(calls) == 1  # second call never reached the server
