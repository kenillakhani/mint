# Roadmap

The order is driven by what most improves the reliability of conclusions. Update this file after every
iteration with what was actually learned.

## Iteration 1: foundation and vertical slice (done, 2026-10-29)
- Ingest a NIFTY 100 universe with provenance:
  - NSE constituents, bhavcopy cross-check and filings
  - Yahoo prices, statements and earnings
- Deterministic metrics, two setups with net R:R, transparent score, analysis history.
- Relationship graph v1, AI event discovery and grounded thesis review through the Claude CLI.
- Web terminal; 92 offline tests plus 3 live.

## Iteration 2: validate before adding (done, 2026-10-29)
- **Event-study backtester** that reuses the live rule code.
  - Causality is proven by tests: brute-force bar-by-bar equivalence, and future-perturbation invariance.
  - Next-open entry, gap-aware exits, Indian costs.
  - Same-date random and uptrend controls with matched geometry; month-clustered CIs; chronological splits.
  - Persisted runs with data fingerprints; `/backtests` UI; evidence shown on every trade plan.
- **10-year history** (2016–2026); index-constituent snapshots begin (`index_membership_history`).
- **Result: no demonstrated edge for either v1 rule. The R:R ≥ 2 filter adds nothing.** See `docs/strategies.md`.

## Iteration 3: pre-registered hypothesis tests (done, 2026-10-29)
- **Panel engine** for ranking and event hypotheses: fixed-horizon, next-open entry, equal-weight universe control
  with the same costs, block and cluster bootstrap CIs, quintile monotonicity. Tests include a planted effect, a
  null universe and event timing.
- **Data:** about 20 years of earnings dates with consensus (`mint ingest-earnings`).
- **Process:** the registry (`docs/hypotheses.md`) was committed before the first run (`7bb14ce`), and the engine
  before the first real run (`9fd02a2`).
- **Result:** momentum is inconclusive (it reversed in 2025–26). 52-week high, post-earnings drift and the trend
  filter are not supported. Score weights were cut for the technical components per the pre-declared rules.

## Iteration 4: point-in-time fundamentals (done, 2026-11-01)
- **NSE results XBRL**, both eras (2017–24 filings and 2025+ integrated filings), both bases, with exchange
  dissemination timestamps: 5,762 filings, 97 of 100 stocks, quarters from Mar-2018.
- **Live analysis** uses exchange-filed quarters first, with Yahoo reconciliation flags and basis consistency.
  - This fixed Yahoo gaps (RELIANCE TTM) and a currency error (INFY in USD on Yahoo).
- **Segment revenue mix** from filings on the company page.
- **Pre-registered H5–H8:** none supported. Fundamental weights cut, and the score is labelled "unvalidated
  ranking".
- **Not done:** bank metrics (NIM, GNPA, CASA), balance sheet and cash flow from filings, shareholding pattern,
  segment→industry graph edges.

## Iteration 5: independent-universe tests (done, 2026-11-01)
- **NIFTY 500 data:** prices (10 years) and NSE results XBRL for 479 stocks (25,023 filings).
  - Parser v5 validates owners' profit with the owners + NCI = total identity.
  - Ingest: parallel prefetch with a shared rate limit (4 req/s), a 403/429 circuit breaker, stored-list reuse, and
    one DB connection per instrument (about 10× faster re-parse).
- **Registry** (pre-registered `712f140`), tested on the **ex-100 universe** with **liquidity-matched controls**:
  - **H1r momentum (126d, skip 21d): supported**, +1.54%/month, t 4.31, all splits positive.
    `relative_strength` → 1.0, redefined to the tested form.
  - **H5r revenue growth: supported**, +0.65%/month, t 2.90, all splits positive. `fundamental_momentum` → 1.0.
  - **H9a / H9b post-results reversals: not supported.** The iteration-4 reversal did not replicate.
  - **New candidate:** post-results gap-up continuation (+3.98%, t 3.48), awaiting its own test.

## Iteration 6: make the validated signals usable (done, 2026-11-01)
- **Pre-registered portfolio simulation** (`3bd7d10`):
  - next-open trades, equal weight, per-side costs on traded value, daily NAV
  - same-engine equal-weight (EW) benchmark; turnover and cost drag
- **Results on ex-100** (excess vs EW per 21-session period, after costs):
  - P1 momentum: +1.09%, t 3.3
  - P2 revenue growth: +0.70%, t 3.1
  - P3 combined: +1.31%, t 3.8; shown per the pre-declared rule
