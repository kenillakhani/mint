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

## Next: iteration 5, power and new hypotheses on independent data (recommended)
**Why:**
- Four rounds of honest tests on 100 large caps found no robust edge.
- NIFTY 100 is small (low power) and survivorship-biased.
- Iteration 4 surfaced a pattern (post-results gap reversal) that needs independent data before it can count.

**Plan:**
- **Universe:** NIFTY 500 prices plus results filings (about 5× the stocks; mid caps). Snapshot constituents on
  every ingest.
- **New pre-registered registry:**
  - H9, post-results gap reversal: tested on stocks **outside** the NIFTY 100 and on quarters after 2026-11-01.
  - Re-test H1 momentum and H5 fundamental momentum on the broader universe.
- **Wider controls:** size-matched controls, so mid-cap effects are not mistaken for signal.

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
