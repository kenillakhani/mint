# Changelog

## 0.9.0: trade ideas and page-by-page polish (2026-11-02)

### Added
- **Ideas page** (`/ideas`, `pipeline/ideas.py`, `analytics/signals.py`): everything actionable now, each with its
  evidence verdict from stored runs.
  - **Setups:** the breakout and pullback rules (`setups.evaluate`, the backtested code) run on today's live quote as a
    provisional bar, with entry / stop / targets / net R:R and the reason a plan sits below the filter.
  - **Setting up:** tight bases just under their high, uptrends resting on support waiting for the bounce bar.
  - **Catalysts:** results, orders, M&A, capital raises and rating actions from the last 48 h, with today's reaction
    (round-up headlines that name 3+ companies are schedules, not catalysts).
  - **Live triggers:** new 52-week highs, gaps, volume surges, 20-day breakdowns.
  - **Tested screens:** momentum and revenue-growth portfolio members.
  - Position size from a risk-per-trade setting; detail sheet with entry / stop / target lines on the chart.
- **Markets:** nested sector -> stock heatmap with zoom, hover card and readable labels; trade-ideas strip; index
  grid that no longer cuts off.
- **Company:** "Ideas on this stock" card with the plan drawn on the chart; four-column ecosystem summary (suppliers,
  customers, competitors, partners) with live moves; live peers.
- **Graph:** strongest 12 links per side by default (toggle All); arcs proportional to each side's size; other
  companies' business units fold into their listed parent (Zudio -> TRENT); neighbour-to-neighbour edges on hover.
- **Screener / Watchlist:** Signal column (the strongest current idea per stock); "Live setups" and "Setting up"
  presets. **News:** the ripple panel lists tradable companies first.
- Today's live candle on every chart.
- **Charts:** hover legend with change and % versus the previous close and volume; dashed crosshair with axis
  labels; horizontal-line and trend-line tools (saved per stock, undo / clear); measure tool and Shift-drag
  measuring (points, %, bars); range buttons fixed (bar-count ranges re-applied after auto-sizing).
- **Graph physics** (d3-force): nodes burst out from the focus and settle, follow a dragged node on springs, ease
  back on release and float gently while idle (off under reduced motion); the ecosystem layout keeps a soft pull to
  each side; labels hide when zoomed far out. Replaces the static preset and fcose layouts.

### Changed
- Header: Ideas tab; the 1-5 number hints and hotkeys are gone.

### Fixed
- "-0.0%" formatting; stale peer prices on company pages.

## 0.8.0: iteration 8, the terminal (2026-11-01)

### Added
- **New terminal UI** (`web-ui/`, React + Vite + TypeScript, built into `src/mint/web/dist`), designed after the
  Kailasio DESIGN.md:
  - **Markets:** live index strip, sector/stock treemap (1D/1W/1M/3M, NIFTY 500 or all NSE), breadth, movers tabs,
    live wire.
  - **Screener:** all ~2,350 NSE equities, a query language (`pe < 25 and roe > 15 and mcap > 20000cr`), presets,
    range filters, industry/trend filters, multi-column sort, column picker, CSV export, URL-shareable state.
  - **Company:** chart (1M–Max, SMAs), stat strip, key stats, ecosystem map and grouped connections, quarterly
    results, ratios, revenue mix, news, technicals and setup, AI research brief.
  - **Graph canvas:** ecosystem layout (suppliers / customers / competitors / partners around the focus), business
    units folded or expanded, 2-hop network layout, relation/sign/confidence filters, "what if it booms / gets hit"
    impact simulation, node and edge detail sheets, PNG export.
  - **News:** live filings and headlines over server-sent events, filters (type, source, category, importance,
    industry, watchlist), search, j/k navigation, infinite scroll, and a "ripple" panel listing the tagged
    companies' graph neighbours.
  - Watchlist, ⌘K command palette (symbols, names, brands such as "jio"), ticker tape.
- **Company ecosystem graph** (`mint graph-build`, ADR 0009): AI task `company_graph` v2, entity resolution to NSE
  ids, canonical edges with merged evidence and corroboration, `graph/query.py` (neighbourhood, impact, search).
