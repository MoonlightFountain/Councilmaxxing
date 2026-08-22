"""Paths and configuration. No secrets live here - P0 needs none."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
ARTIFACTS_DIR = ROOT / "artifacts"
DEMO_DIR = ARTIFACTS_DIR / "demo"
DEFAULT_DB_PATH = ARTIFACTS_DIR / "councilgraph.duckdb"

# Usable text = at least this many trimmed characters (config/metrics.yaml, text_coverage_rate).
USABLE_TEXT_MIN_CHARS = 100

# Evidence window around a matched term (HACK_DAY_SPLIT_PLAN B2).
EVIDENCE_CHARS_BEFORE = 300
EVIDENCE_CHARS_AFTER = 500


def db_path() -> Path:
    """DuckDB file location. Override with COUNCILGRAPH_DUCKDB_PATH (used by tests and integration)."""
    raw = os.environ.get("COUNCILGRAPH_DUCKDB_PATH", "").strip()
    return Path(raw).expanduser() if raw else DEFAULT_DB_PATH
