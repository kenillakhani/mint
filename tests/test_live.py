"""Live data layer: normalisers on saved real responses, ticker tagging precision traps, live store, LiveHub."""

import json
import queue
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from conftest import FIXTURES
from mint.core.models import DataOrigin, Provenance
from mint.data import normalize
from mint.data.providers.news import FEEDS, Feed, NewsProvider, items_from_feed
from mint.live.hub import LiveHub, market_open, seconds_to_next_open
from mint.live.store import LiveStore
from mint.live.tagging import Tagger, classify_news, enrich, name_keys

IST = ZoneInfo("Asia/Kolkata")


def _load(name):
    return json.loads((FIXTURES / name).read_text())


# ---------------------------------------------------------------- normalisers (real responses saved 2026-11-01)
def test_equity_master_csv():
    df = normalize.nse_equity_list((FIXTURES / "nse_equity_list_sample.csv").read_bytes())
    assert list(df.columns) == normalize.SECURITY_COLUMNS
    r = df.set_index("symbol").loc["M&M"]
    assert r["name"] == "Mahindra & Mahindra Limited" and r["series"] == "EQ" and r["isin"] == "INE101A01026"
    assert str(r["listing_date"]) == "1996-01-03" and r["face_value"] == 5
    assert set(df["series"]) >= {"EQ", "BE"} and df["symbol"].is_unique


def test_securities_upsert_idempotent(db):
    from mint.storage import repo
    from mint.storage.db import connect
    df = normalize.nse_equity_list((FIXTURES / "nse_equity_list_sample.csv").read_bytes())
    prov = Provenance(source="nse_equity_master", retrieved_at=datetime.now(timezone.utc), origin=DataOrigin.FIXTURE)
    with connect() as con:
        repo.upsert_securities(con, df, prov)
        repo.upsert_securities(con, df, prov)
        n, origins = con.execute("SELECT count(*), list(DISTINCT origin) FROM securities").fetchone()
    assert n == len(df) and origins == ["fixture"]


def test_live_index_quotes():
    quotes, meta = normalize.nse_index_quotes(_load("nse_live_index_total_mkt_sample.json"))
    assert len(quotes) == 15 and all(q["series"] for q in quotes)       # the index's own row is dropped
    q = next(q for q in quotes if q["symbol"] == "SAGILITY")
    assert (q["ltp"], q["prev_close"], q["pct_change"], q["volume"]) == (42.08, 44.66, -5.46, 773318689.0)
    assert q["as_of"] == datetime(2026, 10, 30, 16, 0, 28, tzinfo=IST)
    assert meta["index_name"] == "NIFTY TOTAL MARKET" and meta["market_status"] == "Closed"
    assert (meta["advances"], meta["declines"], meta["unchanged"]) == (146, 603, 2)


def test_live_index_bad_payload_raises():
    with pytest.raises(ValueError):
        normalize.nse_index_quotes({"data": {"data": "nope"}})
    assert normalize.nse_index_quotes({"data": {}})[0] == []


def test_all_indices():
    rows = normalize.nse_all_indices(_load("nse_all_indices_sample.json"))
    n50 = next(r for r in rows if r["name"] == "NIFTY 50")
    assert n50["last"] == 23053.1 and n50["change"] == 116.35 and (n50["advances"], n50["declines"]) == (29, 21)
    assert n50["as_of"] == datetime(2026, 10, 30, 15, 30, tzinfo=IST)
    assert any(r["category"] == "SECTORAL INDICES" for r in rows)
    assert len({r["name"] for r in rows}) == len(rows)


def test_num_parsing_never_invents_zero():
    assert normalize._num("-") is None and normalize._num("") is None and normalize._num(None) is None
    assert normalize._num("1,234.5") == 1234.5 and normalize._num(float("nan")) is None


def test_market_status():
    st = normalize.nse_market_status(_load("nse_market_status.json"))
    cm = next(s for s in st if s["market"] == "Capital Market")
    assert cm["status"] == "Close" and cm["trade_date"].startswith("30-Oct-2026")


def test_latest_announcements_normalise():
    df = normalize.nse_announcements(_load("nse_announcements_latest.json"))
    assert len(df) == 20 and df["ann_id"].str.startswith("nse:").all()
    assert df["disseminated_at"].notna().all()