- **Live data layer** (`mint live`, `mint ingest-master`, ADR 0010): `securities` master (2,620 NSE names), NSE filings
  every 30 s, 14 verified RSS feeds tagged to companies, live quotes for NIFTY Total Market (751), 139 indices.
- `web/api.py` JSON API and `web/universe.py` full-market read model (split/bonus adjusted bhavcopy statistics).
- ADR 0011 (terminal UI). Tests: 116 new (339 offline).

### Changed
- Research pages moved to `/lab/*` and restyled; old paths redirect. Overview, Opportunities, Discover and the
  Jinja company/news/graph pages were removed (replaced by the terminal).
- `graph.query.impact` keeps the shallowest signed path per node (first-order effects dominate).
- `ai.service.run_task` can run without holding a DuckDB connection during the AI call.

### Data
- **Ecosystems for the whole NIFTY 500:** 500 of 500 companies mapped, 9,443 edges (competes_with 3,141,
  subsidiary_of 2,633, supplies 1,707, partners_with 832, invests_in 575, ...); 99% of listed counterparties resolved
  to NSE ids. Total AI cost about $21.5 across the NIFTY 100, NIFTY 500 and retry runs.

### Fixed
- **Graph build lost companies:** placeholder rows the model writes to "remove" a link made post-validation reject
  the whole output (now dropped at write time; rejected only below 3 usable links), and paid results were lost when
  the DuckDB lock was busy for over 5 s (busy opens now retry with backoff; graph writes wait 180 s). The 12 failed
  companies were rebuilt with zero errors. NSE demerger placeholders (`DUMMYHEG`) are skipped and hidden.
- **Mis-scaled XBRL share counts** inflated market cap and P/E by 1e5 (SWANCORP: one bad filing; FIVESTAR: the whole
  history bad, latest right). Share counts are now checked against net income / EPS from the same filing.

## 0.6.0: iteration 6 (2026-11-01)

### Added
- **Pre-registered portfolio simulation** (`backtest/portfolio.py`, `portfolio_runner.py`; registry `3bd7d10`):
  - P1 momentum top 10%, P2 revenue growth top 20%, P3 combined top 10%
  - next-open trades, per-side costs, equal-weight benchmark, turnover and cost drag
  - `mint portfolios`, `/portfolio`
- **`/screen`:** today's portfolio members with evidence, review date and data-flag warnings; the `SCR` command.
- **Live universe NIFTY 500;** market cap from filing shares × close when Yahoo has none.
- **No-data company page.** A live test renders every page on the real database (`pytest -m live`).
- **Tests:** 17 new (200 offline + 4 live).

### Fixed
- Pages crashed on real-data shapes:
  - stocks without technicals or fundamentals
  - NULL run messages
  - a Jinja test that doesn't exist (`search`)
  - peers lacking fundamentals

### Findings
- **All three portfolios beat equal weight after costs on the independent universe**, with all splits positive:
  - P3 combined: +1.31% per period, t 3.85, Sharpe 1.60
- **Absolute returns are survivorship-inflated:** the EW universe itself compounded 24%/yr vs NIFTY 50's 10%.

## 0.5.0: iteration 5 (2026-11-01)

### Added
- **NIFTY 500 data:** prices (499 of 501) and NSE results XBRL for 479 stocks.
- **Ingest:**
  - `--lists-only` filing timestamps; `--exclude-index`; `--workers`
  - shared thread-safe rate limiter; 403/429 circuit breaker; reuse of stored filing lists
  - configurable NSE request rates (archive 4 req/s, by user decision)
- **Iteration-5 registry** (pre-registered `712f140`, addendum `186e54f`):
  - ex-100 universe exclusion; liquidity-matched controls
  - post-results gap events; confirmatory verdict rule
  - NIFTY 100 sign-agreement check
  - `mint hypotheses-show`
- **Momentum measure** `mom_126_21`: the "Mom 6-1" column; the score's relative-strength component.
- **Tests:** 21 new (183 total), including a planted pure-size effect that the liquidity-matched control removes,
  the shared rate limit, the circuit breaker, and the NCI identity.

