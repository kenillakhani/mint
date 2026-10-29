# 0001: Python modular monolith on DuckDB

**Status:** accepted, 2026-10-29

## Context
The platform is single-user and local, with analytical queries over time series and moderate data volumes
(about 100–2,000 instruments × 10 years of daily bars, plus statements and filings). The quant ecosystem
(pandas, yfinance, vectorbt, qlib) is Python-first. The machine is an M4 with 16 GB RAM.

## Decision
- One Python 3.12 package with module boundaries (data, storage, analytics, graph, ai, pipeline, web).
- One DuckDB file. Jobs are CLI commands.
- No message queues, no microservices, no separate graph database.

## Consequences
- **Gains:** fast columnar analytics, zero operations, trivial backups (one file), SQL for ad-hoc research.
- **Costs:** one writer process at a time. We mitigate with short connections and lock retry.
- **Revisit when:** scheduled ingest and the UI contend in practice, or intraday data arrives. Options then are
  a staging file plus swap, or Postgres/Timescale.
