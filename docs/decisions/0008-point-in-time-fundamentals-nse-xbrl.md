# 0008: Point-in-time fundamentals from NSE results XBRL

**Status:** accepted, 2026-11-01

## Context
Yahoo statements have gaps (for example RELIANCE was missing Sep-2025), do not state their basis
(consolidated/standalone) and have no publication timestamps. The fundamental score components therefore could not
be tested without look-ahead.

NSE exposes, for every listed company:
- `/api/corporates-financial-results`: quarterly filings 2005–Dec 2024, with `exchdisstime`, the
  consolidated/standalone flag and an XBRL link from about 2017/18.
- `/api/integrated-filing-results` (type "Integrated Filing- Financials"): from 2025, after SEBI's move to
  integrated filing, with broadcast and creation times and both iXBRL and plain XBRL links.
- XBRL files on `nsearchives.nseindia.com` (static, immutable).

All three were reachable without cookies on 2026-11-01.

## Decision
- **Parser:** a single parser (`data/xbrl_results.py`, `defusedxml`) keyed on element local names, which covers
  the BSE taxonomy (to 2024) and the SEBI `in-capmkt` taxonomy (2025+).
  - Current-quarter vs year-to-date facts are told apart by the `DateOfStart/EndOfReportingPeriod` facts, because
    context period elements are unreliable.
- **Filing choice:** one filing per quarter: consolidated if filed, else standalone, using the **earliest**
  dissemination. Revisions are ignored, so values are what the market first saw.
- **Point-in-time key:** the exchange dissemination time of the XBRL filing (the later of broadcast and creation
  time for integrated filings). It can be later than the results PDF, never earlier.
- **Storage:**
  - `filings`: metadata and parse status
  - `filed_financials`: quarter and YTD facts
  - `filed_segments`: segment revenue and results
  - plus `financials` rows with `source='nse_xbrl'`, `available_at = dissemination` and an explicit basis
- **Analysis:** the live analysis prefers `nse_xbrl` over Yahoo for each (period, metric)
  (`fundamentals.prefer_sources`) and reports overlap conflicts above 2% (`reconcile_sources`).
- **Derived lines** are documented in the parser. Verified on real filings: exceptional items are signed, so
  PBT = profit before exceptional items + exceptional items.

## Consequences
- True point-in-time quarterly P&L from about 2017 for 100 stocks: about 3,300 filings, about 70 minutes for the
  first ingest at one archive request per second. Incremental runs are cheap (filings are cached and skipped).
- Raw XBRL is cached gzip-compressed (`data/raw/nse/*.gz`), so re-parsing after a parser change needs no network.
- **Gaps:**
  - Banks use a different results format; parser v1 maps only net income and EPS for them.
  - Balance sheet and cash flow (half-yearly in the filings) are not parsed yet, so Yahoo still supplies them.
  - Pre-2017 "old format" filings have no XBRL.
- **Access risk:** these are undocumented NSE APIs. A failure degrades to the Yahoo fundamentals (flagged), and the
  run log records it.
