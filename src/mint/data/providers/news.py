"""News headlines from publishers' public RSS feeds.

Only headline, summary (as published in the feed), link and published time are kept: no article bodies are fetched.
Feeds were verified live on 2026-11-01 (docs/data-sources.md lists them and the ones rejected). Personal, local use;
nothing is redistributed. Each feed is fetched at most once per its own minimum interval, through a polite client
(>= 1 s between requests), and a failing feed never stops the others.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from mint.core.models import DataOrigin
from mint.data import normalize
from mint.data.http import PoliteClient


@dataclass(frozen=True)
class Feed:
    feed_id: str            # unique per feed URL
    source: str             # publisher id; news_id namespace (dedups one publisher's overlapping feeds)
    label: str              # display name
    url: str
    min_interval_s: int = 90
    category: str | None = None   # default category for every item (e.g. regulator feeds)


# Pinned 2026-11-01 after a live check (all HTTP 200, parseable, items dated within the last 3 days).
FEEDS: tuple[Feed, ...] = (
    Feed("et_markets", "et", "Economic Times", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
    Feed("et_stocks", "et", "Economic Times",
         "https://economictimes.indiatimes.com/markets/stocks/news/rssfeeds/2146842.cms"),
    Feed("et_economy", "et", "Economic Times",
         "https://economictimes.indiatimes.com/news/economy/rssfeeds/1373380680.cms", 300),
    Feed("mint_markets", "livemint", "LiveMint", "https://www.livemint.com/rss/markets"),
    Feed("mint_companies", "livemint", "LiveMint", "https://www.livemint.com/rss/companies"),
    Feed("bs_markets", "bs", "Business Standard", "https://www.business-standard.com/rss/markets-106.rss"),
    Feed("bs_companies", "bs", "Business Standard", "https://www.business-standard.com/rss/companies-101.rss"),
    Feed("cnbctv18_market", "cnbctv18", "CNBC-TV18", "https://www.cnbctv18.com/commonfeeds/v1/cne/rss/market.xml"),
    Feed("cnbctv18_business", "cnbctv18", "CNBC-TV18",
         "https://www.cnbctv18.com/commonfeeds/v1/cne/rss/business.xml", 180),
    Feed("ndtvprofit", "ndtvprofit", "NDTV Profit", "https://feeds.feedburner.com/ndtvprofit-latest"),
    Feed("hbl_markets", "hbl", "BusinessLine", "https://www.thehindubusinessline.com/markets/feeder/default.rss"),
    Feed("hbl_companies", "hbl", "BusinessLine", "https://www.thehindubusinessline.com/companies/feeder/default.rss"),
    Feed("rbi_press", "rbi", "RBI press release", "https://rbi.org.in/pressreleases_rss.xml", 600, "macro_policy"),
    Feed("sebi", "sebi", "SEBI", "https://www.sebi.gov.in/sebirss.xml", 600, "regulatory_or_legal"),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def items_from_feed(feed: Feed, content: bytes, retrieved_at: datetime,
                    origin: DataOrigin = DataOrigin.LIVE) -> list[dict]:
    """Feed bytes -> NewsItem dicts (untagged: symbols empty, category from the feed default only)."""
    out = []
    for r in normalize.rss_items(content):
        out.append({
            "news_id": normalize.news_id(feed.source, r["guid"], r["link"], r["title"]), "kind": "news",
            "source": feed.source, "source_label": feed.label, "title": r["title"], "summary": r["summary"],
            "url": r["link"], "published_at": r["published_at"], "retrieved_at": retrieved_at,
            "origin": origin.value, "category": feed.category, "materiality": None, "symbols": [], "industry": None,
        })
    return out


class NewsProvider:
    name = "news_rss"

    def __init__(self, feeds: tuple[Feed, ...] | list[Feed] | None = None, client: PoliteClient | None = None,
                 disabled: list[str] | None = None):
        self.feeds = [f for f in (feeds or FEEDS) if f.feed_id not in set(disabled or [])]
        self.client = client or PoliteClient(min_interval=1.0, timeout=20.0, retries=1)
        self._last_fetch: dict[str, float] = {}
        self._lock = threading.Lock()

    def fetch_feed(self, feed: Feed) -> list[dict]:
        content = self.client.get(feed.url, headers={"Accept": "application/rss+xml, application/xml, text/xml"})
        return items_from_feed(feed, content, _now())

    def fetch_all(self, due_only: bool = False) -> tuple[list[dict], dict[str, dict]]:
        """Fetch every feed (or only those past their own min interval). Returns (items, per-feed status).
        Per-feed status: {ok: bool, items: int, error: str|None, skipped: bool}."""
        items, status = [], {}
        for f in self.feeds:
            with self._lock:
                last = self._last_fetch.get(f.feed_id)
                if due_only and last is not None and time.monotonic() - last < f.min_interval_s - 5:
                    status[f.feed_id] = {"ok": None, "items": 0, "error": None, "skipped": True}
                    continue
                self._last_fetch[f.feed_id] = time.monotonic()
            try:
                got = self.fetch_feed(f)
            except Exception as e:  # noqa: BLE001 - one bad feed must not stop the rest
                status[f.feed_id] = {"ok": False, "items": 0, "error": f"{type(e).__name__}: {e}"[:300],
                                     "skipped": False}
                continue
            items.extend(got)
            status[f.feed_id] = {"ok": True, "items": len(got), "error": None, "skipped": False}
        return items, status
