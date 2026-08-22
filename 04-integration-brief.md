# Integration brief — Council Gateway MCP ↔ graph backend

**For:** graph-DB teammate · **From:** Kevin (+ Claude) · **22 Aug 2026, ~15:00** · Repo folder: `council-mcp/`

## 1. What is built (Kevin's side)

`gateway/` — a public, no-auth **MCP server** over the Council Gateway API, deployable to Cloud Run in one command.
Tested offline (mocked upstream) and live against the real API; streamable-HTTP transport verified.

| Tool | Status |
|---|---|
| `resolve_council`, `search_documents`, `get_document`, `get_document_text`, `get_meeting`, `list_meetings`, `list_decisions`, `get_overview` | **done, live-tested** |
| `find_connections(entity_type, entity_id, depth≤2)`, `trace_decision(decision_id)` | **registered and wired to a seam** — they answer `{available:false, hint}` until `GRAPH_URL` is set. **This is your integration point.** |

Also: resource `councilgateway://guide`, prompt `investigate_topic`, per-IP rate limit, SKILL.md / ChatGPT block.
Secondary: `councilgraph/` (DuckDB layer from the original split plan) — ignore for integration.

Files you care about: [`gateway/graph.py`](gateway/graph.py) (the seam, ~80 lines) and [`scripts/mock_graph.py`](scripts/mock_graph.py) (reference implementation of the contract).

## 2. What you need to implement — the contract

Pick ONE of two ways. Both keep the MCP tool signatures and return shapes unchanged.

### Option A (recommended): expose two HTTP endpoints, we set `GRAPH_URL`
```
GET {GRAPH_URL}/connections?entity_type=<council|committee|meeting|decision|document|person>&entity_id=<id>&depth=<1|2>
  -> 200 {"nodes": [{"id": "...", "type": "...", "label": "..."}],
          "edges": [{"from": "<type:id>", "to": "<type:id>", "type": "attended|held|made|has_document|has_committee|..."}]}

GET {GRAPH_URL}/trace/decision/{decision_id}
  -> 200 {"path": [{"id","type","label"}, ...],        # decision -> meeting -> committee -> council
          "attendees": ["Cllr ...", ...],
          "edges": [{"from","to","type"}, ...]}

GET {GRAPH_URL}/healthz -> 200
```
- Unknown entity → **404** (we surface it as an error, not a crash).
- Optional auth: we send `Authorization: Bearer $GRAPH_TOKEN` if you want it.
- Budget: respond **< 15 s** (our timeout), cap nodes at ~200; depth is clamped to 2 on our side.
- Reachability: a public URL (Cloud Run in project `councilmaxxing`, region `europe-west1`, is easiest — same pattern as ours).

### Option B: Python driver inside the seam
Replace the bodies of `find_connections()` and `trace_decision()` in `gateway/graph.py` with direct driver calls (neo4j/gremlin/whatever), returning the **same dict shapes** as above. Add your driver to `gateway/requirements.txt` only. Still read config from env at request time.

### IDs — the thing most likely to cause a car crash
Use **Council Gateway IDs** as node ids for council / committee / meeting / decision / document, exactly as the API returns them
(`council_id=177` is Hackney, `meeting_id=107761`, `document_id=1274306`, `decision_id` from `/decisions`). Reason: whatever our document tools return
gets passed straight into your tools by the LLM — if your ids differ, the graph beat fails live. People have no upstream id; use your own (`p1`…), they are only ever returned, never passed in.

### Minimum data for the demo beat
Seed at least **Hackney (177)**, ideally Islington and Camden too: decisions → meetings → committee → council, with attendees. The demo question is a *relationship* question ("who was in the room when the LTN decision was taken?") asked twice: graph-off (honest refusal) then graph-on (`trace_decision`).

## 3. Test the contract without each other

```bash
# our side, any time: mock backend that implements the contract exactly
uv run python -m scripts.mock_graph                      # http://127.0.0.1:8090
GRAPH_URL=http://127.0.0.1:8090 PORT=8765 uv run python gateway/server.py   # graph-on locally

# your side: smoke-test your real backend against the same calls
curl "$GRAPH_URL/connections?entity_type=meeting&entity_id=107761&depth=2"
curl "$GRAPH_URL/trace/decision/<a real decision id>"
```
If your endpoints return the same shapes as `scripts/mock_graph.py`, integration is a single env var.

## 4. Merge rules (please)
1. **Do not edit** `gateway/server.py`, `gateway/api_client.py`, tool names, tool signatures or return keys. Client tool caches must not differ between graph-off and graph-on.
2. Your code lives in **your own repo/service (Option A)** or **only `gateway/graph.py` + `gateway/requirements.txt` (Option B)**. Your tests go in a new `tests/test_graph.py`; `tests/test_gateway.py` stays green as-is (`make test`).
3. No new MCP tools without a 30-second chat — adding tools is fine, but we decide names together.
4. Config via env only: `GRAPH_URL`, optionally `GRAPH_TOKEN`. Read at request time, never at import.
5. Git: `council-mcp/` is initialised but **nothing is committed yet**. Plan: Kevin commits `main` now; you branch `graph/…`; one PR/merge at ~16:15.
6. Demo toggle: two Cloud Run revisions of *our* service tagged `graph-off` / `graph-on` (only `GRAPH_URL` differs). Nothing is flipped live on stage.

## 5. Status / timeline
- Cloud Run deploy of the gateway: APIs enabled, source uploads; blocked only on an IAM grant Kevin runs by hand (`roles/cloudbuild.builds.builder` to the default compute SA). URL to follow.
- ~16:00: wire `GRAPH_URL` to your backend, run the graph-on smoke test, deploy the tagged revision.
- ~16:30: rehearse both beats. Fallback if the graph isn't ready: the demo runs graph-off — it must stand on its own, and it does.
