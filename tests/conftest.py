import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """Fresh DuckDB file per test; all code paths resolve the DB through MINT_DB."""
    path = tmp_path / "test.duckdb"
    monkeypatch.setenv("MINT_DB", str(path))
    from mint.storage.db import init_db
    init_db(path)
    return path


@pytest.fixture()
def cfg():
    from mint.config import load_config
    return load_config()
