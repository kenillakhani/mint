"""Live store: a separate DuckDB file (data/live.duckdb, env MINT_LIVE_DB) for high-frequency writes.

Kept apart from data/mint.duckdb so that the web server's background pollers never contend for the main database's
single-writer lock. One long-lived connection per process (LiveStore.shared()), thread-safe: every operation takes a
lock and runs on its own cursor. Only one process can open the file read-write: run the hub inside `mint serve` or
`mint live`, not both at once.

Rows are snapshots, not history: quotes and indices are replaced on each poll; news items are append-only and
deduplicated on news_id ('<source>:<id>'; NSE filings use the exchange announcement id, as in `announcements`).
"""

from __future__ import annotations

import os
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable

import duckdb

from mint.config import DATA_DIR, load_config

SCHEMA = """
CREATE TABLE IF NOT EXISTS news_items (
    news_id       VARCHAR PRIMARY KEY,
    kind          VARCHAR NOT NULL,          -- filing | news
    source        VARCHAR NOT NULL,          -- publisher / exchange id (nse, et, livemint, ...)
    source_label  VARCHAR,
    title         VARCHAR NOT NULL,
    summary       VARCHAR,
    url           VARCHAR,
    published_at  TIMESTAMPTZ,               -- exchange dissemination time for filings, feed pubDate for news
    retrieved_at  TIMESTAMPTZ NOT NULL,
    origin        VARCHAR NOT NULL,          -- live | fixture
    category      VARCHAR,
    materiality   VARCHAR,                   -- high | medium | low | routine
    symbols       VARCHAR[],
    industry      VARCHAR
);
CREATE INDEX IF NOT EXISTS news_items_published ON news_items (published_at);
CREATE TABLE IF NOT EXISTS quotes (
    symbol        VARCHAR PRIMARY KEY,
    name          VARCHAR,
    series        VARCHAR,
    ltp           DOUBLE,
    change        DOUBLE,
    pct_change    DOUBLE,
    open          DOUBLE,
    high          DOUBLE,
    low           DOUBLE,
    prev_close    DOUBLE,
    volume        DOUBLE,
    traded_value  DOUBLE,                    -- INR
    year_high     DOUBLE,
    year_low      DOUBLE,
    as_of         TIMESTAMPTZ,               -- exchange timestamp of the row
    source        VARCHAR NOT NULL,
    retrieved_at  TIMESTAMPTZ NOT NULL,
    origin        VARCHAR NOT NULL
);
CREATE TABLE IF NOT EXISTS indices (
    name          VARCHAR PRIMARY KEY,
    category      VARCHAR,                   -- NSE grouping (BROAD MARKET INDICES, SECTORAL INDICES, ...)
    last          DOUBLE,
    change        DOUBLE,
    pct_change    DOUBLE,
    open          DOUBLE,
    high          DOUBLE,
    low           DOUBLE,
    prev_close    DOUBLE,
    advances      INTEGER,
    declines      INTEGER,
    unchanged     INTEGER,
    year_high     DOUBLE,
    year_low      DOUBLE,
    as_of         TIMESTAMPTZ,
    source        VARCHAR NOT NULL,
    retrieved_at  TIMESTAMPTZ NOT NULL,
    origin        VARCHAR NOT NULL
);
"""

NEWS_COLUMNS = ["news_id", "kind", "source", "source_label", "title", "summary", "url", "published_at",
                "retrieved_at", "origin", "category", "materiality", "symbols", "industry"]
QUOTE_COLUMNS = ["symbol", "name", "series", "ltp", "change", "pct_change", "open", "high", "low", "prev_close",
                 "volume", "traded_value", "year_high", "year_low", "as_of", "source", "retrieved_at", "origin"]
INDEX_COLUMNS = ["name", "category", "last", "change", "pct_change", "open", "high", "low", "prev_close", "advances",
                 "declines", "unchanged", "year_high", "year_low", "as_of", "source", "retrieved_at", "origin"]
