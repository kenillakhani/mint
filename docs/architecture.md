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
 web/ (FastAPI + Jinja + vendored lightweight-charts)   cli.py (typer)
```

## Module responsibilities
| # | Responsibility | Where |
|---|---|---|
| 1 | Data acquisition | `data/providers/{nse,yahoo}.py`, `data/http.py` |
| 2 | Normalisation and validation | `data/normalize.py` (pure), `data/quality.py` |
| 3 | Storage and history | `storage/schema.sql`, `storage/db.py`, `storage/repo.py` |
| 4 | Instrument master | `instruments`, `index_membership` (`instrument_id = EXCHANGE:SYMBOL`, provider symbol map) |
| 5 | Fundamentals | `analytics/fundamentals.py` (source precedence: NSE filings > Yahoo; reconciliation); `data/xbrl_results.py` (filing parser) |
| 6 | News and events | `announcements` table (rule-classified). The `event_impact` AI task |
| 7 | Relationship graph | `graph/store.py` (`entities` and `relationships` tables, BFS traversal) |
| 8 | Technical analysis | `analytics/technicals.py`, `analytics/setups.py` |
| 9 | Scoring and trade levels | `analytics/scoring.py`, `analytics/risk.py` |
| 10 | AI orchestration | `ai/` |
| 11 | Reports and UI | `web/`, `cli.py` |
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
