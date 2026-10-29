"""DuckDB access.

DuckDB allows one read-write process per file. We therefore open short-lived connections per
operation (ingest job, web request) instead of holding one open for the process lifetime, and retry
briefly when another process holds the write lock.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import duckdb

from mint.config import db_path

SCHEMA_VERSION = "1"
_SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def _connect(path: Path, read_only: bool, attempts: int = 20) -> duckdb.DuckDBPyConnection:
    last: Exception | None = None
    for _ in range(attempts):
        try:
            return duckdb.connect(str(path), read_only=read_only)
        except duckdb.IOException as e:  # lock held by another process
            last = e
            time.sleep(0.25)
    raise RuntimeError(f"Could not open database {path}: {last}")


def init_db(path: Path | None = None) -> Path:
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = _connect(path, read_only=False)
    try:
        con.execute(_SCHEMA_FILE.read_text())
        con.execute(
            "INSERT OR REPLACE INTO schema_meta VALUES ('schema_version', ?)", [SCHEMA_VERSION]
        )
    finally:
        con.close()
    return path


@contextmanager
def connect(read_only: bool = False, path: Path | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
    path = path or db_path()
    if not path.exists():
        if read_only:
            raise FileNotFoundError(f"Database {path} not found. Run `mint ingest` (or `mint init`) first.")
        init_db(path)
    con = _connect(path, read_only=read_only)
    try:
        yield con
    finally:
        con.close()
