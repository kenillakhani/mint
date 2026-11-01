"""LiveHub: background pollers for exchange filings, news headlines, intraday quotes and indices.

Each poller runs on its own daemon thread with its own interval; a failing poller logs, backs off exponentially and
never stops the others. New data lands in the live store (data/live.duckdb) and is broadcast to subscribers
(queue.Queue per subscriber) as JSON-serialisable event dicts:

    {"type": "news", "items": [NewsItem, ...]}            only items not seen before (filings and headlines)
    {"type": "quotes", "as_of": iso, "count": n}
    {"type": "indices", "as_of": iso, "count": n}
    {"type": "status", "pollers": {name: {...}}}         after every poll

Intervals (config `live.intervals_seconds`): filings 30 s, news 90 s, quotes and indices 20 s during NSE market
hours (09:15-15:30 IST, Mon-Fri) and 10 min otherwise. A trading holiday is detected from the market status that
NSE returns with each quotes poll. Decision support only: nothing here places orders.
"""

from __future__ import annotations

import logging
import queue
import threading
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

import pandas as pd

from mint.config import load_config
from mint.live.store import LiveStore
from mint.live.tagging import Tagger, enrich

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
OPEN_T, CLOSE_T = dtime(9, 15), dtime(15, 30)
DEFAULT_INTERVALS = {"filings": 30, "news": 90, "quotes_open": 20, "quotes_closed": 600, "indices_open": 20,
                     "indices_closed": 600, "backoff_max": 600, "tagger_refresh": 6 * 3600}
POLLERS = ("filings", "news", "quotes", "indices")


def market_open(now: datetime) -> bool:
    """NSE normal market hours by the clock (no holiday calendar; holidays come from NSE's market status)."""
    t = now.astimezone(IST)
    return t.weekday() < 5 and OPEN_T <= t.time() < CLOSE_T


def seconds_to_next_open(now: datetime) -> float:
    t = now.astimezone(IST)
    d = t.date()
    for _ in range(8):
        cand = datetime.combine(d, OPEN_T, tzinfo=IST)
        if cand > t and cand.weekday() < 5:
            return (cand - t).total_seconds()
        d += timedelta(days=1)
    return 86400.0


def _iso(v) -> str | None:
    if v is None or (isinstance(v, float) and v != v):
        return None
    if isinstance(v, pd.Timestamp):
        v = v.to_pydatetime()
    return v.isoformat() if isinstance(v, (datetime, date)) else str(v)


def _clean(v):
    """NaN/NaT -> None (pandas rows from DuckDB reads)."""
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def filing_items(ann: pd.DataFrame, retrieved_at: datetime, origin: str = "live", source: str = "nse") -> list[dict]:
    """normalize.ANNOUNCEMENT_COLUMNS frame (or `announcements` rows) -> NewsItem dicts. news_id = ann_id."""
    out = []
    for r in ann.to_dict("records"):
        r = {k: _clean(v) for k, v in r.items()}
        subject = (r.get("subject") or "").strip() or "Announcement"
        company = (r.get("company") or "").strip()
        body = (r.get("body") or "").strip()
        out.append({
            "news_id": r["ann_id"], "kind": "filing", "source": source, "source_label": "NSE filing",
            "title": f"{company}: {subject}" if company else subject,
            "summary": (body[:1000] + " …") if len(body) > 1000 else (body or None),
            "url": r.get("attachment_url"), "published_at": _iso(r.get("disseminated_at")),
            "retrieved_at": _iso(r.get("retrieved_at") or retrieved_at), "origin": r.get("origin") or origin,
            "category": r.get("category"), "materiality": r.get("materiality"),
            "symbols": [r["symbol"]] if r.get("symbol") else [], "industry": r.get("industry"),
        })
    return out


