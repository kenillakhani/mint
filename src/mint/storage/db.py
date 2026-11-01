"""DuckDB access.

DuckDB allows one read-write process per file. We therefore open short-lived connections per
operation (ingest job, web request) instead of holding one open for the process lifetime, and retry
briefly when another process holds the write lock.
"""

from __future__ import annotations

import random
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import duckdb

from mint.config import db_path

SCHEMA_VERSION = "1"
_SCHEMA_FILE = Path(__file__).with_name("schema.sql")


_BUSY = ("lock", "already attached", "unique file handle conflict", "resource in use")


def _busy(e: Exception) -> bool:
    """Another process holds the write lock, or another thread of this process is opening the same file."""
    return isinstance(e, duckdb.IOException) or any(m in str(e).lower() for m in _BUSY)


def _connect(path: Path, read_only: bool, wait_seconds: float = 5.0) -> duckdb.DuckDBPyConnection:
    """Retry with capped exponential backoff and jitter while the database is busy, up to `wait_seconds`."""
    deadline = time.monotonic() + wait_seconds
    delay, last = 0.1, None
    while True:
        try:
            return duckdb.connect(str(path), read_only=read_only)
        except duckdb.Error as e:
            if not _busy(e):
                raise
            last = e
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Could not open database {path} within {wait_seconds:.0f}s: {last}")
        time.sleep(min(delay, max(0.0, deadline - time.monotonic())) * random.uniform(0.7, 1.3))
        delay = min(delay * 2, 2.0)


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
def connect(read_only: bool = False, path: Path | None = None,
            wait_seconds: float = 5.0) -> Iterator[duckdb.DuckDBPyConnection]:
    """Short-lived connection. Long batch jobs whose writes must not be lost (paid AI results) pass a larger
    `wait_seconds` so they outlast another process's brief lock."""
    path = path or db_path()
    if not path.exists():
        if read_only:
            raise FileNotFoundError(f"Database {path} not found. Run `mint ingest` (or `mint init`) first.")
        init_db(path)
    con = _connect(path, read_only=read_only, wait_seconds=wait_seconds)
    try:
        yield con
    finally:
        con.close()
