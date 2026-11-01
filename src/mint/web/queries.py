"""Read-side queries shared by the web UI and the CLI."""

from __future__ import annotations

from mint.storage.db import connect


def health_summary() -> dict:
    with connect(read_only=True) as con:
        runs = con.execute("SELECT run_id, job, status, started_at, finished_at, items_ok, items_failed, message "
                           "FROM ingest_runs ORDER BY started_at DESC LIMIT 10").df().to_dict("records")
        sources = con.execute("""
            SELECT 'price_bars' AS dataset, source, origin, count(*) AS rows, count(DISTINCT instrument_id) AS instruments,
                   max(date)::VARCHAR AS latest, max(retrieved_at) AS retrieved FROM price_bars GROUP BY source, origin
            UNION ALL
            SELECT 'financials', source, origin, count(*), count(DISTINCT instrument_id), max(period_end)::VARCHAR,
                   max(retrieved_at) FROM financials GROUP BY source, origin
            UNION ALL
            SELECT 'earnings_events', source, origin, count(*), count(DISTINCT instrument_id), max(event_time)::VARCHAR,
                   max(retrieved_at) FROM earnings_events GROUP BY source, origin
            UNION ALL
            SELECT 'announcements', source, origin, count(*), count(DISTINCT instrument_id), max(disseminated_at)::VARCHAR,
                   max(retrieved_at) FROM announcements GROUP BY source, origin
            UNION ALL
            SELECT 'instruments', source, origin, count(*), count(*), NULL, max(retrieved_at) FROM instruments
            GROUP BY source, origin
            ORDER BY 1, 2
        """).df().to_dict("records")
        last_run = runs[0]["run_id"] if runs else None
        issues = con.execute("""
            SELECT severity, check_name, count(*) AS n, any_value(instrument_id) AS example, any_value(detail) AS detail
            FROM data_issues WHERE run_id = ? GROUP BY severity, check_name
            ORDER BY CASE severity WHEN 'error' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, n DESC
        """, [last_run]).df().to_dict("records") if last_run else []
        ai = con.execute("SELECT task, status, count(*) AS n, round(sum(cost_usd), 4) AS cost_usd, "
                         "max(started_at) AS last FROM ai_calls GROUP BY task, status ORDER BY task").df().to_dict("records")
        graph = con.execute("SELECT status, created_by, count(*) AS n FROM relationships GROUP BY status, created_by "
                            "ORDER BY n DESC").df().to_dict("records")
    from mint.storage.repo import _json_safe  # NULLs arrive from pandas as NaN floats; templates expect None
    return _json_safe({"runs": runs, "sources": sources, "issues": issues, "ai_calls": ai, "graph": graph})
