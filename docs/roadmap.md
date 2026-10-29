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

## Next: iteration 3, test hypotheses that have prior evidence (recommended)
**Objective:** find at least one signal that beats same-date controls on train, holds on validation, and is then
reported once on test. If none does, the score's technical weighting should be cut back.

1. **Generalise the engine** to accept any causal signal function (bar → plan or score), not just
   `setups.evaluate`. Add fixed-horizon exits (hold N days) for ranking signals that have no natural bracket.
2. **Hypotheses**, each with a published research base (Indian evidence exists for some, unverified for others):
   - cross-sectional 6–12 month momentum, top vs bottom RS deciles (the score's `relative_strength` component)
   - proximity to the 52-week high
   - post-earnings drift after positive surprises, using Yahoo earnings dates already ingested (about 3 years)
   - trend-filtered pullbacks with ATR-capped stops (the iteration-1 observation)
3. **Discipline:** parameters may be chosen on train only. Every hypothesis tried is logged in `docs/strategies.md`,
   including failures (no silent multiple-testing).
4. **Score validation:** relative-strength and trend components as ranking signals against the controls. Re-weight
   `scoring.weights` only from that evidence.
5. **Outcome simulator** (idea from day-trader-skill): block bootstrap of pre-signal bars giving P(target first).
   Check its calibration against realised backtest outcomes before showing it on plans.

## Iteration 4: point-in-time fundamentals and company-level exposure
- **NSE results XBRL parser.** Consolidated and standalone, true `available_at` from `exchdisstime`, segment
  revenue.
- **Shareholding pattern** (promoter/FII/DII/pledge plus changes).
- **Company-segment exposure edges** from segment disclosures. This fixes the main weakness seen in discovery:
  broad NSE labels make HAL look like a railway play. AI-proposed company→segment edges with evidence stay
  `hypothesis` until corroborated by a filing.
- **Bank metrics** (NIM, GNPA, CASA) from results filings.

## Iteration 5: monitoring
- Scheduled jobs (launchd or cron): after the close, ingest → analyse → diff against the previous snapshot.
- Alerts (local notification and dashboard): new qualifying setup, stop or target hit on a watched plan, new
  high-materiality filing, results published, a thesis's invalidation condition hit.
- Watchlists and saved theses that track their status over time.
- News RSS (headlines and links only), deduplicated, AI-classified with event extraction, linked to the graph.

## Later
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
