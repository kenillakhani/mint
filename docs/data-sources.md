# Data sources

Status as of 2026-10-29. Freshness and row counts are visible live on `/health` and via `mint health`.

## In use

| Source | Used for | Access | Freshness / history | Terms | Reliability notes |
|---|---|---|---|---|---|
| NSE archives: index constituent CSV (`nsearchives.nseindia.com/content/indices/ind_nifty100list.csv` etc.) | Universe, ISIN, NSE industry label | Static file, no auth | Current constituents only (no reconstitution history: snapshot it ourselves) | NSE owns the data; personal use | Reachable (HTTP 200). A fixture copy of NIFTY 50 is used when it is not reachable, and labelled `fixture` |
| NSE archives: UDiFF CM bhavcopy (`/content/cm/BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv.zip`) | Official **unadjusted** EOD OHLCV; cross-check of Yahoo closes; `PrvsClsgPric` for later corporate-action detection | Static file, cached (immutable) | Published the evening of T; UDiFF format since about Jul 2024 | NSE owns the data; personal use | 404 means a holiday or not yet published. Current run: Yahoo matched NSE on all 100 × 5 sessions |
| NSE API `/api/corporate-announcements?index=equities&symbol=X&from_date&to_date` | Exchange filings with dissemination time, PDF link, XBRL flag | JSON, browser UA + Referer, ≥ 2 s between calls | Real time; 120-day window ingested | Undocumented endpoint; `robots.txt` disallows `/api/` for crawlers | Works today without cookies; may start to need a cookie session. Failures degrade gracefully |
| NSE results filings: `/api/corporates-financial-results` (to Dec 2024) and `/api/integrated-filing-results` (2025+), plus XBRL on nsearchives | **Point-in-time quarterly P&L** (revenue, operating income, net income owners/total, EPS, finance costs, D&A, shares outstanding), segment revenue, consolidated/standalone basis | JSON API (≥ 2 s) and static XBRL (4 req/s shared across parallel workers, with a 403/429 circuit breaker, since 2026-11-01 by user decision; configurable `ingest.nse_archive_interval_seconds`; gzip-cached) | Dissemination-timestamped; XBRL from about 2017/18 | NSE owns the data; personal use | Primary source for quarterly P&L since iteration 4 (ADR 0008). Banks: net income and EPS only (parser v1). Balance sheet and cash flow not parsed yet |
| Yahoo Finance via `yfinance` 1.7 (`SYMBOL.NS`) | Split-adjusted daily history (2y), statements (quarterly and annual), earnings dates with EPS consensus, market cap | Unofficial API | EOD; statements have **gaps** (e.g. RELIANCE missing Sep-2025 quarter) | Personal, non-commercial use | Rate limits (HTTP 429) seen by others; we pause 0.4 s per call. Emits flat zero-volume placeholder bars on some NSE holidays (removed and logged). Does **not** adjust demergers (flagged). Statement basis (consolidated/standalone) not stated, so recorded as `unknown` |
| Yahoo `^NSEI` | NIFTY 50 benchmark for relative strength | as above | EOD | as above | |

## Known limitations that matter
- **Point-in-time fundamentals:** quarterly P&L from NSE filings carries the exchange dissemination time (exact,
  conservative). Yahoo-only items (balance sheet, cash flow, annual statements) still use the approximate
  earnings-date match, and unmatched periods have `available_at = NULL` (not backtest-safe).
- **Consensus estimates are thin for Indian stocks.** Treat surprises as indicative.
- **Banks, NBFCs and insurers:** NIM, GNPA, CASA and solvency are not available. Industrial ratios that are
  meaningless for them are marked `undefined`.
- **No shareholding** (promoter/FII/DII/pledge), **no news wire** and **no segment revenue** yet.

## Candidates for next milestones
| Source | Enables | Cost | Notes |
|---|---|---|---|
| NSE shareholding pattern (Reg 31) | Promoter/FII/DII/public, pledges, changes | Free | Same filing infrastructure |
| NSE bhavcopy history backfill and own adjustment | Official prices; independence from Yahoo | Free | About 500 files for 2 years (≈100 MB). `normalize.split_adjust` is already tested |
| RSS: ET Markets, LiveMint, Business Standard, PIB (English feed needs pinning) | News headlines and links (no article bodies) | Free | Moneycontrol RSS is stale (last item Apr 2024) |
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
