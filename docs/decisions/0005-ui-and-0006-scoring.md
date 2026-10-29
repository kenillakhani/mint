# 0005: Server-rendered UI with vendored charts

**Status:** accepted, 2026-10-29

- **Stack:** FastAPI, Jinja templates and a small inline JS layer: table sorting and a `/` command bar with
  Bloomberg-style mnemonics.
- **Charts:** TradingView lightweight-charts 4.2.3, vendored under `web/static/vendor`, with attribution
  displayed.
- **Why:** no Node build chain, works offline, dense tables are easy, and every page is testable with
  `TestClient`.
- **API:** JSON endpoints (`/api/...`) let a richer SPA be added later without touching analytics.
- Bound to 127.0.0.1.

# 0006: Transparent scoring and cost-aware reward/risk

**Status:** accepted, 2026-10-29

- **Score:** 8 interpretable components on documented linear scales, with config weights.
  - Missing components are excluded and coverage is shown.
  - The total is withheld below 50% coverage. That change came from finding a 7%-coverage stock scoring 52.
- **Not an ML model:** no ML score until a backtest shows a simple model adds value over these components.
- **R:R:** reward/risk on target 1, both gross and net of Indian delivery costs and slippage.
  - Stops and targets come only from the setup's structure. When no structure exists, the projection is
    labelled non-structural.
  - Levels are never adjusted to reach a threshold.
