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

## Next: iteration 6 (recommended), make the validated signals usable, then monitoring
- ~~Redefine `fundamental_momentum` to revenue YoY only~~: done by user decision (2026-11-01).
- **Universe:** extend the live research universe from NIFTY 100 to NIFTY 500, where the two signals were proven.
  This needs filings-first fundamentals for 500 stocks (done) plus Yahoo market caps.
- **Momentum and growth screen:** a ranked list of top-decile momentum and top-quintile revenue growth, with
  evidence links and a monthly rebalance calendar.
- **Portfolio-level simulation** of the two supported signals (concurrent positions, costs, turnover, drawdown)
  before any real-money use.
- **Pre-register gap-up continuation**, to be tested on quarters disseminated after 2026-11-01 (forward data).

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
