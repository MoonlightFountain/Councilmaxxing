"""Graph backend seam (build plan section 4).

The two graph tools are ALWAYS registered in server.py. Whether they can answer is decided here,
at request time, from GRAPH_URL - so the same deployed code runs "graph-off" and "graph-on" and
client tool caches never differ between modes.

Nothing in this file assumes the graph's internal shape. When the teammate's backend lands, either
  (a) expose two JSON endpoints matching the contract below, or
  (b) replace the bodies of `find_connections` / `trace_decision` with a direct driver call
      (neo4j / gremlin / whatever) returning the same dict shapes.

Optional: set GRAPH_TOKEN and the adapter sends `Authorization: Bearer <token>`.
A reference implementation of the contract lives in scripts/mock_graph.py (run it, point GRAPH_URL at it).

HTTP contract (what this adapter calls when GRAPH_URL is set):
  GET {GRAPH_URL}/connections?entity_type=<council|meeting|committee|person|decision|document>&entity_id=<id>&depth=<1|2>
      -> {"nodes": [{"id", "type", "label"}], "edges": [{"from", "to", "type"}]}
  GET {GRAPH_URL}/trace/decision/{decision_id}
      -> {"path": [{"id", "type", "label"}], "attendees": [..], "edges": [...]}
"""

from __future__ import annotations

import os
from typing import Any

import httpx

UNAVAILABLE_HINT = (
    "connection tracing requires the graph backend, which is not configured on this server; "
    "document search, meetings, decisions and text tools still work."
)
TIMEOUT = 15.0
ENTITY_TYPES = ("council", "committee", "meeting", "decision", "document", "person")


def graph_url() -> str | None:
    """Read at request time, never at import time (plan section 4)."""
    url = os.environ.get("GRAPH_URL", "").strip().rstrip("/")
    return url or None


def available() -> bool:
    return graph_url() is not None


def _unavailable() -> dict[str, Any]:
    return {"available": False, "hint": UNAVAILABLE_HINT}


def _headers() -> dict[str, str]:
    token = os.environ.get("GRAPH_TOKEN", "").strip()
    return {"Authorization": f"Bearer {token}"} if token else {}


def _get(path: str, **params: Any) -> dict[str, Any]:
    url = graph_url()
    assert url
    try:
        r = httpx.get(f"{url}{path}", params={k: v for k, v in params.items() if v is not None},
                      headers=_headers(), timeout=TIMEOUT)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        return {"available": True, "error": f"graph backend error: {e.__class__.__name__}: {e}"}


def find_connections(entity_type: str, entity_id: str | int, depth: int = 1) -> dict[str, Any]:
    if not available():
        return _unavailable()
    depth = max(1, min(int(depth), 2))
    data = _get("/connections", entity_type=entity_type, entity_id=str(entity_id), depth=depth)
    if "error" in data:
        return data
    return {"available": True, "entity": {"type": entity_type, "id": str(entity_id)}, "depth": depth,
            "nodes": data.get("nodes", []), "edges": data.get("edges", [])}


def trace_decision(decision_id: str | int) -> dict[str, Any]:
    if not available():
        return _unavailable()
    data = _get(f"/trace/decision/{decision_id}")
    if "error" in data:
        return data
    return {"available": True, "decision_id": str(decision_id), "path": data.get("path", []),
            "attendees": data.get("attendees", []), "edges": data.get("edges", [])}
