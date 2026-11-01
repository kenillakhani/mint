# Architecture

## Shape
A **modular monolith**: one Python package (`src/mint`) and one DuckDB file (`data/mint.duckdb`). Jobs run from the
CLI (cron-friendly), and the UI is a FastAPI app. There are no queues and no services. Each logical boundary below
is a package, and each one talks to its neighbours through the contracts in `core/models.py`,
`data/providers/base.py` and `storage/schema.sql`.

```
 NSE archives / NSE API / Yahoo           claude -p (CLI)
        │  data/providers/*  (adapters, polite HTTP, raw cache)       ai/claude_cli.py
        ▼                                                             ▲
 data/normalize.py  ──►  data/quality.py  (issues recorded, never silent)      │ ai/service.py (render → cache →
        ▼                                                             │   call → validate → log)
 storage/ (DuckDB: instruments, price_bars, corporate_actions, financials,    │ ai/tasks.py + prompts/*.vN.md
           earnings_events, announcements, market_snapshots, entities,         │
           relationships, analysis_snapshots, ai_calls, ingest_runs, data_issues,
           index_membership_history, backtest_runs, backtest_trades)
        ▼                                                             │
 analytics/ (pure functions: technicals, fundamentals, setups, risk, scoring)  │
        ▼                                                             │
 pipeline/ ingest.py · analyze.py · discover.py · research.py ───────────────┘
 backtest/ engine.py (same evaluate() as live, causal pivots) · metrics.py · runner.py · factors.py ·
           fundamental_features.py · hypothesis_runner.py · portfolio.py · portfolio_runner.py
        ▼
 web/ app.py (FastAPI: SPA host, live-hub lifespan, /lab Jinja pages) · api.py (JSON) · universe.py (read model)
 web-ui/ (React + Vite + TypeScript, Cytoscape, lightweight-charts) -> built into web/dist   cli.py (typer)
```

## Module responsibilities
| # | Responsibility | Where |
|---|---|---|
| 1 | Data acquisition | `data/providers/{nse,yahoo,news}.py`, `data/http.py` |
| 2 | Normalisation and validation | `data/normalize.py` (pure), `data/quality.py` |
| 3 | Storage and history | `storage/schema.sql`, `storage/db.py`, `storage/repo.py` |
| 4 | Instrument master | `instruments`, `index_membership` (`instrument_id = EXCHANGE:SYMBOL`, provider symbol map) |
| 5 | Fundamentals | `analytics/fundamentals.py` (source precedence: NSE filings > Yahoo; reconciliation); `data/xbrl_results.py` (filing parser) |
| 6 | News and events | `announcements` table (rule-classified). The `event_impact` AI task. Live: `live/` (LiveHub pollers, `data/live.duckdb`, ticker tagging) |
| 7 | Relationship graph | `graph/store.py` (`entities` and `relationships` tables, BFS traversal, evidence merge); company ecosystem graph: `graph/resolve.py` (entity resolution, canonical edges), `graph/query.py` (UI queries), `pipeline/company_graph.py` (`mint graph-build`) |
| 8 | Technical analysis | `analytics/technicals.py`, `analytics/setups.py` |
| 9 | Scoring and trade levels | `analytics/scoring.py`, `analytics/risk.py` |
| 10 | AI orchestration | `ai/` |
| 11 | Reports and UI | `web-ui/` (terminal SPA), `web/api.py` (JSON API), `web/universe.py` (flat per-stock read model), `web/app.py` (host + `/lab` research pages), `cli.py` |
| 12 | Scheduling and alerts | *not built*. Jobs are cron-able CLI commands |
| 13 | Testing and backtesting | `tests/`; `backtest/` (engine: causal signals, exits, controls; metrics: clustered CIs; runner: persistence) |

## Key design decisions (ADRs in `docs/decisions/`)
- 0001 Python modular monolith with DuckDB
- 0002 Data sources for milestone 1 (NSE official plus Yahoo secondary, with cross-check)
- 0003 AI through the Claude CLI behind a provider interface, sandboxed, with deterministic numbers
- 0004 Relationship graph in relational tables with a status ladder
- 0005 Server-rendered UI with vendored charts
- 0006 Transparent scoring and cost-aware reward/risk
- 0007 Event-study backtest with same-date controls
- 0008 Point-in-time fundamentals from NSE results XBRL
- 0009 Company ecosystem graph: AI-proposed counterparties, deterministic resolution, corroboration by merge
- 0010 Live data layer: LiveHub pollers, a separate live DuckDB store, deterministic ticker tagging

## Company ecosystem graph (ADR 0009)
`mint graph-build` asks the `company_graph` AI task, once per company, for its aliases, business units and
15-35 counterparties: suppliers, customers, contractors, lessors, lenders, technology providers, distributors,
competitors, substitutes, partners and investors. Each link has a sign, an importance and a confidence.
- **Inputs are grounded:** name, NSE industry, the latest filed segment mix and same-industry peers. Recent
  announcements are passed as `<untrusted>` text.
