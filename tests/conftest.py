import os
from pathlib import Path

import pytest

from scripts.make_stub_db import build


@pytest.fixture(scope="session", autouse=True)
def stub_db(tmp_path_factory) -> Path:
    """Build the stub DuckDB once per test session and point the service at it."""
    path = tmp_path_factory.mktemp("db") / "councilgraph.duckdb"
    build(path)
    os.environ["COUNCILGRAPH_DUCKDB_PATH"] = str(path)
    return path
