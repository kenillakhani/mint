# 0002: Data sources for milestone 1

**Status:** accepted, 2026-10-29

## Context
No credentials were configured. NSE www pages return 403 to scripts, but its archive files and announcements
API were reachable. Yahoo was reachable, though a research agent hit a 429 once. screener.in and similar sites
forbid scraping.

## Decision
| Data | Primary | Secondary / check |
|---|---|---|
| Universe and industry | NSE index CSV | Saved fixture (labelled `fixture`) |
| Daily OHLCV | Yahoo (split-adjusted, fast history) | NSE bhavcopy (official), with closes reconciled |
| Statements, earnings dates, market cap | Yahoo (gaps shown, basis `unknown`) | — |
| Filings | NSE announcements API | — |

Every source sits behind a Protocol adapter, so swapping the primary price source to NSE bhavcopy or Kite Connect
later does not touch analytics.

## Consequences
- Usable today with no paid credentials.
- **Known weaknesses:** approximate point-in-time fundamentals; demergers unadjusted (flagged); Yahoo ToS limits
  use to personal.
- Recorded as risks; the remedies are scheduled in the roadmap (XBRL, bhavcopy backfill).
