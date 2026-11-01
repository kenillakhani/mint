"""Read/write helpers over the DuckDB schema. All writes are idempotent upserts keyed by primary keys."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import duckdb
import pandas as pd

from mint.core.models import Instrument, Provenance


def _upsert(con: duckdb.DuckDBPyConnection, table: str, df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    con.register("_incoming", df)
    try:
        con.execute(f"INSERT OR REPLACE INTO {table} BY NAME SELECT * FROM _incoming")
    finally:
        con.unregister("_incoming")
    return len(df)


def _prov_cols(df: pd.DataFrame, prov: Provenance) -> pd.DataFrame:
    df = df.copy()
    df["source"] = prov.source
    df["retrieved_at"] = prov.retrieved_at
    df["origin"] = prov.origin.value
    return df


def upsert_instruments(con, instruments: list[Instrument], prov: Provenance, index_name: str | None = None) -> int:
    rows = pd.DataFrame([{**i.model_dump(exclude={"provider_symbols"}),
                          "provider_symbols": json.dumps(i.provider_symbols)} for i in instruments])
    n = _upsert(con, "instruments", _prov_cols(rows, prov))
    if index_name:
        con.execute("DELETE FROM index_membership WHERE index_name = ?", [index_name])
        mem = pd.DataFrame({"index_name": index_name, "instrument_id": [i.instrument_id for i in instruments]})
        _upsert(con, "index_membership", _prov_cols(mem, prov))
        hist = mem.assign(snapshot_date=prov.retrieved_at.date(), source=prov.source)
        _upsert(con, "index_membership_history", hist)
    return n


def upsert_bars(con, instrument_id: str, bars: pd.DataFrame, adjustment: str, prov: Provenance,
                replace_history: bool = True) -> int:
    """replace_history: a full-history re-fetch replaces the provider's rows from its first date onward, because
    adjusted series change retroactively. Set False when appending single sessions (e.g. bhavcopy)."""
    if bars.empty:
        return 0
    df = bars.copy()
    df["instrument_id"] = instrument_id
    df["adjustment"] = adjustment
    if "adj_close" not in df.columns:
        df["adj_close"] = None
    cols = ["instrument_id", "date", "open", "high", "low", "close", "adj_close", "volume", "adjustment"]
    if replace_history:
        con.execute("DELETE FROM price_bars WHERE instrument_id = ? AND source = ? AND date >= ?",
                    [instrument_id, prov.source, df["date"].min()])
    return _upsert(con, "price_bars", _prov_cols(df[cols], prov))


def upsert_actions(con, instrument_id: str, actions: pd.DataFrame, prov: Provenance) -> int:
    if actions.empty:
        return 0
    df = actions.copy()
    df["instrument_id"] = instrument_id
    return _upsert(con, "corporate_actions", _prov_cols(df, prov))


def upsert_financials(con, instrument_id: str, fin: pd.DataFrame, prov: Provenance) -> int:
    if fin.empty:
        return 0
    df = fin.copy()
    df["instrument_id"] = instrument_id
    df["available_at"] = pd.to_datetime(df["available_at"], utc=True)
    return _upsert(con, "financials", _prov_cols(df, prov))


def upsert_earnings(con, instrument_id: str, earnings: pd.DataFrame, prov: Provenance) -> int:
    if earnings.empty:
        return 0
    df = earnings.copy()
    df["instrument_id"] = instrument_id
    return _upsert(con, "earnings_events", _prov_cols(df, prov))


def insert_snapshot(con, instrument_id: str, snap: dict, prov: Provenance) -> int:
    if not snap:
        return 0
    df = pd.DataFrame([{"instrument_id": instrument_id, "as_of": prov.retrieved_at, **snap}])
    return _upsert(con, "market_snapshots", _prov_cols(df, prov))


def upsert_announcements(con, instrument_id: str | None, ann: pd.DataFrame, prov: Provenance) -> int:
    if ann.empty:
        return 0
    df = ann.copy()
    df["instrument_id"] = instrument_id
    return _upsert(con, "announcements", _prov_cols(df, prov))


def record_issues(con, run_id: str, instrument_id: str | None, issues: list[dict]) -> None:
    if not issues:
        return
    df = pd.DataFrame(issues)
    df["run_id"], df["instrument_id"], df["detected_at"] = run_id, instrument_id, datetime.now(timezone.utc)
    con.register("_issues", df)
    con.execute("INSERT INTO data_issues BY NAME SELECT * FROM _issues")
    con.unregister("_issues")


def start_run(con, run_id: str, job: str, provider: str) -> None:
    con.execute("INSERT INTO ingest_runs (run_id, job, provider, started_at, status) VALUES (?, ?, ?, ?, 'running')",
                [run_id, job, provider, datetime.now(timezone.utc)])


def finish_run(con, run_id: str, status: str, ok: int, failed: int, message: str = "") -> None:
    con.execute("UPDATE ingest_runs SET finished_at = ?, status = ?, items_ok = ?, items_failed = ?, message = ? "
                "WHERE run_id = ?", [datetime.now(timezone.utc), status, ok, failed, message[:2000], run_id])


# ---------------------------------------------------------------- reads
def instruments(con, index_name: str | None = None) -> list[Instrument]:
    q = "SELECT i.* FROM instruments i"
    params: list = []
    if index_name:
        q += " JOIN index_membership m USING (instrument_id) WHERE m.index_name = ?"
        params.append(index_name)
    df = con.execute(q + " ORDER BY i.symbol", params).df()
    out = []
    for r in df.to_dict("records"):
        r = {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in r.items()}   # SQL NULL -> None
        r["provider_symbols"] = json.loads(r["provider_symbols"]) if r.get("provider_symbols") else {}
        out.append(Instrument(**{k: r[k] for k in Instrument.model_fields if k in r}))
    return out


def instrument(con, instrument_id: str) -> Instrument | None:
    for i in instruments(con):
        if i.instrument_id == instrument_id:
            return i
    return None


def bars(con, instrument_id: str, source: str = "yahoo") -> pd.DataFrame:
    df = con.execute("SELECT date, open, high, low, close, adj_close, volume FROM price_bars "
                     "WHERE instrument_id = ? AND source = ? ORDER BY date", [instrument_id, source]).df()
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"]).dt.date
    return df


def financials(con, instrument_id: str) -> pd.DataFrame:
    return con.execute("SELECT * FROM financials WHERE instrument_id = ? ORDER BY period_end", [instrument_id]).df()


def earnings(con, instrument_id: str) -> pd.DataFrame:
    return con.execute("SELECT * FROM earnings_events WHERE instrument_id = ? ORDER BY event_time", [instrument_id]).df()


def latest_snapshot(con, instrument_id: str) -> dict:
    df = con.execute("SELECT * FROM market_snapshots WHERE instrument_id = ? ORDER BY as_of DESC LIMIT 1",
                     [instrument_id]).df()
    return df.iloc[0].to_dict() if not df.empty else {}


def announcements(con, instrument_id: str | None = None, limit: int = 50, min_materiality: str | None = None) -> pd.DataFrame:
    q, params = "SELECT * FROM announcements WHERE 1=1", []
    if instrument_id:
        q += " AND instrument_id = ?"
        params.append(instrument_id)
    if min_materiality == "medium":
        q += " AND materiality IN ('high', 'medium')"
    elif min_materiality == "high":
        q += " AND materiality = 'high'"
    q += " ORDER BY disseminated_at DESC NULLS LAST LIMIT ?"
    params.append(limit)
    return con.execute(q, params).df()


def _json_safe(x):
    """NaN/inf -> None so stored payloads are strict JSON (missing stays missing, never a fake number)."""
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    if isinstance(x, dict):
        return {k: _json_safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_json_safe(v) for v in x]
    if x is pd.NaT:
        return None
    return x


def save_analysis(con, instrument_id: str, as_of, status: str, score: float | None, payload: dict) -> None:
    body = json.dumps(_json_safe(payload), default=str, allow_nan=False)
    con.execute("INSERT INTO analysis_snapshots VALUES (?, ?, ?, ?, ?, ?)",
                [instrument_id, as_of, datetime.now(timezone.utc), status, score, body])


def latest_analyses(con) -> list[dict]:
    df = con.execute("""
        SELECT instrument_id, as_of, computed_at, status, score, payload FROM analysis_snapshots
        QUALIFY row_number() OVER (PARTITION BY instrument_id ORDER BY computed_at DESC) = 1
    """).df()
    return [{**r, "payload": json.loads(r["payload"])} for r in df.to_dict("records")]


def analysis_history(con, instrument_id: str, limit: int = 30) -> pd.DataFrame:
    return con.execute("SELECT as_of, computed_at, status, score FROM analysis_snapshots WHERE instrument_id = ? "
                       "ORDER BY computed_at DESC LIMIT ?", [instrument_id, limit]).df()


def upsert_securities(con, sec: pd.DataFrame, prov: Provenance) -> int:
    """Securities master rows (data.normalize.SECURITY_COLUMNS). Idempotent on symbol."""
    return _upsert(con, "securities", _prov_cols(sec, prov))
