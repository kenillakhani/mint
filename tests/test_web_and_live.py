from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

import synth
from mint.core.models import Instrument, Provenance
from mint.storage import repo
from mint.storage.db import connect


@pytest.fixture()
def client(db, cfg):
    from mint.graph import store as graph
    from mint.pipeline.analyze import analyze_instrument, finalize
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
    return TestClient(app)


@pytest.mark.parametrize("path", ["/", "/opportunities", "/c/RAILCO", "/news", "/graph", "/graph?entity=industry:capital-goods",
                                  "/discover", "/health", "/api/bars/RAILCO", "/api/analysis/RAILCO", "/api/opportunities"])
def test_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200, r.text[:500]


def test_company_page_shows_plan_and_rr(client):
    html = client.get("/c/RAILCO").text
    assert "Trade plan" in html and "R:R gross / net" in html and "measured move" in html


def test_command_bar_routes(client):
    assert client.get("/go?q=railco", follow_redirects=False).headers["location"] == "/c/RAILCO"
    assert client.get("/go?q=opp", follow_redirects=False).headers["location"] == "/opportunities"
    assert client.get("/c/NOPE").status_code == 404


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
    from mint.ai.service import run_task
    from mint.ai.claude_cli import ClaudeCLIProvider
    with connect() as con:
        out, meta = run_task(con, "event_impact", {"event_text": "The government doubled the budget for railway signalling "
                             "upgrades.", "source": "test", "industries": "- Capital Goods\n- Metals & Mining"},
                             provider=ClaudeCLIProvider(model="sonnet"), use_cache=False)
    assert out["industries"] and meta["cost_usd"] is not None


def test_segment_panel_uses_one_filing(client):
    from datetime import date, datetime, timezone
    from mint.storage.db import connect
    t = datetime(2026, 10, 30, tzinfo=timezone.utc)
    with connect() as con:
        con.executemany("INSERT INTO filed_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            ("c1", "NSE:RAILCO", date(2026, 9, 30), "consolidated", "Rail", 60.0, None, t),
            ("c1", "NSE:RAILCO", date(2026, 9, 30), "consolidated", "Metro", 40.0, None, t),
            ("s1", "NSE:RAILCO", date(2026, 9, 30), "standalone", "Rail", 50.0, None, t)])
    html = client.get("/c/RAILCO").text
    assert "60.0%" in html and "40.0%" in html and html.count(">Rail<") == 1