def test_rss_feeds_parse():
    et = normalize.rss_items((FIXTURES / "rss_et_markets_sample.xml").read_bytes())
    assert len(et) == 6 and et[0]["published_at"] == datetime(2026, 11, 1, 17, 16, 33, tzinfo=IST)
    assert all(x["link"].startswith("https://economictimes.indiatimes.com/") for x in et)
    assert all("<" not in (x["summary"] or "") for x in et)          # HTML stripped
    rbi = normalize.rss_items((FIXTURES / "rss_rbi_press_sample.xml").read_bytes())
    assert rbi[0]["published_at"] == datetime(2026, 10, 30, 18, 40, tzinfo=IST)   # zone-less -> IST
    assert len(rbi[1]["summary"]) <= 502                                # summary capped, not the article body
    sebi = normalize.rss_items((FIXTURES / "rss_sebi_sample.xml").read_bytes())
    assert sebi[0]["published_at"].date().isoformat() == "2026-10-30"  # "30 Oct, 2026 +0530"


def test_rss_atom_and_hostile_xml():
    atom = (b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Hello &amp; bye</title>'
            b'<link href="https://x.test/a?utm_source=rss&amp;id=3"/><updated>2026-11-01T10:00:00Z</updated>'
            b'<id>tag:1</id></entry></feed>')
    it = normalize.rss_items(atom)[0]
    assert it["title"] == "Hello & bye" and it["link"] == "https://x.test/a?id=3"
    assert it["published_at"] == datetime(2026, 11, 1, 10, tzinfo=timezone.utc)
    bomb = b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><rss><item><title>&b;</title></item></rss>'
    with pytest.raises(Exception):
        normalize.rss_items(bomb)


def test_news_ids_dedup_across_a_publishers_feeds():
    content = (FIXTURES / "rss_et_markets_sample.xml").read_bytes()
    now = datetime.now(timezone.utc)
    a = items_from_feed(FEEDS[0], content, now)
    b = items_from_feed(Feed("et_other", "et", "Economic Times", "https://x"), content, now)
    assert [x["news_id"] for x in a] == [x["news_id"] for x in b] and a[0]["news_id"].startswith("et:")
    assert a[0]["origin"] == "live" and a[0]["kind"] == "news"


def test_news_provider_isolates_feed_failures():
    class Client:
        def get(self, url, **kw):
            if "bad" in url:
                raise RuntimeError("boom")
            return (FIXTURES / "rss_livemint_markets_sample.xml").read_bytes()
    feeds = [Feed("good", "g", "Good", "https://good.test/rss"), Feed("bad", "b", "Bad", "https://bad.test/rss")]
    p = NewsProvider(feeds=feeds, client=Client())
    items, st = p.fetch_all()
    assert len(items) == 4 and st["good"]["ok"] and st["bad"]["ok"] is False and "boom" in st["bad"]["error"]
    _, st2 = p.fetch_all(due_only=True)          # inside each feed's minimum interval: skipped
    assert st2["good"]["skipped"] and st2["bad"]["skipped"]


# ---------------------------------------------------------------- tagging
COMPANIES = [
    ("INDIANB", "Indian Bank"), ("TITAN", "Titan Company Limited"), ("RELIANCE", "Reliance Industries Limited"),
    ("RPOWER", "Reliance Power Limited"), ("BANKINDIA", "Bank of India"), ("CENTRALBK", "Central Bank of India"),
    ("SBIN", "State Bank of India"), ("INFY", "Infosys Limited"), ("LT", "Larsen & Toubro Limited"),
    ("M&M", "Mahindra & Mahindra Limited"), ("TATASTEEL", "Tata Steel Limited"), ("TATAPOWER", "Tata Power Company Limited"),
    ("TATATECH", "Tata Technologies Limited"), ("DOLLAR", "Dollar Industries Limited"), ("BSE", "BSE Limited"),
    ("ITC", "ITC Limited"), ("PERSISTENT", "Persistent Systems Limited"), ("EMUDHRA", "eMudhra Limited"),
    ("GICRE", "General Insurance Corporation of India"), ("POWERGRID", "Power Grid Corporation of India Limited"),
    ("DIXON", "Dixon Technologies (India) Limited"), ("NTPC", "NTPC Limited"),
    ("FOCUS", "Focus Lighting and Fixtures Limited"),
]
UNIVERSE = {"INDIANB", "TITAN", "RELIANCE", "INFY", "LT", "M&M", "TATASTEEL", "ITC", "PERSISTENT", "POWERGRID",
            "DIXON", "NTPC", "SBIN", "BSE"}