class LiveHub:
    def __init__(self, store: LiveStore | None = None, providers: dict | None = None, intervals: dict | None = None,
                 *, tagger: Tagger | None = None, clock: Callable[[], datetime] | None = None,
                 main_db: Path | None | bool = None, quote_indices: list[str] | None = None,
                 seed_days: int | None = None):
        """providers: {"nse": LiveMarketProvider, "news": HeadlineProvider}. None -> the real NSE and RSS providers.
        A dict runs only the pollers whose provider is present ("nse" -> filings, quotes, indices; "news" -> news).
        main_db: path of the main DB for seeding filings and building the tagger; False disables both."""
        cfg = load_config().get("live") or {}
        self._store = store
        self._providers = providers
        self.intervals = {**DEFAULT_INTERVALS, **(cfg.get("intervals_seconds") or {}), **(intervals or {})}
        self.quote_indices = quote_indices or cfg.get("quote_indices") or ["NIFTY TOTAL MKT"]
        self.seed_days = seed_days if seed_days is not None else int(cfg.get("seed_days", 30))
        self.disabled_feeds = cfg.get("disabled_feeds") or []
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.main_db = main_db
        self._tagger = tagger
        self._tagger_fixed = tagger is not None
        self._tagger_built_at: datetime | None = None
        self._subs: list[queue.Queue] = []
        self._subs_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._seeded = False
        self._market_status: str | None = None
        self._holiday: date | None = None
        self._filings_last_ok: datetime | None = None
        self._state = {p: {"interval": None, "last_ok": None, "last_error": None, "last_error_at": None,
                           "items": 0, "new": 0, "failures": 0, "enabled": False} for p in POLLERS}

    # ------------------------------------------------------------ wiring
    @property
    def store(self) -> LiveStore:
        if self._store is None:
            self._store = LiveStore.shared()
        return self._store

    @property
    def providers(self) -> dict:
        if self._providers is None:
            from mint.data.providers.news import NewsProvider
            from mint.data.providers.nse import NseProvider
            self._providers = {"nse": NseProvider(), "news": NewsProvider(disabled=self.disabled_feeds)}
        return self._providers

    def _enabled(self, name: str) -> bool:
        return ("news" if name == "news" else "nse") in self.providers

    @property
    def tagger(self) -> Tagger | None:
        if self._tagger_fixed or self.main_db is False:
            return self._tagger
        now = self.clock()
        if self._tagger_built_at is None or (now - self._tagger_built_at).total_seconds() > (
                self.intervals["tagger_refresh"] if self._tagger is not None else 600):
            self._tagger_built_at = now
            try:
                self._tagger = Tagger.from_main_db(self.main_db or None)
            except Exception as e:  # noqa: BLE001 - main DB locked or missing: keep the old tagger, retry later
                log.warning("tagger build failed (%s); headlines stay untagged until the next attempt", e)
        return self._tagger

    # ------------------------------------------------------------ pub/sub
    def subscribe(self, maxsize: int = 1000) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=maxsize)
        with self._subs_lock:
            self._subs.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._subs_lock:
            if q in self._subs:
                self._subs.remove(q)

    def _broadcast(self, event: dict) -> None:
        with self._subs_lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:   # slow consumer: drop its oldest event rather than block the poller
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except (queue.Empty, queue.Full):
                    pass

    # ------------------------------------------------------------ seeding
    def seed_from_main_db(self) -> int:
        """Copy the last `seed_days` of exchange announcements from the main DB (read-only, short connection) so
        the feed is never empty on first start. Runs once, and only while the live store holds no filings."""
        if self._seeded or self.main_db is False:
            return 0
        self._seeded = True
        if self.store.counts()["filings"] > 0:
            return 0
        from mint.storage.db import connect
        try:
            with connect(read_only=True, path=self.main_db or None) as con:
                df = con.execute("SELECT * FROM announcements WHERE disseminated_at >= ? ORDER BY disseminated_at",
                                 [self.clock() - timedelta(days=self.seed_days)]).df()
        except Exception as e:  # noqa: BLE001
            log.warning("seed from main DB skipped: %s", e)
            return 0
        new = self.store.upsert_news(enrich(it, self._tagger) for it in filing_items(df, self.clock()))
        return len(new)

    # ------------------------------------------------------------ pollers
    def _poll_filings(self, force_window: bool = False) -> dict:
        nse = self.providers["nse"]
        now = self.clock()
        gap = self._filings_last_ok is None or (now - self._filings_last_ok).total_seconds() > 600
        if gap or force_window:
            today = now.astimezone(IST).date()
            df, prov = nse.latest_announcements(today - timedelta(days=1), today)
        else:
            df, prov = nse.latest_announcements()
        items = [enrich(it, self._tagger) for it in filing_items(df, prov.retrieved_at, prov.origin.value)]
        new = self.store.upsert_news(items)
        if not gap and not force_window and len(items) >= 20 and len(new) == len(items):
            return self._poll_filings(force_window=True)   # the latest-20 window overflowed: backfill the day
        self._filings_last_ok = now
        if new:
            self._broadcast({"type": "news", "items": new})
        return {"items": len(items), "new": len(new)}

    def _poll_news(self, due_only: bool = True) -> dict:
        items, feeds = self.providers["news"].fetch_all(due_only=due_only)
        tagger = self.tagger
        new = self.store.upsert_news(enrich(it, tagger) for it in items)
        if new:
            self._broadcast({"type": "news", "items": new})
        fetched = [f for f in feeds.values() if not f.get("skipped")]
        if fetched and not any(f.get("ok") for f in fetched):
            raise RuntimeError("every news feed failed: " + "; ".join(
                f"{k}: {v.get('error')}" for k, v in feeds.items() if not v.get("skipped"))[:500])
        return {"items": len(items), "new": len(new), "feeds": feeds}

    def _poll_quotes(self) -> dict:
        nse = self.providers["nse"]
        rows: dict[str, dict] = {}
        errors = []
        for idx in self.quote_indices:
            try:
                quotes, meta, prov = nse.live_index(idx)
            except Exception as e:  # noqa: BLE001 - one index failing keeps the others
                errors.append(f"{idx}: {e}")
                continue
            self._observe_market_status(meta.get("market_status"))
            for q in quotes:
                rows.setdefault(q["symbol"], {**q, "source": prov.source, "retrieved_at": prov.retrieved_at,
                                              "origin": prov.origin.value})
        if not rows:
            raise RuntimeError("no quotes: " + "; ".join(errors))
        n = self.store.upsert_quotes(list(rows.values()))
        as_of = max((r["as_of"] for r in rows.values() if r.get("as_of")), default=None)
        self._broadcast({"type": "quotes", "as_of": _iso(as_of), "count": n})
        return {"items": n, "new": n, **({"errors": errors} if errors else {})}

    def _poll_indices(self) -> dict:
        rows, prov = self.providers["nse"].all_indices()
        for r in rows:
            r.update(source=prov.source, retrieved_at=prov.retrieved_at, origin=prov.origin.value)
        n = self.store.upsert_indices(rows)
        as_of = max((r["as_of"] for r in rows if r.get("as_of")), default=None)
        self._broadcast({"type": "indices", "as_of": _iso(as_of), "count": n})
        return {"items": n, "new": n}

    def _observe_market_status(self, status: str | None) -> None:
        if not status:
            return
        self._market_status = status
        now = self.clock().astimezone(IST)
        if "open" in status.lower():
            self._holiday = None
        elif market_open(now) and now.time() >= dtime(9, 30):   # closed well inside hours: a trading holiday
            self._holiday = now.date()

    def is_market_open(self) -> bool:
        now = self.clock()
        return market_open(now) and self._holiday != now.astimezone(IST).date()

    def interval(self, name: str) -> float:
        """Base interval for a poller right now (before failure backoff)."""
        if name in ("quotes", "indices"):
            return float(self.intervals[f"{name}_{'open' if self.is_market_open() else 'closed'}"])
        return float(self.intervals[name])

    def _next_delay(self, name: str) -> float:
        base = self.interval(name)
        fails = self._state[name]["failures"]
        delay = base if fails == 0 else min(base * (2 ** fails), float(self.intervals["backoff_max"]))
        if name in ("quotes", "indices") and not self.is_market_open():
            delay = min(delay, seconds_to_next_open(self.clock()) + 1)   # wake up for the open bell
        return max(delay, 1.0)

    def _run(self, name: str, **kw) -> dict:
        st = self._state[name]
        st["enabled"] = True
        fn = getattr(self, f"_poll_{name}")
        try:
            res = fn(**kw)
        except Exception as e:  # noqa: BLE001 - isolation: a poller failure is recorded, never raised
            log.warning("live poller %s failed: %s", name, e, exc_info=log.isEnabledFor(logging.DEBUG))
            st.update(failures=st["failures"] + 1, last_error=f"{type(e).__name__}: {e}"[:500],
                      last_error_at=_iso(self.clock()))
            res = {"ok": False, "error": st["last_error"]}
        else:
            st.update(failures=0, last_ok=_iso(self.clock()), items=res.get("items", 0), new=res.get("new", 0))
            if "feeds" in res:
                st["feeds"] = res["feeds"]
            res = {"ok": True, **res}
        st["interval"] = self.interval(name)
        self._broadcast({"type": "status", "pollers": self._pollers_status()})
        return res

    def poll_once(self) -> dict[str, dict]:
        """Every enabled poller once, synchronously (CLI, tests). News ignores per-feed intervals."""
        self.seed_from_main_db()
        out = {}
        for name in POLLERS:
            if self._enabled(name):
                out[name] = self._run(name, **({"due_only": False} if name == "news" else {}))
        return out

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._threads:
            return
        self._stop.clear()
        try:
            self.seed_from_main_db()
        except Exception as e:  # noqa: BLE001
            log.warning("live seed failed: %s", e)
        for name in POLLERS:
            if not self._enabled(name):
                continue
            t = threading.Thread(target=self._loop, args=(name,), name=f"live-{name}", daemon=True)
            t.start()
            self._threads.append(t)

    def _loop(self, name: str) -> None:
        while not self._stop.is_set():
            self._run(name)
            self._stop.wait(self._next_delay(name))

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout)
        self._threads = []

    @property
    def running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    # ------------------------------------------------------------ read API
    def news(self, limit: int = 200, before=None, q: str | None = None, sources: list[str] | None = None,
             kinds: list[str] | None = None, symbols: list[str] | None = None, categories: list[str] | None = None,
             materiality: str | list[str] | None = None) -> list[dict]:
        return self.store.news(limit=limit, before=before, q=q, sources=sources, kinds=kinds, symbols=symbols,
                               categories=categories, materiality=materiality)

    def quotes(self) -> dict[str, dict]:
        return self.store.quotes()

    def indices(self) -> list[dict]:
        return self.store.indices()

    def source_counts(self) -> list[dict]:
        return self.store.source_counts()

    def _pollers_status(self) -> dict:
        return {k: dict(v) for k, v in self._state.items() if v["enabled"] or self._providers and self._enabled(k)}

    def status(self) -> dict:
        return {"running": self.running, "market_open": self.is_market_open(), "market_status": self._market_status,
                "quote_indices": list(self.quote_indices), "pollers": self._pollers_status(),
                "counts": self.store.counts(), "as_of": _iso(self.clock())}
