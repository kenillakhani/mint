# Changelog

## 0.2.0: iteration 2 (2026-10-29)

### Added
- **`backtest/` package:**
  - Event-study engine that reuses `setups.evaluate` with causal pivots
  - Vectorised prefilter: about 20 s for 100 stocks × 10 years
  - Next-open entry; gap-aware exits; conservative same-bar ties; time exits; censoring; Indian costs
  - Same-date random and uptrend controls with matched geometry
  - Month-clustered bootstrap CIs; chronological splits
  - Deterministic trade IDs; runs persisted with config snapshot and data fingerprint
- **CLI:** `mint backtest` (`--entry`, `--max-hold`, `--cost-free` diagnostic, `--no-save`); `mint ingest --period`.
- **UI:** `/backtests` list and detail (results matrix, cumulative-R chart, trades); historical evidence on trade
  plans and on the Opportunities page; the `BT` command.
- **Data:** 10-year price history by default; `index_membership_history` snapshots.
- **Tests:** 26 backtest tests, including brute-force causality equivalence and future-perturbation invariance
  (118 total).
- **Docs:** ADR 0007; backtest evidence in `docs/strategies.md`; revised roadmap.

### Changed
- `setups.evaluate` accepts precomputed pivots (`piv=`); live behaviour is unchanged.

### Findings
- **No edge for v1 rules.** Over 2017–2026 on NIFTY 100, after costs:
  - qualifying breakouts: −0.14R [−0.35, +0.07], n=670, about 0.14R worse than same-date controls
  - pullbacks: −0.06R [−0.27, +0.17], n=312, the same as controls
- **The R:R ≥ 2 filter does not improve outcomes.**
- **Costs are material:** about 0.1R per trade, and next-open entry costs about 0.1R more than close entry.

## 0.1.0: iteration 1 (2026-10-29)

### Added
- **Project foundation:** Python 3.12 package `mint`, DuckDB schema with provenance and point-in-time columns,
  YAML config, CLI (`init`, `ingest`, `analyze`, `opportunities`, `company`, `discover`, `research`, `health`,
  `serve`).
- **Providers:**
  - NSE index constituents, UDiFF bhavcopy, corporate announcements
  - Yahoo history, statements, earnings dates, market cap
  - polite HTTP client with raw-file cache
- **Data quality:**
  - OHLC, gaps, duplicates, staleness, extreme moves
  - Yahoo-vs-NSE close reconciliation
  - holiday placeholder-bar removal (logged)
  - demerger-style price-discontinuity flags
- **Analytics:**
  - Wilder RSI and ATR, MACD, SMAs, look-ahead-free swing pivots, relative strength vs NIFTY, ADV
  - fundamentals with explicit validity rules (TTM gap detection, financial-sector exclusions)
  - breakout and pullback setups with structural targets
  - net reward/risk after Indian delivery costs
  - transparent 8-component score with coverage
- **Graph:** verified NSE industry membership edges; AI hypothesis and speculative edges; traversal with path
  confidence, weakest status and direction.
- **AI:**
  - provider abstraction
  - sandboxed Claude CLI adapter with JSON schema output
  - versioned prompts (`event_impact.v1`, `thesis_review.v2`), Pydantic validation, citation checking, cache,
    and a call ledger with cost
- **Web terminal:** overview, opportunities, company research page, filings, graph, discover, data health;
  command bar.
- **Tests:** 92 offline tests (unit, normalisation, storage, graph, AI adapter, reasoning scenarios, golden
  regression, web) plus 3 live tests.
- **Docs:** research report, architecture, data sources, metrics, strategies, testing, roadmap, ADRs 0001–0006.

### Findings recorded
- Yahoo is missing quarters for some stocks (e.g. RELIANCE Sep-2025), so TTM falls back to FY with a label.
- Yahoo inserts flat zero-volume bars on some NSE holidays (2025-03-18, 2026-01-15).
- Demergers are unadjusted in Yahoo (VEDL, TMPV).
- NSE industry labels are too coarse for event-to-company mapping.
