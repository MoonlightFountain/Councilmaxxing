"""Reference implementation of the graph-backend contract consumed by gateway/graph.py.

Both teams can test against this independently:
    uv run python -m scripts.mock_graph            # serves http://127.0.0.1:8090
    GRAPH_URL=http://127.0.0.1:8090 PORT=8765 uv run python gateway/server.py

Replace the in-memory data with real graph queries and keep the response shapes - that is the
whole integration. IDs are Council Gateway IDs (council_id, meeting_id, decision_id, document_id)
so values returned by the document tools can be passed straight into the graph tools.
"""

from __future__ import annotations

import os

import uvicorn
from fastapi import FastAPI, HTTPException, Query

app = FastAPI(title="mock graph backend", version="0.1")

# --- tiny in-memory graph around one real Hackney meeting (ids are real Council Gateway ids)
NODES = {
    "council:177": {"id": "177", "type": "council", "label": "Hackney"},
    "committee:4412": {"id": "4412", "type": "committee", "label": "Cabinet"},
    "meeting:107761": {"id": "107761", "type": "meeting", "label": "Cabinet - Monday 26 January 2026 6.00 pm"},
    "decision:90001": {"id": "90001", "type": "decision", "label": "Petition: Pause and Reassessment of LTNs - noted"},
    "document:1274306": {"id": "1274306", "type": "document", "label": "Petition_ Pause and Reassement of LTNs.pdf"},
    "person:p1": {"id": "p1", "type": "person", "label": "Cllr Example One"},
    "person:p2": {"id": "p2", "type": "person", "label": "Cllr Example Two"},
}
EDGES = [
    ("council:177", "committee:4412", "has_committee"),
    ("committee:4412", "meeting:107761", "held"),
    ("meeting:107761", "decision:90001", "made"),
    ("meeting:107761", "document:1274306", "has_document"),
    ("person:p1", "meeting:107761", "attended"),
    ("person:p2", "meeting:107761", "attended"),
]


def _neighbours(key: str, depth: int) -> tuple[list[dict], list[dict]]:
    seen, frontier, edges = {key}, {key}, []
    for _ in range(depth):
        nxt = set()
        for a, b, t in EDGES:
            if a in frontier or b in frontier:
                edges.append({"from": a, "to": b, "type": t})
                nxt.update({a, b})
        frontier = nxt - seen
        seen |= nxt
    uniq = {(e["from"], e["to"]): e for e in edges}
    return [NODES[k] | {"key": k} for k in seen if k in NODES], list(uniq.values())


@app.get("/connections")
def connections(entity_type: str, entity_id: str, depth: int = Query(1, ge=1, le=2)):
    key = f"{entity_type}:{entity_id}"
    if key not in NODES:
        raise HTTPException(404, f"unknown entity {key}")
    nodes, edges = _neighbours(key, depth)
    return {"nodes": nodes, "edges": edges}


@app.get("/trace/decision/{decision_id}")
def trace(decision_id: str):
    key = f"decision:{decision_id}"
    if key not in NODES:
        raise HTTPException(404, f"unknown decision {decision_id}")
    # decision -> meeting -> committee -> council
    path_keys = [key, "meeting:107761", "committee:4412", "council:177"]
    attendees = [NODES[a]["label"] for a, b, t in EDGES if t == "attended" and b == "meeting:107761"]
    return {
        "path": [NODES[k] | {"key": k} for k in path_keys],
        "attendees": attendees,
        "edges": [{"from": path_keys[i], "to": path_keys[i + 1], "type": "part_of"} for i in range(len(path_keys) - 1)],
    }


@app.get("/healthz")
def healthz():
    return {"ok": True}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("MOCK_GRAPH_PORT", "8090")), log_level="warning")
