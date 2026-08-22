"""MCP transport over the same service layer (FastMCP, stdio by default).

Run (stdio, Claude Desktop / Claude Code):  uv run python -m councilgraph.mcp_server
Run (HTTP):  uv run fastmcp run councilgraph/mcp_server.py --transport http --port 8000
"""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from . import service
from .db import DBNotFound
from .models import CouncilNotFoundError

mcp = FastMCP(
    "councilgraph",
    instructions=(
        "CouncilGraph: governed, evidence-backed answers about UK local councils from a local "
        "DuckDB. Use list_councils to find a council name, party_composition for observed seats "
        "by party, activity_summary for fan-out-correct meeting/decision counts, and find_signals "
        "for candidate cuts/closures with the exact source excerpt. Results are machine candidates "
        "with caveats - quote the excerpt and source_url, never present a candidate as a fact."
    ),
)


def _run(fn, *args, **kwargs) -> Any:
    try:
        result = fn(*args, **kwargs)
    except service.CouncilNotFound as e:
        return CouncilNotFoundError(query=e.query, candidates=e.candidates).model_dump()
    except DBNotFound as e:
        return {"error": "database_unavailable", "detail": str(e)}
    except ValueError as e:
        return {"error": "invalid_argument", "detail": str(e)}
    return result.model_dump()


@mcp.tool
def list_councils(q: str = "") -> dict:
    """List councils present in the CouncilGraph database, optionally filtered by substring.

    Use the returned name verbatim as `council` in the other tools.
    """
    return _run(service.list_councils, q or None)


@mcp.tool
def party_composition(council: str) -> dict:
    """Observed party composition for one council: seats by normalised party, vacancies,
    and the count of memberships whose party label could not be resolved.

    This is the latest observed membership snapshot, not a tenure history.
    """
    return _run(service.party_composition, council)


@mcp.tool
def activity_summary(council: str = "") -> dict:
    """Distinct meeting count, distinct decision count, attached document count and
    text-coverage rate, for one council (or all councils when `council` is empty).

    Counts are canonical entities, not document rows (one meeting can have 60+ documents).
    """
    return _run(service.activity_summary, council or None)


@mcp.tool
def find_signals(term_group: str = "all", council: str = "", limit: int = 20) -> dict:
    """Find candidate cut / closure / restructuring signals in council documents.

    term_group: all | proposed_reduction | proposed_closure | service_restructuring
                (aliases: cuts, closure, reduction, restructuring)
    Each signal carries signal_type, the exact excerpt (300 chars before / 500 after the
    matched term), meeting, date, source_url and status="machine_candidate". Negative
    context ("avoid cuts", "no reduction", "risk of closure") is excluded and counted.
    """
    return _run(service.find_signals, term_group, council or None, limit)


@mcp.tool
def data_status() -> dict:
    """Health check: which DuckDB file is loaded, whether it satisfies the agreed table
    contract, row counts per table and number of councils covered."""
    return _run(service.data_status)


if __name__ == "__main__":
    mcp.run()
