"""Read-only DuckDB access plus contract introspection.

The DB file is produced by Track A (ingest). Everything here opens it read-only so the
file can be swapped underneath a running API/MCP server without locks or restarts.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import duckdb

from .settings import db_path


class DBNotFound(RuntimeError):
    """The DuckDB file does not exist yet (Track A has not delivered / stub not built)."""


# The agreed contract (HACK_DAY_SPLIT_PLAN.md, section "The contract").
# Columns listed as required must exist; `optional` columns are used when present.
CONTRACT: dict[str, dict[str, list[str]]] = {
    "raw.minutes_docs": {"required": ["council_name", "file_text"], "optional": []},
    "raw.decision_docs": {"required": ["council_name", "file_text"], "optional": []},
    "raw.councillors": {"required": ["council_id", "raw_name", "raw_party"], "optional": []},
    "core.meetings": {
        "required": ["meeting_key", "council_name", "meeting_name", "date", "doc_count"],
        "optional": ["date_method", "source_url"],
    },
    "core.decisions": {
        "required": ["decision_key", "council_name", "date", "doc_count"],
        "optional": ["date_method", "source_url"],
    },
    "core.memberships": {
        "required": ["council", "person_name", "party_raw", "party_norm", "is_vacancy"],
        "optional": [],
    },
    "core.doc_texts": {
        "required": ["doc_key", "meeting_key", "council_name", "file_text"],
        "optional": ["source_url", "decision_key"],
    },
}


@contextmanager
def connect() -> Iterator[duckdb.DuckDBPyConnection]:
    path = db_path()
    if not path.exists():
        raise DBNotFound(
            f"DuckDB file not found at {path}. Build the stub with `make stub` "
            "or point COUNCILGRAPH_DUCKDB_PATH at the real artifact."
        )
    con = duckdb.connect(str(path), read_only=True)
    try:
        yield con
    finally:
        con.close()


def table_columns(con: duckdb.DuckDBPyConnection, qualified: str) -> list[str]:
    schema, table = qualified.split(".", 1)
    rows = con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = ? AND table_name = ? ORDER BY ordinal_position",
        [schema, table],
    ).fetchall()
    return [r[0] for r in rows]


def has_table(con: duckdb.DuckDBPyConnection, qualified: str) -> bool:
    return bool(table_columns(con, qualified))


def has_column(con: duckdb.DuckDBPyConnection, qualified: str, column: str) -> bool:
    return column in table_columns(con, qualified)


def row_count(con: duckdb.DuckDBPyConnection, qualified: str) -> int:
    # `qualified` only ever comes from CONTRACT keys, never from a caller.
    return con.execute(f"SELECT count(*) FROM {qualified}").fetchone()[0]


def contract_report(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    """Check the open DB against the agreed contract. Used by /health and the data_status tool."""
    tables: dict[str, Any] = {}
    ok = True
    for name, spec in CONTRACT.items():
        cols = table_columns(con, name)
        present = bool(cols)
        missing = [c for c in spec["required"] if c not in cols] if present else spec["required"]
        absent_optional = [c for c in spec["optional"] if c not in cols]
        if not present or missing:
            ok = False
        tables[name] = {
            "present": present,
            "row_count": row_count(con, name) if present else 0,
            "missing_required": missing,
            "absent_optional": absent_optional,
        }
    return {"contract_ok": ok, "tables": tables}