- **Resolution is deterministic** (`graph/resolve.py`). A claimed symbol counts only if it is in the
  `securities` / `instruments` / bhavcopy master, after NSE symbol changes. Otherwise the normalised name is
  matched exactly. Anything unmatched becomes an `org:<slug>` entity typed by the claimed kind. Units are
  `business_unit` entities (namespaced by parent), linked to the parent by `subsidiary_of`.
- **Edges are canonical hypotheses:** supplier→customer, lender→borrower, investor→investee; symmetric relations
  use sorted ids. When two builds produce the same edge, `merge_relationship` unions the evidence, and the
  number of distinct `focus:<id>` refs is the edge's corroboration. Rebuilding a company withdraws only its own
  evidence and its own aliases.
- **Reads:** `graph/query.py` provides `neighborhood` (business units at depth 0), `impact` (signed shock
  propagation, best path per node), `search` (names, symbols, aliases), `stats` and `built`.
- **Writes:** the AI call holds no DuckDB connection (`run_task(con=None)`). Writes happen serially in short
  transactions.

## Live data layer (ADR 0010)
`live/hub.py` `LiveHub` runs four independent daemon pollers:
- filings: NSE market-wide announcements
- news: 14 RSS feeds
- quotes: NSE `getIndicesData` for NIFTY TOTAL MKT, about 750 stocks
- indices: NSE `allIndices`

They write to `data/live.duckdb` through `live/store.py` `LiveStore`, which holds one process-wide connection with
a lock and a cursor per operation. Keeping it separate means the pollers never touch the main database's
single-writer lock.
- **Events:** the hub broadcasts JSON-ready events (`news` with only new items, `quotes`, `indices`, `status`) to
  `subscribe()` queues. `mint serve` starts it in-process (`app.state.hub`) and streams the events as SSE.
  `mint live [--once]` runs it from the CLI.
- **Reads from the main DB are short and read-only:** a 30-day filing seed on first start, and the tagger's name
  sources (`securities` from `mint ingest-master`, `instruments`, `entities.attrs.aliases`).
- **Tagging and classification:** `live/tagging.py` tags headlines with NSE symbols deterministically
  (precision-first rules, unit-tested traps) and classifies their topic. Filings keep the exchange classifier.
- **Not research data:** live rows are snapshots, not point-in-time history. Backtests never read them.

## Data contracts
- **Provenance on every fact row:** `source`, `retrieved_at`, `origin` (`live` | `fixture`). Also `source_ref` where useful.
- **Price basis is explicit:** `price_bars.adjustment` is `split_adjusted` (Yahoo `close`; `adj_close` also
  removes dividends) or `unadjusted` (NSE bhavcopy). Sources coexist, keyed by `(instrument_id, date, source)`.
- **Point-in-time:**
  - `financials.available_at` is the first earnings event after the period end, or NULL.
  - `announcements.disseminated_at` is the exchange dissemination time.
  - `analysis_snapshots` keeps every run, so "why was this flagged on date X" is answerable.
- **Missing is not zero:** analytics return `Metric(status=unavailable|undefined, reason=…)`. Payloads are stored
  as strict JSON with NaN converted to null.

## Terminal UI (iteration 8)
- `web-ui/` is a React single-page app (Markets, Screener, Company, Graph canvas, News, Watchlist). `npm run build`
  writes `src/mint/web/dist/`, which is committed so `mint serve` needs no Node. Design system: `web-ui/src/styles.css`
  after the Kailasio DESIGN.md (grey ground, white cards, hairline grids, pills, frosted sheets).
- `web/universe.py` builds one row per NSE equity: the latest analysis for the NIFTY 500 plus full-market bhavcopy
  statistics (split/bonus adjusted with parsed corporate actions; returns never span an unexplained price break;
  ETFs excluded via the `securities` master). Cached per database file mtime.
- `/api/stream` is server-sent events from the in-process `LiveHub` (news items, quote and index refreshes); the
  client overlays live quotes on the cached rows. Every endpoint falls back to stored data without the hub
  (`MINT_LIVE=0`, used by tests).
- Provenance stays in the data and API; the UI shows it once, where it matters (edge detail sheets, a "data notes"
  chip on company pages), instead of on every number. Fixture data would still be badged.

## Concurrency
DuckDB allows one read-write process at a time. Jobs open short connections per instrument, the web app opens
read-only connections per request, and `db._connect` retries for up to about 5 s on a lock. Good enough for a
single user. If it becomes a problem, move ingest writes to a staging file and swap atomically.

## Security
- The web server binds to 127.0.0.1.
- The AI subprocess runs with `--tools ""`, `--strict-mcp-config`, no session persistence and an empty temp
  working directory. It can only return JSON, which is then schema-validated.
- External text is wrapped in `<untrusted>` and the system prompt forbids following instructions inside it.
- No secrets are read or logged by MINT. Claude CLI authentication stays inside the CLI.
