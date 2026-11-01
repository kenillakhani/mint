"""Survivorship-safe universe (iteration 7): parsers, symbol continuity, back-adjustment, breaks, ranks,
and the property that matters - stocks that later disappear are in the universe while they traded."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from conftest import FIXTURES
from mint.backtest import pit_universe as pu
from mint.data import market_history as mh


def test_action_factor_parsing():
    assert mh.action_factor(" Bonus 1:1") == ("bonus", 2.0)
    assert mh.action_factor(" Bonus 4:10") == ("bonus", 1.4)
    assert mh.action_factor(" Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share") == ("split", 5.0)
    assert mh.action_factor("Consolidation Of Shares From Re 1/- Per Share To Rs 10/- Per Share") == ("consolidation", 0.1)
    assert mh.action_factor("Interim Dividend - Rs 5 Per Share")[1] is None
    assert mh.action_factor("Demerger")[0] == "demerger"


def test_legacy_url_format():
    assert mh.legacy_url(date(2019, 6, 14)).endswith("/EQUITIES/2019/JUN/cm14JUN2019bhav.csv.zip")


def eod_rows(symbol, closes, start="2020-01-01", tv=1e8):
    d = pd.bdate_range(start, periods=len(closes))
    return pd.DataFrame({"date": [x.date() for x in d], "symbol": symbol, "isin": "X", "open": closes, "high": closes,
                         "low": closes, "close": closes, "prev_close": closes, "volume": 1.0,
                         "traded_value": tv, "trades": 1.0})


def test_symbol_chain_is_one_company():
    eod = pd.concat([eod_rows("A", [1.0] * 3, "2020-01-01"), eod_rows("B", [1.0] * 3, "2020-01-06"),
                     eod_rows("C", [1.0] * 3, "2020-01-13")])
    changes = pd.DataFrame({"old_symbol": ["A", "B"], "new_symbol": ["B", "C"],
                            "change_date": [date(2020, 1, 6), date(2020, 1, 13)]})
    assert set(pu.canonical_symbols(eod, changes)) == {"C"}


def test_split_with_action_is_continuous_and_unexplained_jump_is_handled():
    closes = [100.0] * 5 + [20.0] * 5 + [60.0] * 5         # 1:5 split (explained), then x3 jump (unexplained)
    g = eod_rows("S", closes).assign(date=lambda d: pd.to_datetime(d["date"])).set_index("date")
    split_day = g.index[5]
    actions = pd.DataFrame({"ex_date": [split_day.date()], "factor": [5.0]})
    prim, br = pu.adjust_series(g, actions, "primary")
    raw, br2 = pu.adjust_series(g, actions, "raw")
    assert raw["close"].iloc[4] == pytest.approx(20.0)                        # back-adjusted, no fake crash
    for adj in (prim, raw):
        assert adj["close"].pct_change().iloc[5] == pytest.approx(0.0)        # split day is continuous
    assert len(br) == 1 and br[0]["date"] == g.index[10] and br[0]["ratio"] == pytest.approx(3.0)
    assert prim["close"].pct_change().iloc[10] == pytest.approx(0.0)          # primary: spliced
    assert raw["close"].pct_change().iloc[10] == pytest.approx(2.0)           # sensitivity: kept


def test_rank_needs_history_and_delisted_stock_counts_while_trading():
    n = 200
    live = eod_rows("LIVE", list(np.linspace(100, 120, n)), tv=2e8)
    dead = eod_rows("DEAD", list(np.linspace(100, 5, 160)), tv=3e8)        # collapses, stops trading after 160 days
    small = eod_rows("SMALL", list(np.linspace(10, 11, n)), tv=1e7)
    pit = pu.build(pd.concat([live, dead, small]), pd.DataFrame(columns=["symbol", "ex_date", "factor"]),
                   pd.DataFrame(columns=["old_symbol", "new_symbol", "change_date"]), keep_rank=600)
    r = pit.rank
    assert r.iloc[124].isna().all()                          # < 126 sessions of history: nobody ranked
    assert r["DEAD"].iloc[130] == 1                          # most liquid while it traded -> in the universe
    assert np.isnan(r["DEAD"].iloc[170])                     # after it stops trading it leaves the ranking
    elig = pu.eligibility(pit, 1, 2, 0)
    assert elig["DEAD"].iloc[150] and not elig["DEAD"].iloc[170]
    assert pit.panel["mom_126_21"]["DEAD"].iloc[155] < 0     # its crash is visible to momentum


def test_legacy_parser_on_real_sample(tmp_path):
    raw = (b"SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,TOTALTRADES,ISIN,\n"
           b"CHOLAFIN,EQ,1480,1490,280,291.35,291,1471.2,100,29135,14-JUN-2019,10,INE121A01024,\n"
           b"SOMEGB,GB,1,1,1,1,1,1,1,1,14-JUN-2019,1,X,\n")
    df = mh.parse_legacy_bhavcopy(raw)
    assert list(df["symbol"]) == ["CHOLAFIN"] and df["prev_close"].iloc[0] == 1471.2   # unadjusted, as observed


@pytest.mark.parametrize("t,splits,raw_mean,expected", [
    (2.5, (1, 1, 0), 0.3, "survives"), (2.5, (1, 1, 1), -0.1, "weakened"), (1.5, (1, 1, 1), 0.3, "weakened"),
    (2.5, (1, 0, 0), 0.3, "weakened"),
])
def test_survival_verdict(t, splits, raw_mean, expected):
    from mint.backtest.pit_runner import verdict
    ex = {"all": {"mean_excess_pct": 0.5, "t_stat": t}}
    for s, pos in zip(("train", "validation", "test"), splits):
        ex[s] = {"mean_excess_pct": 0.4 if pos else -0.4}
    assert verdict({"excess_vs_ew": ex}, {"excess_vs_ew": {"all": {"mean_excess_pct": raw_mean}}}) == expected
    assert verdict({"excess_vs_ew": {"all": {"mean_excess_pct": -0.2, "t_stat": 3}}},
                   {"excess_vs_ew": {"all": {"mean_excess_pct": 0.1}}}) == "fails"


def test_pit_runner_end_to_end_on_synthetic_market(db, monkeypatch):
    from mint.backtest import pit_runner
    from mint.storage.db import connect
    monkeypatch.setattr(pit_runner, "UNIVERSES", {"PIT_ex100": (6, 60), "U500": (1, 60)})
    rng = np.random.default_rng(5)
    frames = []
    for i in range(60):
        n = 700 if i % 10 else 420                         # every 10th stock stops trading early (delisting)
        closes = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.02, n)))
        frames.append(eod_rows(f"S{i:02d}", list(closes), start="2018-01-01", tv=1e8 * (1 + i)))
    eod = pd.concat(frames)
    with connect() as con:
        con.register("_e", eod)
        con.execute("INSERT INTO market_eod BY NAME SELECT * FROM _e")
    run = pit_runner.run_pit(echo=None)
    assert set(run["results"]) == {"PIT_ex100", "U500"}
    s1 = run["results"]["PIT_ex100"]["S1_momentum"]
    assert set(s1) == {"primary", "raw"} and s1["primary"]["excess_vs_ew"]["all"]["n"] > 5
    assert run["verdicts"]["S1_momentum"]["PIT_ex100"] in ("survives", "weakened", "fails")
    assert run["S2_S3_status"]["status"] == "pending data"      # no filings in this DB


def test_legacy_parser_two_digit_year():
    raw = (b"SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,TOTALTRADES,ISIN,\n"
           b"ABC,EQ,1,1,1,1,1,1,1,1,13-Jul-20,1,X,\n")
    assert str(mh.parse_legacy_bhavcopy(raw)["date"].iloc[0]) == "2020-07-13"


def test_register_pit_universe_keeps_existing_names(db, monkeypatch):
    from datetime import datetime, timezone
    from mint.backtest import pit_runner
    from mint.core.models import Instrument, Provenance
    from mint.storage import repo
    from mint.storage.db import connect
    monkeypatch.setattr(pit_runner, "UNIVERSES", {"PIT_ex100": (2, 10), "U500": (1, 10)})
    eod = pd.concat([eod_rows(f"S{i}", [100.0] * 200, tv=1e8 * (10 - i)) for i in range(5)])
    with connect() as con:
        con.register("_e", eod)
        con.execute("INSERT INTO market_eod BY NAME SELECT * FROM _e")
        repo.upsert_instruments(con, [Instrument(instrument_id="NSE:S1", exchange="NSE", symbol="S1", name="Real Name",
                                                 industry="Banks")], Provenance(source="t", retrieved_at=datetime.now(timezone.utc)))
    out = pit_runner.register_pit_universe(echo=None)
    assert out["symbols_ever_in_PIT_ex100"] == 4 and out["new_instruments"] == 3      # S0 is rank 1 (excluded)
    with connect(read_only=True) as con:
        assert repo.instrument(con, "NSE:S1").name == "Real Name"
        assert len(repo.instruments(con, pit_runner.PIT_INDEX)) == 4
