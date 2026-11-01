# Data sources

Status as of 2026-11-01 (live sources added). Freshness and row counts are visible live on `/health` and via `mint health`.

## In use

| Source | Used for | Access | Freshness / history | Terms | Reliability notes |
|---|---|---|---|---|---|
| NSE archives: index constituent CSV (`nsearchives.nseindia.com/content/indices/ind_nifty100list.csv` etc.) | Universe, ISIN, NSE industry label | Static file, no auth | Current constituents only (no reconstitution history: snapshot it ourselves) | NSE owns the data; personal use | Reachable (HTTP 200). A fixture copy of NIFTY 50 is used when it is not reachable, and labelled `fixture` |
| NSE archives: UDiFF CM bhavcopy (`/content/cm/BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv.zip`) | Official **unadjusted** EOD OHLCV; cross-check of Yahoo closes; `PrvsClsgPric` for later corporate-action detection | Static file, cached (immutable) | Published the evening of T; UDiFF format since about Jul 2024 | NSE owns the data; personal use | 404 means a holiday or not yet published. Current run: Yahoo matched NSE on all 100 × 5 sessions |
| NSE API `/api/corporate-announcements?index=equities&symbol=X&from_date&to_date` | Exchange filings with dissemination time, PDF link, XBRL flag | JSON, browser UA + Referer, ≥ 2 s between calls | Real time; 120-day window ingested | Undocumented endpoint; `robots.txt` disallows `/api/` for crawlers | Works today without cookies; may start to need a cookie session. Failures degrade gracefully |
| NSE results filings: `/api/corporates-financial-results` (to Dec 2024) and `/api/integrated-filing-results` (2025+), plus XBRL on nsearchives | **Point-in-time quarterly P&L** (revenue, operating income, net income owners/total, EPS, finance costs, D&A, shares outstanding), segment revenue, consolidated/standalone basis | JSON API (≥ 2 s) and static XBRL (4 req/s shared across parallel workers, with a 403/429 circuit breaker, since 2026-11-01 by user decision; configurable `ingest.nse_archive_interval_seconds`; gzip-cached) | Dissemination-timestamped; XBRL from about 2017/18 | NSE owns the data; personal use | Primary source for quarterly P&L since iteration 4 (ADR 0008). Banks: net income and EPS only (parser v1). Balance sheet and cash flow not parsed yet |
| Yahoo Finance via `yfinance` 1.7 (`SYMBOL.NS`) | Split-adjusted daily history (2y), statements (quarterly and annual), earnings dates with EPS consensus, market cap | Unofficial API | EOD; statements have **gaps** (e.g. RELIANCE missing Sep-2025 quarter) | Personal, non-commercial use | Rate limits (HTTP 429) seen by others; we pause 0.4 s per call. Emits flat zero-volume placeholder bars on some NSE holidays (removed and logged). Does **not** adjust demergers (flagged). Statement basis (consolidated/standalone) not stated, so recorded as `unknown` |
| Yahoo `^NSEI` | NIFTY 50 benchmark for relative strength | as above | EOD | as above | |
| NSE archives: securities master `content/equities/EQUITY_L.csv` | `securities` table: every listed equity (≈2,620: EQ 2,357, BE 230, BZ 33) with name, series, ISIN, listing date, face value | Static file, no auth (`mint ingest-master`) | Current listings only | NSE owns the data; personal use | Verified 2026-11-01. Header names carry stray spaces (normaliser strips them) |

## Live sources (LiveHub, `data/live.duckdb`; ADR 0010)
Polled by `mint serve` (in-process) or `mint live`. Every row has `source`, `retrieved_at` and `origin='live'`.
These are snapshots for monitoring, **not** point-in-time research data.

| Source | Endpoint | Interval | Notes (verified 2026-11-01) |
|---|---|---|---|
| NSE market-wide announcements | `/api/corporate-announcements?index=equities` (no symbol) | 30 s | Without dates: the latest 20. With `from_date`/`to_date`: the whole window (about 580 for 31 Oct–1 Nov), used on the first poll, after a gap of more than 10 min, or when all 20 are new. No cookies needed. Classified by `normalize.classify_announcement`; `news_id` = NSE `seq_id` (same as `announcements.ann_id`) |
| NSE index constituent quotes | `/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol=NIFTY%20TOTAL%20MKT` | 20 s in market hours (09:15–15:30 IST, Mon–Fri), 10 min otherwise | The old `/api/equity-stockIndices` answers **404** (the site moved to Next.js). `NIFTY TOTAL MKT` returns **751** stocks: the broadest index. `NIFTY 500` = 500; `NIFTY SME EMERGE` = 538 SME stocks (optional, `live.quote_indices`); `PERMITTED TO TRADE` = 241 BSE-listed stocks, not NSE listings. **No full-market live endpoint exists.** `market-data-pre-open?key=ALL` covers 2,143 symbols but only as the 09:08 pre-open snapshot. The payload also carries `marketStatus`, which is used to detect holidays. Use the short index names from `getIndexList` (e.g. `NIFTY TOTAL MKT`, not `NIFTY TOTAL MARKET`) |
| NSE indices | `/api/allIndices` | as quotes | 139 indices (broad, sectoral, thematic, strategy, fixed income) with last, change, advances/declines. One payload-level timestamp |
| NSE market status | `/api/marketStatus` | on demand (`NseProvider.market_status`) | Capital-market status and trade date |
| RSS headlines | see the feed table below | 90 s (RBI/SEBI 10 min, ET economy 5 min, CNBC-TV18 business 3 min) | Headline, the feed's own summary (≤ 500 chars), link and time only. **No article bodies.** Parsed with `defusedxml`. A failing feed is reported in the poller status and never stops the others |

