# 0011: Terminal UI rewrite (React SPA, live stream, ecosystem canvas)

Date: 2026-11-01 · Status: accepted

## Context
The server-rendered Jinja UI (ADR 0005) was a set of static pages. The user wanted a Bloomberg-style terminal:
every filter, sort and search; news the moment it lands; and a canvas showing how one company affects every company
connected to it. Provenance text printed beside every number made pages hard to read.

## Decision
- **React + Vite + TypeScript SPA** in `web-ui/`, built into `src/mint/web/dist` and committed, so `mint serve`
  needs no Node. FastAPI serves the bundle, a JSON API (`web/api.py`) and server-sent events (`/api/stream`).
- **Design system** after the user's Kailasio DESIGN.md: grey ground, white cards for anything touchable, 1px hairline
  data grids, 40px pills, frosted sheets for overlays, one orange dot. Dense data uses the hairline-grid rule.
- **Read model** `web/universe.py`: one flat row per NSE equity (analysis payloads for the NIFTY 500 plus adjusted
  full-market bhavcopy statistics), cached by DB mtime and overlaid with live quotes on the client.
- **Ecosystem canvas** (Cytoscape): an "ecosystem" preset layout places suppliers left, customers right, competitors
  below and partners/owners above the focus; business units fold into the parent by default; a force layout serves
  2-hop exploration. "What if it booms / gets hit" runs `graph.query.impact` (shallowest signed path per node).
- **Provenance where it matters**: the data and API keep every source field; the UI shows AI-mapped status and
  confidence in the edge detail sheet, data-quality flags behind one "data notes" chip, and fixture data badged.
- Research pages (backtests, hypotheses, portfolio, paper, data health) stay server-rendered under `/lab`, restyled.

## Consequences
- A Node toolchain is needed to change the UI (not to run it). The bundle (~300 KB gzip) is in git.
- The old `/overview`, `/opportunities`, `/discover` and Jinja company pages are gone; old paths redirect.
- Live features depend on undocumented NSE endpoints (ADR 0010); everything degrades to stored data.
