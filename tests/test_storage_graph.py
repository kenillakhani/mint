from datetime import datetime, timezone

from mint.core.models import DataOrigin, Instrument, Provenance
from mint.graph import store as graph
from mint.storage import repo
from mint.storage.db import connect, init_db
from synth import bars_from_closes

PROV = Provenance(source="test", retrieved_at=datetime(2026, 10, 29, tzinfo=timezone.utc), origin=DataOrigin.FIXTURE)


def _inst(sym, industry):
    return Instrument(instrument_id=f"NSE:{sym}", exchange="NSE", symbol=sym, name=sym.title(), industry=industry,
                      provider_symbols={"yahoo": f"{sym}.NS"})


def test_schema_is_idempotent(db):
    init_db(db)
    init_db(db)


def test_upserts_are_idempotent_and_history_replaced(db):
    with connect() as con:
        repo.upsert_instruments(con, [_inst("AAA", "Capital Goods")], PROV, index_name="TEST")
        repo.upsert_instruments(con, [_inst("AAA", "Capital Goods")], PROV, index_name="TEST")
        assert len(repo.instruments(con, "TEST")) == 1
        b = bars_from_closes([1, 2, 3, 4])
        repo.upsert_bars(con, "NSE:AAA", b, "split_adjusted", PROV)
        repo.upsert_bars(con, "NSE:AAA", b.iloc[2:].assign(close=[30.0, 40.0]), "split_adjusted", PROV)
        got = repo.bars(con, "NSE:AAA", "test")
        assert got["close"].tolist() == [1, 2, 30, 40]
        assert con.execute("SELECT DISTINCT origin FROM price_bars").fetchall() == [("fixture",)]


def test_append_mode_keeps_other_sessions(db):
    with connect() as con:
        b = bars_from_closes([1, 2, 3])
        for i in range(3):
            repo.upsert_bars(con, "NSE:AAA", b.iloc[[2 - i]], "unadjusted", PROV, replace_history=False)
        assert len(repo.bars(con, "NSE:AAA", "test")) == 3


def test_analysis_snapshots_latest_per_instrument(db):
    with connect() as con:
        repo.save_analysis(con, "NSE:AAA", "2026-10-28", "no_setup", 10.0, {"symbol": "AAA", "v": 1})
        repo.save_analysis(con, "NSE:AAA", "2026-10-29", "qualifying", 60.0, {"symbol": "AAA", "v": 2})
        latest = repo.latest_analyses(con)
        assert len(latest) == 1 and latest[0]["payload"]["v"] == 2
        assert len(repo.analysis_history(con, "NSE:AAA")) == 2  # history kept: why was it flagged, and when


def _seed_chain(con):
    graph.seed_from_instruments(con, [_inst("RAILCO", "Capital Goods"), _inst("STEELCO", "Metals & Mining")], PROV)
    graph.upsert_entity(con, "event:x", "event", "Railway capex")
    graph.upsert_entity(con, "segment:rolling-stock", "segment", "Rolling stock")
    rel = graph.Relationship
    graph.add_relationship(con, rel(src_id="event:x", dst_id="segment:rolling-stock", rel_type="affects",
                                    impact_direction="positive", status="hypothesis", confidence=0.8, created_by="ai:test"))
    graph.add_relationship(con, rel(src_id="segment:rolling-stock", dst_id="industry:capital-goods", rel_type="part_of",
                                    impact_direction="positive", status="speculative", confidence=0.5, created_by="ai:test"))
    graph.add_relationship(con, rel(src_id="event:x", dst_id="industry:metals-mining", rel_type="affects",
                                    impact_direction="negative", status="hypothesis", confidence=0.6, created_by="ai:test"))
    # cycle that traversal must not loop on
    graph.add_relationship(con, rel(src_id="industry:capital-goods", dst_id="segment:rolling-stock", rel_type="x",
                                    status="speculative", confidence=0.5, created_by="ai:test"))


def test_seed_creates_verified_industry_edges(db):
    with connect() as con:
        n = graph.seed_from_instruments(con, [_inst("AAA", "Capital Goods")], PROV)
        e = graph.edges(con, "NSE:AAA")
        assert n == 1 and e.iloc[0]["status"] == "verified" and e.iloc[0]["created_by"] == "rule:nse_index_industry"


def test_traversal_path_confidence_status_and_direction(db):
    with connect() as con:
        _seed_chain(con)
        exposed = {x["company_id"]: x for x in graph.exposed_companies(con, ["event:x"])}
    rail, steel = exposed["NSE:RAILCO"], exposed["NSE:STEELCO"]
    assert rail["path_confidence"] == 0.8 * 0.5 * 1.0 and rail["weakest_status"] == "speculative" and rail["depth"] == 3
    assert rail["net_direction"] == "positive"
    assert steel["net_direction"] == "negative" and steel["weakest_status"] == "hypothesis"


def test_traversal_respects_min_status(db):
    with connect() as con:
        _seed_chain(con)
        ids = {x["company_id"] for x in graph.exposed_companies(con, ["event:x"], min_status="hypothesis")}
    assert ids == {"NSE:STEELCO"}  # speculative edges excluded


def test_relationship_reupsert_preserves_created_at(db):
    with connect() as con:
        r = graph.Relationship(src_id="a", dst_id="b", rel_type="supplies", created_by="human", confidence=0.4)
        graph.add_relationship(con, r)
        first = con.execute("SELECT created_at FROM relationships").fetchone()[0]
        graph.add_relationship(con, r.model_copy(update={"confidence": 0.9}))
        row = con.execute("SELECT created_at, confidence, count(*) OVER () FROM relationships").fetchone()
        assert row[0] == first and row[1] == 0.9 and row[2] == 1
