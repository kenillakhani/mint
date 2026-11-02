from datetime import date, datetime, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import synth
from mint.core.models import Instrument, Provenance
from mint.storage import repo
from mint.storage.db import connect


@pytest.fixture()
def client(db, cfg, monkeypatch):
    from mint.graph import store as graph
    from mint.pipeline.analyze import analyze_instrument, finalize
    from mint.web import universe
    monkeypatch.setenv("MINT_LIVE", "0")  # no background pollers in tests; endpoints fall back to stored data
    universe.clear_cache()
    prov = Provenance(source="yahoo", retrieved_at=datetime.now(timezone.utc))
    i = Instrument(instrument_id="NSE:RAILCO", exchange="NSE", symbol="RAILCO", name="Rail Co", industry="Capital Goods")
    bars = synth.uptrend_breakout()
    with connect() as con:
        repo.upsert_instruments(con, [i], prov, index_name=cfg["universe"]["index"])
        graph.seed_from_instruments(con, [i], prov)
        repo.upsert_bars(con, i.instrument_id, bars, "split_adjusted", prov)
        a = finalize([analyze_instrument(i, bars, None, synth.healthy_company(), synth.pd.DataFrame(), {"market_cap": 1e4}, cfg)], cfg)[0]
        repo.save_analysis(con, i.instrument_id, a["as_of"], a["status"], a["score"]["total"], a)
    from mint.web.app import app
    with TestClient(app) as c:
        yield c
    universe.clear_cache()


@pytest.mark.parametrize("path", [
    "/", "/ideas", "/screener", "/news", "/graph", "/graph/NSE:RAILCO", "/c/RAILCO", "/watchlist", "/api/ideas",
    "/api/universe", "/api/market", "/api/quotes", "/api/company/RAILCO", "/api/bars/RAILCO", "/api/news", "/api/search?q=rail",
    "/api/graph/NSE:RAILCO", "/api/graph/industry:capital-goods", "/api/graph/NSE:RAILCO/impact", "/api/status",
    "/lab/screen", "/lab/backtests", "/lab/hypotheses", "/lab/portfolio", "/lab/paper", "/lab/health"])
def test_pages_and_api_respond(client, path):
    r = client.get(path)
    assert r.status_code == 200, r.text[:500]


def test_universe_row_shape(client):
    rows = client.get("/api/universe").json()["rows"]
    r = next(x for x in rows if x["symbol"] == "RAILCO")
    assert r["coverage"] == "full" and r["industry"] == "Capital Goods" and r["ltp"] > 0
    for k in ("chg", "r1m", "mcap", "pe", "roe", "rsi", "trend", "links", "tags"):
        assert k in r


def test_company_api_and_unknown_symbol(client):
    c = client.get("/api/company/RAILCO").json()
    assert c["name"] == "Rail Co" and c["coverage"] == "full" and c["analysis"]["plan"] is not None
    assert client.get("/api/company/NOPE").status_code == 404


def test_segment_shares_use_one_filing(client):
    t = datetime(2026, 10, 30, tzinfo=timezone.utc)
    with connect() as con:
        con.executemany("INSERT INTO filed_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            ("c1", "NSE:RAILCO", date(2026, 9, 30), "consolidated", "Rail", 60.0, None, t),
            ("c1", "NSE:RAILCO", date(2026, 9, 30), "consolidated", "Metro", 40.0, None, t),
            ("s1", "NSE:RAILCO", date(2026, 9, 30), "standalone", "Rail", 50.0, None, t)])
    segs = client.get("/api/company/RAILCO").json()["segments"]
    assert [(s["segment"], round(s["share"], 1)) for s in segs] == [("Rail", 60.0), ("Metro", 40.0)]


def test_stored_news_fallback_shape(client):
    with connect() as con:
        con.execute("INSERT INTO announcements (ann_id, instrument_id, symbol, company, subject, body, category, materiality, "
                    "disseminated_at, source, retrieved_at, origin) VALUES ('nse:1', 'NSE:RAILCO', 'RAILCO', 'Rail Co', "
                    "'Order win', 'Bagged a metro order', 'order_win', 'high', ?, 'nse_announcements', ?, 'live')",
                    [datetime(2026, 10, 30, 10, tzinfo=timezone.utc), datetime.now(timezone.utc)])
    items = client.get("/api/news", params={"symbols": "RAILCO"}).json()["items"]
    assert items[0]["kind"] == "filing" and items[0]["symbols"] == ["RAILCO"] and "Order win" in items[0]["title"]
    assert client.get("/api/news", params={"kinds": "news"}).json()["items"] == []


def test_old_routes_redirect(client):
    assert client.get("/screen", follow_redirects=False).headers["location"] == "/lab/screen"
    assert client.get("/hypotheses", follow_redirects=False).status_code == 308