### Changed
- `relative_strength` → 1.0 (126-day momentum skipping 21 days); `fundamental_momentum` → 1.0. Both by
  pre-declared rules.
- `fundamental_momentum` redefined as the revenue-YoY percentile, the tested form (user decision).
- **Parser v5:** owners' profit validated by the owners + NCI = total identity (1,623 filings corrected).
- **Results ingest:** one DB connection per instrument and bulk inserts.

### Findings
- **Supported on 400 independent stocks** (liquidity-matched, all splits positive):
  - momentum: +1.54%/month, t 4.31
  - revenue growth: +0.65%/month, t 2.90
- **Not supported:** the post-results reversals. The NIFTY 100 SUE reversal did not replicate.
- **New candidate:** post-results gap-up continuation.

## 0.4.0: iteration 4 (2026-11-01)

### Added
- **NSE quarterly results XBRL provider and parser** (`data/xbrl_results.py`, `defusedxml`):
  - both eras: corporates-financial-results to 2024; integrated filings 2025+
  - both bases; earliest dissemination per quarter and basis; gzip raw cache
  - tables `filings`, `filed_financials`, `filed_segments`; `mint ingest-results`
- **Point-in-time fundamental features** (`backtest/fundamental_features.py`):
  - 15:30 IST availability cutoff; features computed within one basis
  - YoY, SUE, TTM margins, earnings and sales yield
  - split-corrected market cap with a 25% data-quality gate
- **Iteration-4 registry H5–H8** (pre-registered `79b75c2`, addendum `75f0a5f`); `mint hypotheses --registry
  iteration4`; `/hypotheses` shows the latest run of each registry.
- **Live analysis:** NSE filings outrank Yahoo per period and metric (`prefer_sources`, `consistent_basis`), with
  conflict flags (`reconcile_sources`).
- **Company page:** segment revenue mix; source mix and reconciliation status on the quarterly table.
- **UI:** the pre-declared "unvalidated ranking" banner when no score component keeps weight ≥ 1.0.
- **ADR 0008; 30 new tests (162 total).**

### Changed
- Score weights: `fundamental_momentum` 1.0 → 0.25, `fundamental_quality` 1.0 → 0.5, `valuation` 0.5 → 0.25
  (pre-declared rules).
- Golden scenarios re-baselined.

### Fixed (found by reconciling filings with Yahoo, before any run)
- **Parser:**
  - v2: half-year contexts posing as quarters; the older bank format
  - v3: owners' profit reported as 0 (about 150 quarters)
  - v4: owners' profit below 20% of a positive total
- **Basis mixing** across the FY2019-20 standalone → consolidated switch (56 of 100 companies).
- **Segment panel** mixing consolidated and standalone filings.

### Findings
- **H5–H8 are not supported.**
- **H6 reversed:** large positive earnings surprises underperform after the next-day open (train t −4.15). This
  is a candidate for a new pre-registered hypothesis.
- **Yahoo reports INFY statements in USD.**

## 0.3.0: iteration 3 (2026-10-29)

### Added
- **Pre-registered hypothesis registry** (`docs/hypotheses.md`), committed before any test ran.
- **`backtest/factors.py` panel engine:**
  - ranking (rebalance) and event hypotheses with fixed-horizon exits
  - equal-weight universe controls with the same costs
  - moving-block and month-clustered bootstrap CIs; quintile monotonicity
- **`backtest/hypothesis_runner.py`:** selection on train only; pre-registered verdicts; runs stored with the
  registry commit.
- **Commands:** `mint ingest-earnings` (about 20 years of EPS dates with consensus); `mint hypotheses`.
- **UI:** `/hypotheses` page and the `HY` command.
- **Tests:** 14 factor tests (132 total).

### Changed
- Score weights for setup, trend and relative strength: 1.5/1.0/1.0 → 0.25 each, by the pre-declared rules
  (golden scenarios re-baselined).
- The Yahoo fundamentals fetch keeps 60 earnings dates.

### Findings
- **Momentum (126d, skip 21d, top 10%):** inconclusive.
  - train +1.22% per month (t 2.16), validation +0.93%, test −1.22%
- **Not supported:**
  - 52-week-high proximity
  - post-earnings drift (second-session entry)
  - trend filter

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
