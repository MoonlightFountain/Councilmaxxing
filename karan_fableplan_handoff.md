# Karan — hand-off & working file (from Kevin + Claude)

*Living doc. Edit freely, commit to `main`. Last updated 22 Aug 2026 ~15:55.*

## The 30-second version

- Kevin's **MCP server is live** and already works in Claude: `https://council-gateway-mcp-508695152452.europe-west1.run.app/mcp`.
  It answers "what did Hackney decide about X, quote the minutes" with exact passages + PDF links.
- It has **two tools that are waiting for your graph**: `trace_decision` and `find_connections`. Right now they say *"graph backend not configured"*.
- **Your job:** stand up a small web service with **3 GET routes** that answer those two questions from your graph. Send Kevin the URL.
  Kevin sets one environment variable (`GRAPH_URL`) and redeploys. That's the whole integration — **you never touch the MCP code.**
- The demo: same question asked twice — *graph-off* (honest "can't trace connections") → *graph-on* (the full chain decision → meeting → committee → council + who attended). Your part is what makes the second half land.

## Your to-do (in order)

| # | Do this | Done when |
|---|---|---|
| 1 | Read this file and skim [`05-graph-backend-handoff.md`](05-graph-backend-handoff.md) (the exact contract, with JSON examples). | you can say back the 3 routes |
| 2 | **Load Hackney (council_id 177)** into your graph from the public API: committees, meetings since 2025-01-01 (with attendees), decisions, documents per meeting. Use the **API's ids as your node ids** (strings). People get your own ids. | `trace` works for at least one real Hackney decision |
| 3 | Build the service: `GET /connections`, `GET /trace/decision/{id}`, `GET /healthz` — any language. A copy-paste FastAPI starter is in §7 of the 05 doc (swap its in-memory dicts for your graph). | the 4 curl checks below pass locally |
| 4 | Host it anywhere reachable from the internet (Cloud Run in project `councilmaxxing` is easiest — Kevin can give you access — or your own GCP/Railway/Fly/ngrok for today). No auth needed; it's public data. | `curl $URL/healthz` → `{"ok":true}` from your phone |
| 5 | **Send Kevin the base URL + one decision id that traces end-to-end.** | Kevin deploys the `graph-on` revision and we rehearse |

Target: URL in Kevin's hands by **16:30**. If it slips, the demo runs graph-off — it stands on its own — and we show the graph as "next".

## What you do NOT need to do
- Touch `gateway/server.py`, `gateway/api_client.py`, or anything MCP. No MCP knowledge needed.
- Deploy or redeploy Kevin's service. He does that with one command once he has your URL.
- Load all 320 councils. Hackney only (Islington + Camden if you have spare time).
- Match Kevin's Python/uv setup. Your service is separate; your folder is `graph/` (or a separate repo — your call).

## The contract (short form — full version with JSON in the 05 doc)

```
GET /connections?entity_type=<council|committee|meeting|decision|document|person>&entity_id=<id>&depth=<1|2>
  -> {"nodes":[{"id":"177","type":"council","label":"Hackney"}, ...],
      "edges":[{"from":"council:177","to":"committee:4412","type":"has_committee"}, ...]}

GET /trace/decision/{decision_id}
  -> {"path":[{decision},{meeting},{committee},{council}],     # each {"id","type","label"}
      "attendees":["Cllr A","Cllr B"],
      "edges":[{"from":"decision:..","to":"meeting:..","type":"part_of"}, ...]}

GET /healthz -> {"ok": true}
```
Rules: unknown id → **404**; respond in **< 2 s** (hard cap 15 s); ≤ 200 nodes per answer; ids for council/committee/meeting/decision/document = **Council Gateway API ids, as strings**.