- **Caveat:** absolute CAGRs are inflated by survivorship (EW 24%/yr vs NIFTY 50 10%).
- **Live research universe → NIFTY 500** (501 stocks; filings-based market caps where Yahoo has none).
- **`/screen`:** today's members of the three portfolios, with evidence tiles, review date, data-flag warnings and
  NIFTY 100 tags.
- **Robustness:**
  - pages handle sparse rows, NULLs and flags; company pages for stocks with no price data
  - `pytest -m live` renders every page on the real DB

## Iteration 8: the terminal (done, 2026-11-01)
- Rewrote the product surface: React terminal (Markets, full-market Screener, Company, ecosystem Graph canvas,
  live News, Watchlist) after the Kailasio design system; research pages kept under `/lab` (ADR 0011).
- Company ecosystem graph from the `company_graph` AI task, resolved to NSE ids (ADR 0009). All 500 NIFTY 500
  companies built (9,443 edges, ~$21.5); edges are hypotheses with corroboration counts, not verified facts.
- Live layer: NSE filings, 14 RSS feeds with ticker tagging, live quotes (751) and indices (139) streamed to the UI
  (ADR 0010).
- Found and fixed mis-scaled XBRL share counts (net income / EPS identity check).
- **Next for the terminal:** source-verify core edges from annual
  reports and order-win filings (promote hypothesis → verified only with a document); alias cleanup in the graph
  (noisy group names); intraday charts.

## Iteration 9: trade ideas (done, 2026-11-02)
- Ideas page: live rule setups (backtested code on today's provisional bar), setting-up watches, catalysts, live
  triggers and tested screens, each with plans and evidence verdicts; page-by-page polish of every terminal view.
- **Open question worth testing next:** the "setting up" watches and live triggers are untested as signals. A
  pre-registered test (docs/hypotheses.md) of breakout-watch -> breakout follow-through would say whether to rank them.

## Next: iteration 7 (recommended), trust before use
- **Survivorship-safe universe.** Reconstruct historical NIFTY 500 membership (NSE index reconstitution notices or
  archived constituent files), then re-run H1r, H5r and the portfolios on point-in-time membership. This is the
  single biggest doubt over the current numbers.
- **Monitoring:**
  - scheduled after-close ingest → analyse → diff of screen membership (entries/exits)
  - local notification
  - a rebalance log that tracks hypothetical paper positions forward from 2026-11-01. This is the genuinely
    out-of-sample test.
- **Forward tests on data after 2026-11-01:** pre-register the gap-up continuation candidate.
- **Tax-aware costs** (short-term capital gains) in the portfolio simulation.

## Then: company-level exposure for discovery
- Map company segments (from filings) to industries and themes. AI-proposed edges carry the filing as evidence
  and the segment revenue share as `importance`; they stay `hypothesis` until corroborated.
- Discovery ranks exposure by revenue share instead of broad NSE labels.
- Bank metrics and balance sheet / cash flow from XBRL; shareholding pattern (Reg 31).

## Iteration 6: monitoring
- Scheduled jobs (launchd or cron): after the close, ingest → analyse → diff against the previous snapshot.
- Alerts (local notification and dashboard): new qualifying setup, stop or target hit on a watched plan, new
  high-materiality filing, results published, a thesis's invalidation condition hit.
- Watchlists and saved theses that track their status over time.
- News RSS (headlines and links only), deduplicated, AI-classified with event extraction, linked to the graph.

## Later
- Outcome simulator (block bootstrap P(target first)). Deferred because no bracket rule has an edge to calibrate.
- Portfolio-level simulation (capital, concurrent positions, sizing) via vectorbt, once a rule shows per-trade edge.
- Survivorship-safe universe from accumulated constituent snapshots or historical NSE index files.
- Peer groups by business similarity (segments, products), not the NSE label.
- Supply-chain graph enrichment from annual reports; relationship recency and decay.
- Better corporate-action handling (demergers) from NSE corporate-actions data and `PrvsClsgPric`.
- **Kronos** (or another time-series foundation model) as an optional `Forecaster` in a separate process.
  Evaluate only walk-forward from 2024-07-01, because its pretraining includes NSE up to June 2024. Adopt only
  if it beats momentum, reversal and random-walk baselines after costs.
- Global markets, indices, commodities and FX through new providers (the schema is already market-agnostic:
  `instrument_id = EXCHANGE:SYMBOL`).
- A paid official data feed (Kite Connect) if Yahoo or NSE access degrades.
- Broker integration for execution: **only with explicit user authorisation**, and with an order gate
  (risk-check pass plus an explicit per-order yes).
