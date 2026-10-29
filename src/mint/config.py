"""Configuration loading: config/default.yaml deep-merged with optional config/local.yaml.

Secrets never live in these files; providers read credentials from environment variables.
"""

from __future__ import annotations

import copy
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(os.environ.get("MINT_ROOT", Path(__file__).resolve().parents[2]))
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = Path(os.environ.get("MINT_DATA_DIR", PROJECT_ROOT / "data"))


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    cfg = yaml.safe_load((CONFIG_DIR / "default.yaml").read_text())
    local = CONFIG_DIR / "local.yaml"
    if local.exists():
        cfg = _deep_merge(cfg, yaml.safe_load(local.read_text()) or {})
    return cfg


def db_path() -> Path:
    return Path(os.environ.get("MINT_DB", DATA_DIR / "mint.duckdb"))