_MAT_RANK = {"high": 0, "medium": 1, "low": 2, "routine": 3}


def live_db_path() -> Path:
    env = os.environ.get("MINT_LIVE_DB")
    if env:
        return Path(env)
    cfg = (load_config().get("live") or {}).get("db")
    return Path(cfg) if cfg else DATA_DIR / "live.duckdb"


def _iso(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def _row_dict(cols: list[str], row: tuple) -> dict:
    d = {c: _iso(v) for c, v in zip(cols, row)}
    if "symbols" in d:
        d["symbols"] = list(d["symbols"] or [])
    return d


def _ts(v) -> datetime | None:
    """ISO string / datetime / None -> aware datetime (naive treated as UTC)."""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        v = datetime.fromisoformat(v.replace("Z", "+00:00"))
    if isinstance(v, datetime) and v.tzinfo is None:
        v = v.replace(tzinfo=timezone.utc)
    return v


class LiveStore:
    _shared: dict[str, "LiveStore"] = {}
    _shared_lock = threading.Lock()

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else live_db_path()
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        try:
            self._con = duckdb.connect(str(self.path))
        except duckdb.IOException as e:
            raise RuntimeError(f"live store {self.path} is held by another process (a running `mint serve` or "
                               f"`mint live`?). Stop it, or point MINT_LIVE_DB elsewhere. ({e})") from e
        self._con.execute("SET TimeZone = 'Asia/Kolkata'")   # ISO strings carry +05:30
        self._con.execute(SCHEMA)

    @classmethod
    def shared(cls, path: Path | str | None = None) -> "LiveStore":
        """The process-wide store for a path (one connection per process)."""
        key = str(Path(path) if path else live_db_path())
        with cls._shared_lock:
            st = cls._shared.get(key)
            if st is None or st._con is None:
                st = cls._shared[key] = cls(key)
            return st

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None
        with self._shared_lock:
            for k, v in list(self._shared.items()):
                if v is self:
                    del self._shared[k]

    def _cur(self) -> duckdb.DuckDBPyConnection:
        if self._con is None:
            raise RuntimeError("LiveStore is closed")
        return self._con.cursor()

    # ------------------------------------------------------------ writes
    def upsert_news(self, items: Iterable[dict]) -> list[dict]:
        """Insert items whose news_id is new; existing ids are left untouched. Returns the new items (as stored,
        JSON-serialisable), newest first."""
        items = {it["news_id"]: it for it in items if it.get("news_id") and it.get("title")}
        if not items:
            return []
        with self._lock:
            cur = self._cur()
            try:
                ids = list(items)
                existing = {r[0] for r in cur.execute("SELECT news_id FROM news_items WHERE list_contains(?, news_id)",
                                                      [ids]).fetchall()}
                fresh = [items[i] for i in ids if i not in existing]
                if not fresh:
                    return []
                rows = [[it.get("news_id"), it.get("kind") or "news", it.get("source") or "unknown",
                         it.get("source_label"), it.get("title"), it.get("summary"), it.get("url"),
                         _ts(it.get("published_at")), _ts(it.get("retrieved_at")) or datetime.now(timezone.utc),
                         it.get("origin") or "live", it.get("category"), it.get("materiality"),
                         list(it.get("symbols") or []), it.get("industry")] for it in fresh]
                cur.executemany(f"INSERT OR IGNORE INTO news_items ({', '.join(NEWS_COLUMNS)}) VALUES "
                                f"({', '.join('?' * len(NEWS_COLUMNS))})", rows)
                got = cur.execute(f"SELECT {', '.join(NEWS_COLUMNS)} FROM news_items WHERE list_contains(?, news_id) "
                                  "ORDER BY coalesce(published_at, retrieved_at) DESC",
                                  [[it["news_id"] for it in fresh]]).fetchall()
            finally:
                cur.close()
        return [_row_dict(NEWS_COLUMNS, r) for r in got]

    def _replace(self, table: str, cols: list[str], key: str, rows: list[dict]) -> int:
        if not rows:
            return 0
        vals = [[(_ts(r.get(c)) if c in ("as_of", "retrieved_at") else r.get(c)) for c in cols] for r in rows]
        with self._lock:
            cur = self._cur()
            try:
                cur.executemany(f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) VALUES "
                                f"({', '.join('?' * len(cols))})", vals)
            finally:
                cur.close()
        return len(rows)

    def upsert_quotes(self, rows: list[dict]) -> int:
        return self._replace("quotes", QUOTE_COLUMNS, "symbol", rows)

    def upsert_indices(self, rows: list[dict]) -> int:
        return self._replace("indices", INDEX_COLUMNS, "name", rows)

    # ------------------------------------------------------------ reads
    def _select(self, sql: str, params: list | None = None) -> list[tuple]:
        with self._lock:
            cur = self._cur()
            try:
                return cur.execute(sql, params or []).fetchall()
            finally:
                cur.close()

    def news(self, limit: int = 200, before=None, q: str | None = None, sources: list[str] | None = None,
             kinds: list[str] | None = None, symbols: list[str] | None = None, categories: list[str] | None = None,
             materiality: str | list[str] | None = None) -> list[dict]:
        """Newest first by coalesce(published_at, retrieved_at). `before` (ISO string or datetime) pages backwards.
        `materiality` as a string means "at least this material" (e.g. 'medium' -> high + medium); a list is exact."""
        where, params = [], []
        if before:
            where.append("coalesce(published_at, retrieved_at) < ?")
            params.append(_ts(before))
        if q:
            where.append("(title ILIKE ? OR summary ILIKE ?)")
            params += [f"%{q}%", f"%{q}%"]
        for col, vals in (("source", sources), ("kind", kinds), ("category", categories)):
            if vals:
                where.append(f"list_contains(?, {col})")
                params.append(list(vals))
        if symbols:
            where.append("list_has_any(symbols, ?)")
            params.append([s.upper() for s in symbols])
        if materiality:
            mats = ([m for m, r in _MAT_RANK.items() if r <= _MAT_RANK.get(materiality, 3)]
                    if isinstance(materiality, str) else list(materiality))
            where.append("list_contains(?, materiality)")
            params.append(mats)
        sql = (f"SELECT {', '.join(NEWS_COLUMNS)} FROM news_items" + (f" WHERE {' AND '.join(where)}" if where else "")
               + " ORDER BY coalesce(published_at, retrieved_at) DESC, news_id LIMIT ?")
        params.append(int(limit))
        return [_row_dict(NEWS_COLUMNS, r) for r in self._select(sql, params)]

    def quotes(self) -> dict[str, dict]:
        return {r[0]: _row_dict(QUOTE_COLUMNS, r)
                for r in self._select(f"SELECT {', '.join(QUOTE_COLUMNS)} FROM quotes ORDER BY symbol")}

    def indices(self) -> list[dict]:
        return [_row_dict(INDEX_COLUMNS, r)
                for r in self._select(f"SELECT {', '.join(INDEX_COLUMNS)} FROM indices ORDER BY category, name")]

    def source_counts(self) -> list[dict]:
        """[{source, label, n}] over all stored news items, most first (for source filter chips)."""
        rows = self._select("SELECT source, any_value(source_label), count(*) AS n FROM news_items GROUP BY source "
                            "ORDER BY n DESC, source")
        return [{"source": s, "label": lbl or s, "n": n} for s, lbl, n in rows]

    def counts(self) -> dict[str, int]:
        out = {}
        for t in ("news_items", "quotes", "indices"):
            out[t] = self._select(f"SELECT count(*) FROM {t}")[0][0]
        out["filings"] = self._select("SELECT count(*) FROM news_items WHERE kind = 'filing'")[0][0]
        return out
