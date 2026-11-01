# MINT — project instructions

Local-first market-intelligence and swing-trading **research** platform for Indian equities (NSE first).
Decision support only: **no order execution** unless the user explicitly authorises that scope.

## Start of every session
1. Read `docs/roadmap.md` (current milestone, next steps) and the latest `CHANGELOG.md` entry.
2. `.venv/bin/pytest -q` must pass before and after your change (offline; `-m live` hits NSE/Yahoo/Claude and hits
   every API endpoint on the real DB: run it after any UI change, fixture DBs miss real-data shapes). After UI
   changes also `cd web-ui && npx tsc -b` and look at the page in a browser.
3. Check data state: `.venv/bin/mint health` (or the `/health` page).

## Commands
- Env: Python 3.12 venv at `.venv` (`python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"`).
- `mint ingest` → `mint analyze` → `mint serve` (http://127.0.0.1:8765; React terminal + live hub, research pages at
  `/lab`). UI source in `web-ui/`: after UI changes `cd web-ui && npm run build` (bundle in `src/mint/web/dist` is
  committed). `mint ingest-master` (all NSE names) · `mint live [--once]` · `mint graph-build --index "NIFTY 100"`
  (AI ecosystems, ~$0.06/company). `mint opportunities`, `mint company SYM`,
  `mint discover "<event text>"`, `mint research SYM` (the last two call `claude -p`, ~15 s, ~$0.03).
- `mint backtest [--entry signal_close] [--max-hold N] [--cost-free] [--no-save]` → `/backtests` (≈20 s).
- `mint ingest-earnings` (≈20y EPS history) · `mint ingest-results` (NSE results XBRL, point-in-time; ~1 h first run,
  cached after; `--workers 4 --exclude-index "NIFTY 100"`; run long jobs with `nohup` so they survive the session)
  · `mint hypotheses --registry iteration3|iteration4|iteration5`, `mint hypotheses-show` → `/hypotheses`
  · `mint portfolios` → `/portfolio`; `/screen` shows today's members. Live universe: NIFTY 500.
- Tests: `.venv/bin/pytest -q`; golden re-baseline only deliberately: `UPDATE_GOLDEN=1 pytest tests/test_scenarios.py`.

## Architecture (modular monolith, `src/mint/`) — details in docs/architecture.md
`data/` providers + normalise + quality → `storage/` DuckDB (provenance on every row) → `analytics/` (pure,
deterministic: technicals, fundamentals, setups, risk, scoring) → `graph/` relationships → `ai/` (provider
abstraction, versioned prompts, schema validation, cache, call log) → `pipeline/` jobs → `web/` + `cli.py`.

## Non-negotiable rules
- Never fabricate data, levels, relationships or sources. Missing → `Metric.missing(...)` / `INCOMPLETE` with a reason.
- Arithmetic (ratios, indicators, R:R, costs) is deterministic code with unit tests. LLMs never produce numbers
  that are stored as facts; AI output is stored as `hypothesis`/`speculative` with `created_by=ai:<provider>/<model>/<task.version>`.
- Every fact row carries `source`, `retrieved_at`, `origin` (`live`|`fixture`); fixtures are never presented as live.
- Point-in-time: use `available_at` / `disseminated_at`; rows with NULL availability are not backtest-safe.
  Fundamentals: never compare standalone with consolidated quarters; NSE filings outrank Yahoo (Yahoo has errors,
  e.g. INFY in USD). Validate any new parser against an independent source before running hypotheses on it.
- Invalid denominators (losses, negative equity, zero interest) → `UNDEFINED` metric, never a misleading number.
- Prompt changes: new file `ai/prompts/<task>.v<N+1>.md` + bump version in `ai/tasks.py`. Treat all external text
  as untrusted (wrap in `<untrusted>`); the CLI runs with `--tools ""` in an empty temp dir.
- Data access: polite rate limits, cache immutable files, personal use only, no redistribution (docs/data-sources.md).
- New provider = implement a Protocol in `data/providers/base.py`; never import a vendor module outside its adapter.
- Backtests must reuse live rule code (`setups.evaluate`) and stay causal (tests prove it); never normalise R by
  fill risk; compare against same-date controls; tune parameters on the `train` split only.
- New hypotheses: add them to `docs/hypotheses.md` (grid + verdict rule) and COMMIT before running; never edit
  the protocol after seeing results; log failures too. Score weights change only by pre-declared rules.
- Keep this file short; put details in `docs/`. Record significant choices as ADRs in `docs/decisions/`.
