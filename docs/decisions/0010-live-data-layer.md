# 0010: Live data layer (LiveHub, separate live store)

**Status:** accepted, 2026-11-01

## Context
The user wants a terminal feel: every exchange filing and market headline as it happens, plus intraday prices for
the whole market. Until now, news was a 120-day batch of NSE filings ingested on demand, and prices were EOD only.

Constraints:
- DuckDB allows one read-write process per file. The main database is written by long ingest jobs, so pollers
  running every 20–90 s inside the web server must not take its write lock.
- NSE's live JSON endpoints are undocumented, and the old `/api/equity-stockIndices` now answers 404. The
  Next.js site uses `/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol=<index>`.
- No NSE endpoint gives live quotes for every listed equity. The broadest one is the index `NIFTY TOTAL MKT`
  (about 750 stocks). `market-data-pre-open?key=ALL` covers about 2,100 symbols, but only as a 09:08 snapshot.
- News sites publish RSS. Article bodies are copyrighted, and the user's use is personal.

## Decision
- **Separate store:** `data/live.duckdb` (env `MINT_LIVE_DB`), owned by one process-wide connection
  (`LiveStore.shared()`). Every operation takes a lock and uses its own cursor. It holds only snapshots: `quotes` and
  `indices` (replaced on each poll) and `news_items` (append-only, deduplicated on `news_id`). The main database is
  read only briefly: to seed 30 days of filings on first start, and to build the tagger.
- **LiveHub:** one daemon thread per poller (filings 30 s, news 90 s, quotes and indices 20 s during market hours
  and 10 min otherwise). Each poller has exponential backoff, capped at 10 min. A failure is recorded in
  `status()` and never propagates. New items are broadcast to `queue.Queue` subscribers; the web server turns
  them into server-sent events. Trading holidays are inferred from the market status that the quotes payload
  carries. There is no holiday calendar.
- **Sources:**
  - NSE market-wide announcements: the latest 20 per poll, and a dated window after a gap or an overflow.
  - `getIndicesData` for the indices in `live.quote_indices` (default `NIFTY TOTAL MKT`).
  - `/api/allIndices`.
  - 14 pinned RSS feeds, verified 2026-11-01 (docs/data-sources.md).
  - Everything goes through `PoliteClient`: NSE at ≥ 2 s between requests, RSS at ≥ 1 s, and each feed has its
    own minimum interval.
- **News content:** headline, the feed's own summary (capped at 500 characters), link and time. Article bodies are
  never fetched.
- **Ticker tagging is deterministic** (`live/tagging.py`) and favours precision:
  - Whole-token names, longest match first.
  - Matched words must be capitalised.
  - Generic and group short names are dropped ("Tata", "State Bank").
  - English-word names need a market-context word nearby.
  - Bare symbols must be in caps and off a deny-list.
  - Blocker phrases tag nothing ("Reserve Bank of India").
  - Brand aliases come from the graph's `entities.attrs.aliases`. Official names take precedence over aliases,
    which take precedence over derived short names.
- **Securities master:** `securities` in the main DB, loaded from NSE `EQUITY_L.csv` with `mint ingest-master`.
  It covers every listed equity (about 2,600) and is the name source for tagging.

## Consequences
- Only one process can own the live store: run the hub inside `mint serve` or `mint live`, not both. A second
  opener gets a clear error.
- Live quotes cover about 750 of about 2,350 EQ-series stocks. The rest get EOD prices only (bhavcopy). Adding
  `NIFTY SME EMERGE` adds about 540 SME stocks for one more request per cycle.
- If NSE starts requiring cookies, the provider primes a session from a public page and retries once. If NSE
  changes endpoints again, only `providers/nse.py` and `normalize.nse_index_quotes` change.
- Tagging recall is about 50% of headlines: many headlines are macro or global news with no company. Misses come
  from brand names with no alias (IndiGo → INDIGO) and from generic two-word names ("Indian Oil").
- Live rows are labelled `origin='live'` and carry `source` and `retrieved_at`. They are not point-in-time
  research data and must not feed backtests.