@pytest.fixture(scope="module")
def tagger():
    return Tagger.build(COMPANIES, aliases={"RELIANCE": ["Jio", "Reliance Jio"], "NTPC": ["Retail Banking"]},
                        universe=UNIVERSE, industries={"TITAN": "Consumer Durables", "INFY": "IT"})


@pytest.mark.parametrize("text,expected", [
    ("Indian Bank Q2 profit rises 20%", ["INDIANB"]),
    ("Indian bank stocks rally as credit growth picks up", []),        # lower-case: generic phrase, not the bank
    ("India's GDP grows 7%", []),
    ("Bank shares fall; Bank Nifty down 1%", []),                       # "Bank" alone is never a company
    ("Titan shares jump after strong festive demand", ["TITAN"]),
    ("Reliance Power shares hit upper circuit", ["RPOWER"]),            # longest match beats "Reliance"
    ("Reliance Jio adds 5 million users", ["RELIANCE"]),
    ("Jio tariff hike lifts ARPU", ["RELIANCE"]),                       # alias
    ("Central Bank of India cuts lending rates", ["CENTRALBK"]),        # not BANKINDIA
    ("Reserve Bank of India keeps repo unchanged", []),                 # blocker: not BANKINDIA
    ("Tata Steel and Tata Power gain; Tata group stocks in focus", ["TATASTEEL", "TATAPOWER"]),
    ("Tata unveils new strategy", []),                                  # group name, not Tata Technologies
    ("Larsen & Toubro bags mega order; M&M rises", ["LT", "M&M"]),
    ("Dollar index rises; rupee weakens", []),                          # English-word name needs context
    ("Dollar Industries shares surge 10%", ["DOLLAR"]),
    ("Persistent selling drags Nifty", []),
    ("Persistent shares rise on deal win", ["PERSISTENT"]),
    ("Sensex on the BSE ends higher", []),                              # BSE is an exchange in prose
    ("ITC Q2 results today", ["ITC"]),
    ("NTPC, Infosys in focus", ["NTPC", "INFY"]),
    ("eMudhra taps KPMG for review", ["EMUDHRA"]),
    ("General Insurance Corporation of India Q2", ["GICRE"]),
    ("general insurance premiums rise in October", []),
    ("Power Grid Q2 results: profit up 8%", ["POWERGRID"]),
    ("Dixon Technologies faces margin pressure", ["DIXON"]),
    ("Retail banking growth slows", []),                                # generic alias ignored
    ("STATE BANK OF INDIA AND NTPC IN FOCUS", ["SBIN", "NTPC"]),         # shouting: names ok, bare symbols not
])
def test_tagging_precision_traps(tagger, text, expected):
    assert tagger.tag(text) == expected


def test_symbol_tokens_need_caps_and_deny_list(tagger):
    assert tagger.tag("ITC and NTPC lead gains") == ["ITC", "NTPC"]
    assert tagger.tag("itc and ntpc lead gains") == []
    assert tagger.tag("IPO market: BSE data shows") == []
    assert tagger.tag("FOCUS shares rise") == ["FOCUS"] and tagger.tag("STOCKS IN FOCUS TODAY") == []


def test_name_keys():
    assert name_keys("Dixon Technologies (India) Limited") == ("dixon technologies india", ["dixon technologies", "dixon"])
    assert name_keys("The New India Assurance Company Limited")[0] == "new india assurance company"
    assert name_keys("Larsen & Toubro Ltd.")[0] == "larsen and toubro"


def test_ambiguous_short_names_dropped():
    t = Tagger.build([("AAA", "Acme Industries Limited"), ("BBB", "Acme Enterprises Limited")], universe={"AAA", "BBB"})
    assert t.tag("Acme shares rise") == [] and t.tag("Acme Industries shares rise") == ["AAA"]


def test_official_name_beats_alias():
    t = Tagger.build([("TMCV", "Tata Motors Limited"), ("TMPV", "Tata Motors Passenger Vehicles Limited")],
                     aliases={"TMPV": ["Tata Motors"]})
    assert t.tag("Tata Motors Q2") == ["TMCV"] and t.tag("Tata Motors Passenger Vehicles Q2") == ["TMPV"]


