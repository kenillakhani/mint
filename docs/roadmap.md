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

## Next: iteration 4, point-in-time fundamentals and company-level exposure (recommended)
**Why now:** technical signals on large caps showed no robust edge. The project's distinctive value (fundamentals,
events, relationships) depends on data we do not yet have point-in-time: the fundamental score components carry
the ranking but are untested.
- **NSE results XBRL parser.** Consolidated and standalone, true `available_at` from `exchdisstime`, segment
  revenue.
- **Shareholding pattern** (promoter/FII/DII/pledge plus changes).
- **Company-segment exposure edges** from segment disclosures. This fixes the main weakness seen in discovery:
  broad NSE labels make HAL look like a railway play. AI-proposed company→segment edges with evidence stay
  `hypothesis` until corroborated by a filing.
- **Bank metrics** (NIM, GNPA, CASA) from results filings.
- **Then pre-register and test** the fundamental score components (quality, momentum, valuation), with the same
  protocol as iteration 3.
- **Re-test H1 momentum** on a broader universe (NIFTY 500 prices-only ingest) when its own registry entry is written.

## Iteration 5: monitoring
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
