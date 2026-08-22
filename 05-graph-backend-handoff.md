# Graph backend hand-off — Council Gateway MCP

**To:** graph-DB teammate (and your coding agent) · **From:** Kevin · **Campaign Lab Council Data Hack Day, 22 Aug 2026**
**Self-contained:** everything you need is in this file. You do not need access to Kevin's repo to build your side.

> TL;DR — build a small HTTP service with **two GET endpoints** (`/connections`, `/trace/decision/{id}`) that return the JSON shapes in §3, using **Council Gateway IDs** as node ids (§4). Kevin's MCP server already has the tools and the adapter; integration is one env var (`GRAPH_URL`). A reference implementation you can copy is in §7.

---

## 1. Context — what already exists on Kevin's side

Kevin's MCP server is **live**: `https://council-gateway-mcp-508695152452.europe-west1.run.app/mcp` (graph-off). Add it as a custom connector in claude.ai to see the tools your backend will light up.

Kevin has built and deployed-ready a public **MCP server** ("council-gateway") over the Council Gateway API
(`https://councilgateway.poteris.co.uk/council-api`, read-only, no auth): 320 UK councils, ~130k meetings,
~1.59M documents with extracted minutes text, ~179k decisions.

Tools that are **done and live-tested**:
`resolve_council`, `search_documents`, `get_document`, `get_document_text`, `get_meeting`, `list_meetings`, `list_decisions`, `get_overview`.

Tools that are **registered and waiting for your backend**:

| MCP tool (already exists) | Calls your endpoint |
|---|---|
| `find_connections(entity_type, entity_id, depth≤2)` | `GET {GRAPH_URL}/connections?entity_type=…&entity_id=…&depth=…` |
| `trace_decision(decision_id)` | `GET {GRAPH_URL}/trace/decision/{decision_id}` |

Until `GRAPH_URL` is set, both tools answer `{"available": false, "hint": "connection tracing requires the graph backend…"}`.
When `GRAPH_URL` is set, they call your service and pass your JSON through. **You never touch the MCP server.**

