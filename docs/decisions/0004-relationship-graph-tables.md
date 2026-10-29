# 0004: Relationship graph as relational tables with a status ladder

**Status:** accepted, 2026-10-29

## Decision
- **Storage:** `entities` and `relationships` tables in DuckDB.
- **Each edge carries:** type, impact direction, status (`verified` > `hypothesis` > `speculative`),
  confidence, importance, horizon, segment, conditions, evidence JSON, `created_by`, and timestamps.
- **Traversal:** Python BFS, at most 3 hops. Reports path confidence (product of edge confidences), the weakest
  status and net direction.
- **Verified edges** come only from sourced facts. Today that is NSE industry membership.
- **AI-proposed edges** are never auto-promoted.

## Alternatives
- Neo4j / Kùzu / DuckPGQ: unnecessary at thousands of nodes and shallow traversals, and an extra dependency.
  Revisit if queries become path-heavy.

## Known limitation (observed in the first live run)
Industry membership edges are too coarse. Every Capital Goods company inherits a railway event equally. Fixing
this needs company→segment edges carrying `importance` (the revenue share), which is roadmap iteration 3.