@pytest.mark.parametrize("title,cat", [
    ("Zen Technologies Q2 results: Net profit rises 51%", "financial_results"),
    ("Jupiter Wagons bags ₹1,140 crore order from Railways", "order_win"),
    ("Nazara Tech invests ₹734 crore for acquisition of Bluetile", "acquisition_or_merger"),
    ("Akasa Air raises ₹450 crore as losses mount", "capital_raise"),
    ("Bonus share: record date this week", "corporate_action"),
    ("Nifty reclaims 23,000; IT stocks lead", None),
])
def test_classify_news(title, cat):
    assert classify_news(title)[0] == cat


def test_enrich_sets_symbols_category_industry(tagger):
    it = {"kind": "news", "title": "Titan Q2 results: net profit jumps 20%", "summary": None, "symbols": []}
    enrich(it, tagger)
    assert it["symbols"] == ["TITAN"] and it["category"] == "financial_results" and it["materiality"] == "high"
    assert it["industry"] == "Consumer Durables"
    gen = enrich({"kind": "news", "title": "Nifty ends flat", "summary": None, "symbols": []}, tagger)
    assert gen["symbols"] == [] and gen["category"] == "general" and gen["materiality"] == "low"


# ---------------------------------------------------------------- live store
def _news(i, **kw):
    base = {"news_id": f"et:{i}", "kind": "news", "source": "et", "source_label": "Economic Times",
            "title": f"Headline {i}", "summary": "s", "url": f"https://x.test/{i}",
            "published_at": datetime(2026, 11, 1, 10, i % 60, tzinfo=IST), "retrieved_at": datetime.now(timezone.utc),
            "origin": "fixture", "category": "general", "materiality": "low", "symbols": [], "industry": None}
    return {**base, **kw}


@pytest.fixture()
def store(tmp_path):
    st = LiveStore(tmp_path / "live.duckdb")
    yield st
    st.close()


def test_store_dedupes_and_returns_only_new(store):
    assert len(store.upsert_news([_news(1), _news(2)])) == 2
    new = store.upsert_news([_news(2, title="changed"), _news(3)])
    assert [n["news_id"] for n in new] == ["et:3"]
    assert store.news(q="changed") == []                       # existing ids are not overwritten
    json.dumps(store.news())                                   # JSON-serialisable
    assert store.news()[0]["published_at"].startswith("2026-11-01T10:03")


def test_store_filters(store):
    store.upsert_news([
        _news(1, symbols=["TITAN"], category="financial_results", materiality="high"),
        _news(2, kind="filing", source="nse", symbols=["INFY"], materiality="medium", title="Infosys: Outcome"),
        _news(3, source="livemint", title="Gold falls", materiality="low"),
        _news(4, published_at=None, title="no time"),
    ])
    assert [n["news_id"] for n in store.news(symbols=["titan"])] == ["et:1"]
    assert [n["news_id"] for n in store.news(kinds=["filing"])] == ["et:2"]
    assert [n["news_id"] for n in store.news(sources=["livemint"])] == ["et:3"]
    assert {n["news_id"] for n in store.news(materiality="medium")} == {"et:1", "et:2"}
    assert [n["news_id"] for n in store.news(categories=["financial_results"])] == ["et:1"]
    assert [n["news_id"] for n in store.news(q="gold")] == ["et:3"]
    assert store.source_counts()[0] == {"source": "et", "label": "Economic Times", "n": 2}
    page = store.news(limit=2)
    older = store.news(limit=10, before=page[-1]["published_at"] or page[-1]["retrieved_at"])
    assert not {n["news_id"] for n in page} & {n["news_id"] for n in older}


def test_store_quotes_and_indices_replace(store):
    q = {"symbol": "TITAN", "ltp": 3000.0, "as_of": datetime(2026, 10, 30, 15, 30, tzinfo=IST), "source": "t",
         "retrieved_at": datetime.now(timezone.utc), "origin": "fixture"}
    store.upsert_quotes([q])
    store.upsert_quotes([{**q, "ltp": 3010.0}])
    assert store.quotes()["TITAN"]["ltp"] == 3010.0 and len(store.quotes()) == 1
    store.upsert_indices([{"name": "NIFTY 50", "last": 1.0, "source": "t", "retrieved_at": datetime.now(timezone.utc),
                           "origin": "fixture"}])
    assert store.indices()[0]["name"] == "NIFTY 50"