The demo beat your work enables: the same *relationship* question ("who was in the room when Hackney took the LTN decision,
and which committee/council chain does it sit in?") asked with graph-off (honest refusal) and graph-on (`trace_decision` returns the chain).

---

## 2. Deliverable

A running HTTP service (any language/framework) reachable from Cloud Run, exposing the three routes below.
Easiest: deploy it to Cloud Run in GCP project **`councilmaxxing`**, region **`europe-west1`**, `--allow-unauthenticated`
(or protect it with a bearer token — see §5). Send Kevin the base URL, e.g. `https://council-graph-xxxx.europe-west1.run.app`.

Hard limits (our adapter enforces/assumes these):
- respond in **< 15 seconds** (our timeout) — ideally < 2 s;
- `depth` is 1 or 2 (we clamp to 2 before calling you);
- keep responses bounded: **≤ 200 nodes / ≤ 400 edges** per call;
- unknown entity → HTTP **404** with a JSON body `{"detail": "..."}`;
- any 5xx → we show the agent "graph backend error", not a crash.

---

## 3. The contract (exact)

### 3.1 `GET /connections`

Query params: `entity_type` ∈ `council | committee | meeting | decision | document | person`, `entity_id` (string), `depth` (1 or 2, default 1).

Response `200`:
```json
{
  "nodes": [
    {"id": "177",    "type": "council",  "label": "Hackney"},
    {"id": "4412",   "type": "committee","label": "Cabinet"},
    {"id": "107761", "type": "meeting",  "label": "Cabinet - Monday 26 January 2026 6.00 pm"},
    {"id": "p1",     "type": "person",   "label": "Cllr Example One"}
  ],
  "edges": [
    {"from": "council:177",   "to": "committee:4412", "type": "has_committee"},
    {"from": "committee:4412","to": "meeting:107761", "type": "held"},
    {"from": "person:p1",     "to": "meeting:107761", "type": "attended"}
  ]
}
```
- `nodes[].id` is the bare id; `edges[].from/to` are `"<type>:<id>"` strings. Include the queried entity itself in `nodes`.
- Extra keys on nodes/edges are fine (e.g. `date`, `party`, `role`); we pass them through.

### 3.2 `GET /trace/decision/{decision_id}`

Response `200` — the chain **decision → meeting → committee → council**, plus who attended that meeting:
```json
{
  "path": [
    {"id": "90001",  "type": "decision",  "label": "Petition: Pause and Reassessment of LTNs - noted"},
    {"id": "107761", "type": "meeting",   "label": "Cabinet - Monday 26 January 2026 6.00 pm"},
    {"id": "4412",   "type": "committee", "label": "Cabinet"},
    {"id": "177",    "type": "council",   "label": "Hackney"}
  ],
  "attendees": ["Cllr Example One", "Cllr Example Two"],
  "edges": [
    {"from": "decision:90001",  "to": "meeting:107761", "type": "part_of"},
    {"from": "meeting:107761",  "to": "committee:4412", "type": "part_of"},
    {"from": "committee:4412",  "to": "council:177",    "type": "part_of"}
  ]
}
```
- If a hop is unknown, shorten `path` (never invent); `attendees` may be `[]`.

### 3.3 `GET /healthz` → `200 {"ok": true}`

---

## 4. IDs — the single most likely way to break the demo

Node ids for `council`, `committee`, `meeting`, `decision`, `document` **must be the Council Gateway API ids, as strings**, exactly as the API returns them.
Reason: the LLM takes ids out of Kevin's document tools (`meeting_id`, `decision_id`, `document_id`, `council_id`) and passes them straight into your tools.
If your ids differ, `trace_decision` 404s live on stage.

Where to get them (all public, no key):
```
GET https://councilgateway.poteris.co.uk/council-api/councils?per_page=100&page=1..4        -> id, name, majority_party
GET https://councilgateway.poteris.co.uk/council-api/councils/{council_id}/committees        -> id, name
GET https://councilgateway.poteris.co.uk/council-api/meetings?council_id=177&date_from=2025-01-01&per_page=100
      -> id, committee_id, name, date, url
GET https://councilgateway.poteris.co.uk/council-api/meetings/{meeting_id}                    -> attendees[], documents[], decisions[], committee{}
GET https://councilgateway.poteris.co.uk/council-api/decisions?council_id=177&per_page=100    -> id, date, purpose, outcome, decision_maker, is_key
GET https://councilgateway.poteris.co.uk/council-api/documents/{document_id}/classifications -> output.attendees[], output.decisions[]
Full spec: https://councilgateway.poteris.co.uk/council-api/openapi.json
```
Known ids for the demo: **Hackney = council 177**; meeting **107761** ("Cabinet - Monday 26 January 2026", the LTN petition meeting); document **1274306** (the petition PDF).
People have **no upstream id** (the `/people` endpoint is empty) — mint your own (`p1`, a slug, a hash); they are only ever returned, never passed in.
Party/attendee data: `meetings/{id}.attendees` is often empty; `documents/{id}/classifications` (where present) has `output.attendees` — use both.

Quirks that will bite ingestion: every field comes back as a string (`"id": "107761"`); `date` is an ISO datetime; lists are unsorted; list pages max `per_page=100`;
filtered count queries (`/documents?council_id=`) can take 20 s+ — paginate meetings/decisions per council instead of counting.

---

## 5. Auth (optional)

If you don't want an open endpoint: accept `Authorization: Bearer <token>` and tell Kevin the token; our adapter sends it when `GRAPH_TOKEN` is set.
Otherwise leave it open — it's public data and the MCP server is open too.

---

## 6. Minimum data for the demo

Seed **Hackney (177)** fully: all committees, meetings since 2025-01-01 with attendees, all decisions (link each decision to its meeting via
`meetings/{id}.decisions[]` or by matching the decision `url`/date to the meeting), documents per meeting. If time allows: **Islington** and **Camden** (same shape) for the
comparison beat. Breadth across 320 councils is *not* needed today.

---

## 7. Reference implementation (copy this, swap the in-memory data for your graph)

This is exactly what Kevin's adapter is tested against. Python/FastAPI, ~70 lines. Keep the response shapes; everything else is yours.

```python
"""Reference implementation of the graph-backend contract. Run: python mock_graph.py  -> http://127.0.0.1:8090"""
from __future__ import annotations
import os
from fastapi import FastAPI, HTTPException, Query
import uvicorn

app = FastAPI(title="graph backend", version="0.1")

NODES = {  # key = "<type>:<id>"; ids for council/committee/meeting/decision/document are Council Gateway ids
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

def _neighbours(key: str, depth: int):
    seen, frontier, edges = {key}, {key}, []
    for _ in range(depth):
        nxt = set()
        for a, b, t in EDGES:
            if a in frontier or b in frontier:
                edges.append({"from": a, "to": b, "type": t}); nxt.update({a, b})
        frontier = nxt - seen; seen |= nxt
    uniq = {(e["from"], e["to"]): e for e in edges}
    return [NODES[k] for k in seen if k in NODES], list(uniq.values())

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
    path_keys = [key, "meeting:107761", "committee:4412", "council:177"]   # decision -> meeting -> committee -> council
    attendees = [NODES[a]["label"] for a, b, t in EDGES if t == "attended" and b == "meeting:107761"]
    return {"path": [NODES[k] for k in path_keys], "attendees": attendees,
            "edges": [{"from": path_keys[i], "to": path_keys[i + 1], "type": "part_of"} for i in range(len(path_keys) - 1)]}

@app.get("/healthz")
def healthz():
    return {"ok": True}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8090")))
```
`requirements.txt`: `fastapi`, `uvicorn`, plus your graph driver. Deploy: `gcloud run deploy council-graph --source . --project councilmaxxing --region europe-west1 --allow-unauthenticated`
(Cloud Run injects `PORT`; a `Procfile` with `web: python mock_graph.py` is enough, no Dockerfile).

---

## 8. Acceptance checks (run these before you hand over the URL)

```bash
G=https://<your-service>            # or http://127.0.0.1:8090 locally
curl -s "$G/healthz"                                                             # {"ok":true}
curl -s "$G/connections?entity_type=meeting&entity_id=107761&depth=2" | python3 -m json.tool | head -30
curl -s "$G/trace/decision/<a real decision id you loaded>" | python3 -m json.tool
curl -s -o /dev/null -w "%{http_code}\n" "$G/trace/decision/does-not-exist"   # 404
```
Pass criteria: `nodes[].{id,type,label}` and `edges[].{from,to,type}` present; `path` starts with the decision and ends with the council; `attendees` is a list of strings;
ids in `path`/`nodes` are Council Gateway ids; each call < 2 s.

Then Kevin runs, on his side: `GRAPH_URL=$G` → `trace_decision` / `find_connections` through the MCP server, and deploys the `graph-on` revision.

---

## 9. Rules so the merge doesn't crash

1. **Your code lives in your own service/repo.** Nothing in Kevin's `gateway/` changes for integration — only the env var `GRAPH_URL` (and optionally `GRAPH_TOKEN`).
2. If you *must* commit into Kevin's repo (`council-mcp/`): only `gateway/graph.py` (swap the two function bodies for a direct driver call, same return shapes),
   `gateway/requirements.txt` (add your driver), and a new `tests/test_graph.py`. Do **not** edit `gateway/server.py`, `gateway/api_client.py`, tool names, signatures or return keys.
3. No new MCP tools without agreeing the name with Kevin first (client tool caches must not differ between graph-off and graph-on).
4. Config from env at request time; never at import time.
5. Git: Kevin commits `main`; you work on a branch `graph/<something>`; one merge ~16:15.
6. Demo toggle is two Cloud Run revisions of Kevin's service tagged `graph-off` / `graph-on` — only `GRAPH_URL` differs; nothing is flipped live on stage.
   If your backend isn't ready by ~16:30 the demo runs graph-off; it stands on its own.

---

## 10. Prompt for your coding agent (paste as-is)

```
You are building a small read-only HTTP service that exposes a graph of UK local-council entities to an existing MCP server.
Read the file 05-graph-backend-handoff.md in full first; it is the contract and it is authoritative.

Build:
1. An ingestion step that loads Hackney (Council Gateway council_id 177) from the public Council Gateway API
   (base https://councilgateway.poteris.co.uk/council-api, OpenAPI at /openapi.json): councils, committees, meetings since 2025-01-01
   (with attendees from /meetings/{id} and from /documents/{id}/classifications where present), decisions, and meeting documents.
   Use the API's ids, as strings, as the node ids for council/committee/meeting/decision/document. Mint your own ids for people.
   All API fields are strings; paginate with per_page=100; do not call filtered count endpoints (they time out).
2. A graph store of your choice (in-memory/networkx is acceptable for today; Neo4j/other if already running).
3. A FastAPI service with exactly these routes and response shapes (see sections 3 and 7 of the hand-off):
   GET /connections?entity_type=&entity_id=&depth=  -> {"nodes":[{id,type,label}], "edges":[{from,to,type}]}
   GET /trace/decision/{decision_id}                -> {"path":[{id,type,label}...], "attendees":[str], "edges":[...]}
   GET /healthz                                     -> {"ok": true}
   404 with {"detail": ...} for unknown entities; depth max 2; <= 200 nodes per response; respond in < 2 s.
4. A Procfile (web: python server.py) reading PORT from the environment, and a requirements.txt, so it deploys with
   `gcloud run deploy council-graph --source . --project councilmaxxing --region europe-west1 --allow-unauthenticated`.
5. The acceptance checks in section 8 as a script, and run them locally before finishing.

Do not change any response key names. Do not add authentication unless asked (if asked, accept Authorization: Bearer <token>).
Report: the base URL, one real decision id that traces end-to-end, and the output of the acceptance checks.
```