Where the ids come from (public, no key): `https://councilgateway.poteris.co.uk/council-api/…` — `/councils`, `/councils/177/committees`, `/meetings?council_id=177&date_from=2025-01-01&per_page=100`, `/meetings/{id}` (attendees, documents, decisions), `/decisions?council_id=177&per_page=100`, `/documents/{id}/classifications` (more attendee names). Full spec: `/openapi.json`. Everything comes back as strings; paginate with `per_page=100`; don't use the count endpoints with filters (they time out).

Known demo ids: Hackney = **177**; meeting **107761** (Cabinet, 26 Jan 2026, the LTN petition); document **1274306** (the petition PDF).

## Acceptance checks (run before you send the URL)

```bash
G=https://<your-service>
curl -s "$G/healthz"
curl -s "$G/connections?entity_type=meeting&entity_id=107761&depth=2" | python3 -m json.tool | head -40
curl -s "$G/trace/decision/<a real decision id you loaded>" | python3 -m json.tool
curl -s -o /dev/null -w "%{http_code}\n" "$G/trace/decision/nope"      # expect 404
```

## How we test together (no meeting needed)
- Kevin's side already passes against a reference server that implements this contract (`scripts/mock_graph.py`). If your responses have the same shape, it works first time.
- When you send the URL, Kevin runs `GRAPH_URL=$URL make deploy-graph-on` → a second connector URL (`…graph-on---…/mcp`) appears in Claude alongside the graph-off one. We ask the trace question on both.

## Git / repo rules (so we don't collide)
- Kevin's code: `gateway/`, `councilgraph/`, `tests/test_gateway.py`, `Makefile`, `pyproject.toml`. **Yours:** `graph/` (+ `tests/test_graph.py` if you add tests). Only shared file is `README.md` — keep edits to your row of the table.
- Kevin's work is on branch `gateway-mcp` / PR #1 (`https://github.com/karanmrn/Councilmaxxing/pull/1`). Merge it whenever — it only adds files.
- Work on a branch, PR into `main`. Pull `main` before you start. If a conflict ever appears, tell your agent "pull main into my branch and resolve the conflicts".

## Prompt for your coding agent (paste as-is)

```
Read karan_fableplan_handoff.md and 05-graph-backend-handoff.md in this repo in full first; they are the contract and are authoritative.

Build, inside a new folder graph/:
1. Ingestion: load Hackney (Council Gateway council_id 177) from the public API at
   https://councilgateway.poteris.co.uk/council-api (OpenAPI at /openapi.json): committees, meetings since 2025-01-01
   (attendees from /meetings/{id} and from /documents/{id}/classifications where present), decisions, and each meeting's documents.
   Use the API's ids, as strings, as node ids for council/committee/meeting/decision/document. Mint your own ids for people.
   All API fields are strings; paginate with per_page=100; do not call filtered count endpoints (they time out).
2. A graph store (networkx in-memory is fine for today; Neo4j if already running). Link decisions to meetings via
   /meetings/{id}.decisions[] (fall back to matching decision url/date to a meeting).
3. A FastAPI service with exactly these routes and response shapes:
   GET /connections?entity_type=&entity_id=&depth=  -> {"nodes":[{id,type,label}], "edges":[{from,to,type}]}
   GET /trace/decision/{decision_id}                -> {"path":[{id,type,label}...], "attendees":[str], "edges":[...]}
   GET /healthz                                     -> {"ok": true}
   404 with {"detail": ...} for unknown entities; depth max 2; <= 200 nodes per response; respond in < 2 s.
4. Procfile (web: python server.py) reading PORT from env, and requirements.txt, so it deploys with
   gcloud run deploy council-graph --source graph --project councilmaxxing --region europe-west1 --allow-unauthenticated
5. A script that runs the acceptance checks from karan_fableplan_handoff.md; run it before finishing.

Do not change any response key names. Do not edit anything outside graph/ except adding your row to README.md.
Report: the base URL, one real decision id that traces end-to-end, and the acceptance-check output.
```

## Questions → Kevin
Anything unclear, message Kevin. If you want a token on your endpoint, say so — Kevin's side already supports `Authorization: Bearer` via `GRAPH_TOKEN`.