def test_sparse_and_flagged_rows_survive(client):
    """Real NIFTY 500 data includes stocks with no price data (no technicals) and stocks with data flags."""
    with connect() as con:
        repo.save_analysis(con, "NSE:NOPRICE", "2026-10-30", "incomplete", None,
                           {"instrument_id": "NSE:NOPRICE", "symbol": "NOPRICE", "name": "No Price", "industry": "X",
                            "status": "incomplete", "data_flags": ["no price data"], "as_of": None})
        repo.save_analysis(con, "NSE:FLAGGED", "2026-10-30", "no_setup", 50.0,
                           {"instrument_id": "NSE:FLAGGED", "symbol": "FLAGGED", "name": "Flagged", "industry": "X",
                            "status": "no_setup", "as_of": "2026-10-30", "price": {"close": 10.0},
                            "data_flags": ["price discontinuity 2026-04-30 (-65%): possible unadjusted corporate action"],
                            "technicals": {"mom_126_21": 0.5, "adv20_value": 1e9}, "score": {"total": 50.0},
                            "fundamentals": {"momentum": {}},
                            "screen": {"eligible": True, "mom_rank": 1, "mom_n": 1, "rev_rank": None, "rev_n": 0,
                                       "combo_pct": None, "P1_MOM10": True, "P2_GROW20": False, "P3_COMBO10": False}})
    from mint.web import universe
    universe.clear_cache()
    rows = {r["symbol"]: r for r in client.get("/api/universe").json()["rows"]}
    assert rows["NOPRICE"]["ltp"] is None and rows["FLAGGED"]["notes"] == 1 and "P1" in rows["FLAGGED"]["tags"]
    assert client.get("/api/company/NOPRICE").json()["notes"] == ["no price data"]
    r = client.get("/lab/screen")
    assert r.status_code == 200 and "check prices" in r.text and "FLAGGED" in r.text


def test_health_page_with_null_run_message(client):
    with connect() as con:
        repo.start_run(con, "r-null", "ingest", "test")   # message stays NULL
    assert client.get("/lab/health").status_code == 200


# ---------------------------------------------------------------- full-market price statistics
def _eod(con, symbol, closes, start="2026-01-01"):
    dates = pd.bdate_range(start, periods=len(closes))
    con.executemany("INSERT INTO market_eod (date, symbol, isin, open, high, low, close, prev_close, volume, traded_value, trades) "
                    "VALUES (?, ?, NULL, ?, ?, ?, ?, NULL, 1000, 1e6, 10)",
                    [(d.date(), symbol, c, c, c, c) for d, c in zip(dates, closes)])
    return dates


def test_market_stats_adjust_splits_and_never_span_breaks(db):
    from mint.web.universe import market_stats
    with connect() as con:
        dates = _eod(con, "SPLITCO", [100.0] * 30 + [50.0] * 30)      # 1:2 split with a parsed corporate action
        con.execute("INSERT INTO nse_corporate_actions VALUES ('SPLITCO', NULL, ?, 'Split 2:1', 'split', 2.0)", [dates[30].date()])
        _eod(con, "BREAKCO", [100.0] * 30 + [30.0] * 30)              # same jump, no action: a data break
        st = market_stats(con)[0].set_index("symbol")
    assert st.loc["SPLITCO", "r1m"] == pytest.approx(0.0) and st.loc["SPLITCO", "high52"] == pytest.approx(50.0)
    assert pd.isna(st.loc["BREAKCO", "r3m"]) and st.loc["BREAKCO", "r1w"] == pytest.approx(0.0)
    assert st.loc["BREAKCO", "high52"] == pytest.approx(30.0)


@pytest.mark.live
def test_live_every_page_renders_on_the_real_database():
    """Fixture DBs are tidy; the real one has sparse rows, NULLs and flags. Run with `pytest -m live`."""
    from mint.config import db_path
    from mint.web.app import app
    if not db_path().exists():
        pytest.skip("no local database")
    c = TestClient(app)
    rows = c.get("/api/universe").json()["rows"]
    pages = ["/", "/api/market", "/api/news", "/lab/screen", "/lab/portfolio", "/lab/hypotheses", "/lab/backtests", "/lab/health"]
    pages += [f"/api/company/{r['symbol']}" for r in rows if r["coverage"] == "full"]
    pages += [f"/api/graph/NSE:{r['symbol']}" for r in rows if r["links"]]
    bad = [(u, r.status_code) for u in pages if (r := c.get(u)).status_code != 200]
    assert not bad, bad[:20]


# ---------------------------------------------------------------- live provider checks (opt-in: pytest -m live)
@pytest.mark.live
def test_live_nse_index_constituents():
    from mint.data.providers.nse import NseProvider
    insts, prov = NseProvider().index_constituents("NIFTY 50")
    assert len(insts) == 50 and prov.source_ref.startswith("https://nsearchives")


@pytest.mark.live
def test_live_yahoo_history():
    from mint.data.providers.yahoo import YahooProvider
    i = Instrument(instrument_id="NSE:TCS", exchange="NSE", symbol="TCS", name="TCS", provider_symbols={"yahoo": "TCS.NS"})
    ph = YahooProvider().daily_history(i, "3mo")
    assert len(ph.bars) > 40 and ph.adjustment == "split_adjusted"


@pytest.mark.live
def test_live_claude_cli_structured_output(db):
    from mint.ai.claude_cli import ClaudeCLIProvider
    from mint.ai.service import run_task
    with connect() as con:
        out, meta = run_task(con, "event_impact", {"event_text": "The government doubled the budget for railway signalling "
                             "upgrades.", "source": "test", "industries": "- Capital Goods\n- Metals & Mining"},
                             provider=ClaudeCLIProvider(model="sonnet"), use_cache=False)
    assert out["industries"] and meta["cost_usd"] is not None