All `www.nseindia.com` calls share one `PoliteClient` (≥ 2 s between requests, about 8 requests a minute in market
hours). They work without cookies today. On a 401/403, the provider GETs `/market-data/live-equity-market` to get
Akamai cookies (the homepage itself answers 403 to non-browser clients) and retries once.

### RSS feeds (pinned in `data/providers/news.py`, verified 2026-11-01)
| Feed id | Publisher | URL | Items | Status |
|---|---|---|---|---|
| et_markets | Economic Times | `economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms` | 50 | ok |
| et_stocks | Economic Times | `.../markets/stocks/news/rssfeeds/2146842.cms` | 50 | ok (overlaps et_markets; deduplicated) |
| et_economy | Economic Times | `.../news/economy/rssfeeds/1373380680.cms` | 50 | ok |
| mint_markets / mint_companies | LiveMint | `livemint.com/rss/markets`, `/rss/companies` | 35 each | ok |
| bs_markets / bs_companies | Business Standard | `business-standard.com/rss/markets-106.rss`, `/rss/companies-101.rss` | 35 each | ok |
| cnbctv18_market / cnbctv18_business | CNBC-TV18 | `cnbctv18.com/commonfeeds/v1/cne/rss/market.xml`, `business.xml` | 200 each | ok |
| ndtvprofit | NDTV Profit | `feeds.feedburner.com/ndtvprofit-latest` | 20 | ok (`ndtvprofit.com/stories.rss` answers 403) |
| hbl_markets / hbl_companies | BusinessLine | `thehindubusinessline.com/{markets,companies}/feeder/default.rss` | 60 each | ok |
| rbi_press | RBI | `rbi.org.in/pressreleases_rss.xml` | 10 | ok. Times have no zone and are read as IST |
| sebi | SEBI | `sebi.gov.in/sebirss.xml` | 30 | ok (orders, circulars). Date-only items use the format `30 Oct, 2026 +0530` |

**Rejected:**
- **Moneycontrol** (`/rss/latestnews.xml`, `business.xml`, `marketreports.xml`): stale, last item 23 Apr 2024.
- **PIB** (`RssMain.aspx?ModId=6&Lang=1|2&Regid=3`): returns Hindi items without dates; Regid=1 is empty. No
  working English feed was found.
- **Financial Express:** feeds disabled (HTTP 410).

`news_id` = `<publisher>:<sha1(canonical link)[:16]>`, where the canonical link has `utm_*` parameters removed.
One publisher's overlapping feeds therefore deduplicate. Real first cycle on 2026-11-01: 870 items, 781 unique,
47% tagged with at least one NSE symbol.

## Known limitations that matter
- **Point-in-time fundamentals:** quarterly P&L from NSE filings carries the exchange dissemination time (exact,
  conservative). Yahoo-only items (balance sheet, cash flow, annual statements) still use the approximate
  earnings-date match, and unmatched periods have `available_at = NULL` (not backtest-safe).
- **Consensus estimates are thin for Indian stocks.** Treat surprises as indicative.
- **Banks, NBFCs and insurers:** NIM, GNPA, CASA and solvency are not available. Industrial ratios that are
  meaningless for them are marked `undefined`.
- **No shareholding** (promoter/FII/DII/pledge) yet. News is limited to RSS headlines and summaries (no wire
  service). Live quotes cover NIFTY TOTAL MKT (about 750 stocks), not the whole market.

## Candidates for next milestones
| Source | Enables | Cost | Notes |
|---|---|---|---|
| NSE shareholding pattern (Reg 31) | Promoter/FII/DII/public, pledges, changes | Free | Same filing infrastructure |
| NSE bhavcopy history backfill and own adjustment | Official prices; independence from Yahoo | Free | About 500 files for 2 years (≈100 MB). `normalize.split_adjust` is already tested |
| Zerodha Kite Connect | Official OHLCV (daily and intraday), instrument master, live quotes | ₹500/month | The one paid credential worth adding first, when Yahoo or NSE access becomes unreliable |
| Upstox / Fyers / Dhan APIs | Alternative broker OHLCV | Free to ₹499/month | Need a broker account |
| RBI DBIE, MOSPI, data.gov.in | Macro | Free | |
| screener.in, Trendlyne, Tickertape | — | — | **Not used.** Terms forbid automated extraction |

## Credentials
None are needed for milestone 1. The Claude CLI uses its own login (`claude auth`), and MINT never reads it.
Future API keys go in environment variables (never in `config/*.yaml` or logs).

## Indian transaction costs (config `risk.costs`)
The defaults approximate delivery equity:
- STT 0.1% on each side
- NSE transaction charge 0.00297%
- SEBI ₹10 per crore
- Stamp duty 0.015% (buy side only)
- GST 18% on fees
- DP charge ₹15.93 per sell
- Slippage 10 bps per side

**Verify current rates with your broker.** They change.