def test_store_shared_is_one_per_path(tmp_path):
    p = tmp_path / "s.duckdb"
    a, b = LiveStore.shared(p), LiveStore.shared(p)
    assert a is b
    a.close()


def test_store_thread_safety(store):
    import threading
    def work(k):
        for i in range(20):
            store.upsert_news([_news(1000 * k + i)])
            store.news(limit=5)
    ts = [threading.Thread(target=work, args=(k,)) for k in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert store.counts()["news_items"] == 80


# ---------------------------------------------------------------- hub
def _prov(src):
    return Provenance(source=src, retrieved_at=datetime.now(timezone.utc), origin=DataOrigin.FIXTURE)


class FakeNse:
    name = "fake_nse"

    def __init__(self):
        self.ann = _load("nse_announcements_latest.json")
        self.fail = set()
        self.calls = []

    def latest_announcements(self, start=None, end=None):
        self.calls.append(("ann", start, end))
        if "filings" in self.fail:
            raise RuntimeError("nse down")
        return normalize.nse_announcements(self.ann), _prov("nse_announcements")

    def live_index(self, index_name):
        if "quotes" in self.fail:
            raise RuntimeError("quotes down")
        q, m = normalize.nse_index_quotes(_load("nse_live_index_total_mkt_sample.json"))
        return q, m, _prov("nse_live_index")

    def all_indices(self):
        return normalize.nse_all_indices(_load("nse_all_indices_sample.json")), _prov("nse_all_indices")


class FakeNews:
    name = "fake_news"

    def __init__(self):
        self.content = (FIXTURES / "rss_livemint_markets_sample.xml").read_bytes()
        self.fail = False

    def fetch_all(self, due_only=False):
        if self.fail:
            return [], {"mint": {"ok": False, "items": 0, "error": "down", "skipped": False}}
        feed = Feed("mint_markets", "livemint", "LiveMint", "https://x")
        items = items_from_feed(feed, self.content, datetime.now(timezone.utc), DataOrigin.FIXTURE)
        return items, {"mint_markets": {"ok": True, "items": len(items), "error": None, "skipped": False}}


SUNDAY = datetime(2026, 11, 1, 12, 0, tzinfo=IST)


def _hub(store, clock=lambda: SUNDAY, **kw):
    t = Tagger.build([("ITC", "ITC Limited"), ("EMAMILTD", "Emami Limited"), ("DABUR", "Dabur India Limited")],
                     universe={"ITC", "EMAMILTD", "DABUR"})
    return LiveHub(store=store, providers={"nse": FakeNse(), "news": FakeNews()}, tagger=t, clock=clock,
                   main_db=False, **kw)


def test_hub_poll_once_and_broadcasts_only_new(store):
    hub = _hub(store)
    q = hub.subscribe()
    res = hub.poll_once()
    assert all(r["ok"] for r in res.values()), res
    assert res["filings"]["new"] == 20 and res["news"]["new"] == 4 and res["quotes"]["items"] == 15
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    kinds = [e["type"] for e in events]
    assert kinds.count("news") == 2 and "quotes" in kinds and "indices" in kinds and "status" in kinds
    news_ev = [e for e in events if e["type"] == "news"]
    assert sum(len(e["items"]) for e in news_ev) == 24
    json.dumps(events)
    tagged = {i["title"][:20]: i["symbols"] for e in news_ev for i in e["items"] if i["kind"] == "news"}
    assert any("ITC" in s for s in tagged.values())
    # second cycle: nothing new -> no news events
    hub.poll_once()
    later = []
    while not q.empty():
        later.append(q.get_nowait())
    assert not [e for e in later if e["type"] == "news"]
    qe = next(e for e in later if e["type"] == "quotes")
    assert qe["count"] == 15 and qe["as_of"].startswith("2026-10-30T16:00")
    assert hub.quotes()["SAGILITY"]["origin"] == "fixture"
    assert hub.news(kinds=["filing"], limit=500)[0]["source_label"] == "NSE filing"
    hub.unsubscribe(q)


def test_hub_filings_window_on_first_poll_then_latest(store):
    hub = _hub(store)
    nse = hub.providers["nse"]
    hub.poll_once()
    hub.poll_once()
    assert nse.calls[0][1] is not None and nse.calls[1][1] is None     # first: dated backfill; then latest 20


def test_hub_poller_failure_isolated(store):
    hub = _hub(store)
    hub.providers["nse"].fail = {"filings", "quotes"}
    hub.providers["news"].fail = True
    res = hub.poll_once()
    assert not res["filings"]["ok"] and not res["quotes"]["ok"] and not res["news"]["ok"] and res["indices"]["ok"]
    st = hub.status()["pollers"]
    assert st["filings"]["failures"] == 1 and "nse down" in st["filings"]["last_error"]
    assert st["indices"]["last_ok"] and st["indices"]["items"] == 10
    assert hub._next_delay("filings") == 60                         # backoff doubles
    hub.poll_once()
    assert hub._next_delay("filings") == 120
    hub.providers["nse"].fail = set()
    hub.poll_once()
    assert hub.status()["pollers"]["filings"]["failures"] == 0 and hub._next_delay("filings") == 30


def test_market_hours_interval_switch(store):
    now = {"t": datetime(2026, 10, 30, 10, 0, tzinfo=IST)}             # Friday, in session
    hub = _hub(store, clock=lambda: now["t"])
    assert hub.is_market_open() and hub.interval("quotes") == 20 and hub.interval("indices") == 20
    now["t"] = datetime(2026, 10, 30, 15, 45, tzinfo=IST)                # after close
    assert not hub.is_market_open() and hub.interval("quotes") == 600
    now["t"] = SUNDAY
    assert hub.interval("quotes") == 600 and hub.interval("filings") == 30
    now["t"] = datetime(2026, 11, 2, 9, 10, tzinfo=IST)                  # Monday 5 min before the bell
    assert hub._next_delay("quotes") == 301                              # wakes for the open, not 10 min later
    now["t"] = datetime(2026, 11, 2, 11, 0, tzinfo=IST)                  # in hours but NSE says closed: holiday
    hub._observe_market_status("Closed")
    assert not hub.is_market_open() and hub.interval("quotes") == 600
    hub._observe_market_status("Open")
    assert hub.is_market_open()


def test_market_clock_helpers():
    assert market_open(datetime(2026, 10, 30, 9, 15, tzinfo=IST))
    assert not market_open(datetime(2026, 10, 30, 15, 30, tzinfo=IST))
    assert not market_open(datetime(2026, 10, 31, 11, 0, tzinfo=IST))   # Saturday
    assert seconds_to_next_open(datetime(2026, 10, 31, 9, 15, tzinfo=IST)) == 2 * 86400


def test_hub_start_stop_threads(store):
    hub = _hub(store, intervals={"filings": 3600, "news": 3600, "quotes_closed": 3600, "indices_closed": 3600})
    q = hub.subscribe()
    hub.start()
    seen = set()
    deadline = datetime.now().timestamp() + 10
    while len(seen & {"news", "quotes", "indices"}) < 3 and datetime.now().timestamp() < deadline:
        try:
            seen.add(q.get(timeout=1)["type"])
        except queue.Empty:
            pass
    assert hub.running
    hub.stop()
    assert not hub.running and {"news", "quotes", "indices"} <= seen


def test_hub_seeds_from_main_db(db, tmp_path):
    from mint.storage import repo
    from mint.storage.db import connect
    ann = normalize.nse_announcements(_load("nse_announcements_latest.json"))
    with connect() as con:
        repo.upsert_announcements(con, None, ann, _prov("nse_announcements"))
    st = LiveStore(tmp_path / "seed.duckdb")
    hub = LiveHub(store=st, providers={}, main_db=db, clock=lambda: SUNDAY, tagger=Tagger())
    assert hub.seed_from_main_db() == 20
    items = hub.news(limit=50)
    assert len(items) == 20 and all(i["kind"] == "filing" and i["origin"] == "fixture" for i in items)
    assert hub.seed_from_main_db() == 0                                  # once only
    # live filings with the same NSE id dedupe against the seed
    assert st.upsert_news(_filings_again(ann)) == []
    st.close()


def _filings_again(ann):
    from mint.live.hub import filing_items
    return filing_items(ann, datetime.now(timezone.utc), "fixture")


def test_hub_queue_overflow_drops_oldest(store):
    hub = _hub(store)
    q = hub.subscribe(maxsize=2)
    for i in range(5):
        hub._broadcast({"type": "status", "i": i})
    assert [q.get_nowait()["i"] for _ in range(2)] == [3, 4]
