# MINT — Market INTelligence terminal

A personal, locally running research environment for **swing trading Indian equities (NSE)**. It ingests official
exchange data and secondary market data, computes documented fundamental and technical metrics, detects
rule-defined swing setups with entry / invalidation / target and **cost-aware reward-to-risk**, ranks candidates
with a transparent score, links companies through a provenance-tracked relationship graph, and uses Claude
(via the local `claude` CLI) to interpret events and review theses **grounded in computed facts**.

> Research and decision support only. No orders are placed. A good reward/risk ratio or score is not evidence of
> positive expected value. The v1 setup rules **were backtested over 10 years and showed no edge** over same-date
> random controls (`docs/strategies.md`); treat their plans as risk definitions, not signals. Of 12 pre-registered
> factor tests (`docs/hypotheses.md`), two held up on an independent 400-stock universe with liquidity-matched
> controls: **6-month momentum (skip 1 month)** and **revenue growth**. They now carry the score's full weights.
> Past results do not guarantee future returns, and the universe is survivorship-biased.

## Quick start

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/mint ingest          # NIFTY 100: NSE constituents, 10y Yahoo prices+fundamentals, NSE filings, bhavcopy cross-check (~6 min)
.venv/bin/mint analyze         # technicals, fundamentals, setups, scores -> analysis_snapshots
.venv/bin/mint ingest-master   # every NSE equity (names, ISIN) for the full-market screener and news tagging
.venv/bin/mint graph-build --index "NIFTY 100"   # AI-mapped company ecosystems (~30 s and ~$0.06 per company)
.venv/bin/mint serve           # http://127.0.0.1:8765  terminal with live quotes, filings and headlines (⌘K to search)
```

The terminal UI lives in `web-ui/` (React + Vite + TypeScript). The built bundle is committed in `src/mint/web/dist`;
after UI changes run `cd web-ui && npm install && npm run build`. Research pages (backtests, hypotheses, portfolio,
paper, data health) are under `/lab`.

Other commands: `mint backtest` (event-study of the setup rules, ≈20 s), `mint ingest-earnings` / `mint ingest-results` + `mint hypotheses --registry iteration3|iteration4` (pre-registered tests), `mint opportunities [--all]`, `mint company KOTAKBANK [--json]`, `mint health`,
`mint discover "<event text>" [--source URL]`, `mint research KOTAKBANK`.
AI commands need a logged-in Claude Code CLI (`claude auth`); everything else works without it.

## What works today (iterations 1–8)

| Capability | Status |
|---|---|
| Universe from NSE index constituent files (NIFTY 50/100/500), fixture fallback labelled `fixture` | working, live |
| Daily OHLCV (Yahoo, split-adjusted, 2y) + NSE UDiFF bhavcopy (official, unadjusted) cross-check | working, live |
| Data-quality checks: OHLC consistency, gaps, duplicates, stale, extreme moves, source conflicts, holiday placeholder bars | working |
| Quarterly/annual statements (Yahoo), earnings dates + EPS consensus/surprise, market cap | working; gaps at source shown, not filled |
| Ratios with validity rules: margins, ROE, ROCE, D/E, interest cover, cash conversion, P/E, P/B, P/S, EV/EBITDA, FCF yield; TTM only on 4 consecutive quarters | working |
| NSE corporate announcements with dissemination timestamps, rule-based category + materiality, dedup | working, live |
| Technicals: SMA/EMA, Wilder RSI/ATR, MACD, swing pivots (no look-ahead), RS vs NIFTY, ADV | working |
| Setups: breakout from tight base, trend pullback → entry / stop / structural target / net R:R with Indian delivery costs | working |
| Transparent composite score (8 components, configurable weights, coverage, withheld below 50% coverage) | working |
| Relationship graph (verified NSE industry membership; AI hypotheses; traversal with path confidence) | working, v1 |
| Event → affected companies (`discover`) and grounded thesis review (`research`) via `claude -p` with JSON schema | working, live |
| Terminal UI (iteration 8): Markets (live indices, sector/stock treemap, movers, live wire), full-market Screener (query language, presets, ranges, column picker, CSV), Company (chart, stats, ecosystem, financials, news, technicals, AI brief), ecosystem Graph canvas with impact simulation, live News with ripple effects, Watchlist | working |
| Live data: NSE filings (30 s), 14 RSS feeds tagged to companies, live quotes for NIFTY Total Market (751), 139 indices, server-sent events | working (iteration 8) |
| Company ecosystem graph: AI-mapped suppliers, customers, competitors, partners, lessors, lenders and business units, resolved to NSE ids, stored as hypotheses with corroboration | working (iteration 8) |
| Event-study backtest of the live rules: causal (proven by tests), next-open entry, gap-aware exits, costs, same-date random/uptrend controls, month-clustered CIs, chronological splits, persisted runs, `/backtests` UI, evidence on every trade plan | working (iteration 2) |
| 10-year price history; index-constituent snapshots for future survivorship-safe universes | working (iteration 2) |
| Pre-registered hypothesis tests (momentum, 52w high, post-earnings drift, trend) with a panel engine, `/hypotheses` UI; score weights set from the evidence | working (iteration 3) |
| Point-in-time quarterly results from NSE XBRL (both eras, both bases, exchange timestamps), segment revenue mix, filings-first fundamentals with Yahoo reconciliation | working (iteration 4) |
| Pre-registered tests of the fundamental score components (H5–H8); evidence-driven weights; "unvalidated ranking" label | working (iteration 4) |
| NIFTY 500 prices + results XBRL; independent-universe tests with liquidity-matched controls; momentum and revenue-growth supported | working (iteration 5) |
| Pre-registered portfolio simulation (momentum, growth, combined) with costs and turnover; `/screen` of today's members; live NIFTY 500 universe | working (iteration 6) |
| Survivorship-safe universe, alerts/scheduling, forward paper tracking, bank metrics and balance sheet from XBRL, shareholding, segment→industry graph edges, sourced verification of ecosystem edges | **not yet** — see roadmap |

## Documentation
- `docs/research.md` — ecosystem survey, Bloomberg workflow analysis, component verdicts
- `docs/architecture.md` — module boundaries, data contracts, flows
- `docs/data-sources.md` — providers, coverage, licensing, limitations
- `docs/metrics.md`, `docs/strategies.md` — exact definitions of every metric and setup rule, and backtest evidence
- `docs/hypotheses.md` — pre-registered hypothesis registry and results
- `docs/testing.md` — test strategy, scenarios, known gaps
- `docs/roadmap.md`, `docs/decisions/` (ADRs), `CHANGELOG.md`, `CLAUDE.md` (agent instructions)

## Data terms
NSE data is owned by NSE; Yahoo data is for personal use. This tool is for personal, local, non-redistributed use.
Bind the server to localhost only. Charts by [TradingView Lightweight Charts](https://www.tradingview.com/) (Apache-2.0).
