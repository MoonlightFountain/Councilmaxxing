# Council Gateway MCP Server — Design Document

**Date:** 22 Aug 2026 · **Builder:** Kevin (Campaign Lab Council Data Hack Day) · **Upstream:** `https://councilgateway.poteris.co.uk/council-api` (read-only, no auth, no rate limits)
**Companion doc:** `01-council-gateway-api-investigation.md` (verified API behaviour and limitations — read it first).

---

## 1. MCP tool surface

Design principle: agents don't want REST mirrors, they want **task-shaped tools with compact outputs**. Every tool returns trimmed JSON (only fields an agent acts on), an opaque `cursor` for pagination, and a `hint` field when the data has a known gotcha (e.g. "text extracted but empty"). Eight tools, no more.

### 1.1 `resolve_council`
- **Params:** `name` (string, e.g. "Hackney", "Barnet council")
- **Returns:** best match `{council_id, name, type}` + up to 4 alternates with match scores.
- **Why:** agents say "Hackney", the API wants an ID. Implementation: fetch all 320 councils once at startup, cache in memory, fuzzy-match locally (rapidfuzz). Zero upstream calls after warmup, instant, and it's the tool every session starts with.

### 1.2 `search_documents`
- **Params:** `query` (required), `council` (name or ID — resolved internally so agents can skip 1.1), `scope` (`"all"` default | `"classified_only"`), `limit` (default 10, max 25), `cursor`
- **Returns:** `{total, results: [{document_id, title, council, meeting_name, meeting_date, snippet, is_minutes, has_classification}], cursor}`
- **Why & how:** merges the API's two search modes so agents don't need to understand them. Server runs `mode=classification` first (high precision, LLM-derived keywords/topline) and backfills from `mode=document` full-text hits, deduped by document ID, classification hits ranked first. **Guardrails:** limit capped at 25 (compact context); cursor refuses to advance past offset 9,900 (upstream 500-errors near the 10k result window) and instead returns `hint: "narrow your query or filter by council"`. No date filter — upstream search doesn't support one; the tool description says so explicitly so agents don't hallucinate a `date` param.

### 1.3 `get_document`
- **Params:** `document_id`
- **Returns:** metadata (title, council, meeting, date, flags, `text_length_chars`) + the classification block **if it exists** (topline summary, keywords, extracted decisions) + a stable `pdf_url` (the API's `/documents/{id}/file` route, served as-is since the signed URL behind it expires in 600s) + `hint` telling the agent whether `get_document_text` is worth calling (`text_length_chars: 0` despite `extract_status: success` is common).
- **Why:** the cheap "should I read this?" step. A classification topline often answers the question in 50 tokens instead of 50k.

### 1.4 `get_document_text`
- **Params:** `document_id`, `max_chars` (default 20,000 ≈ 5k tokens, max 60,000), `offset` (default 0), `find` (optional string — jump to a window centred on the first match)
- **Returns:** `{text, total_chars, offset, next_offset|null, matched_at|null}`
- **Why:** full council minutes can be hundreds of pages; dumping them blows any context window. Chunked reads with `next_offset` let agents page deliberately; `find` is the killer feature — "get me the part about the leisure centre" in one call. Server fetches `?include_text=true` once and caches text in-process (LRU, ~50 docs) so paging doesn't re-download megabytes.

### 1.5 `get_meeting`
- **Params:** `meeting_id`
- **Returns:** meeting metadata + compacted arrays: documents as `{document_id, title, is_minutes}`, decisions as `{decision_id, purpose, date}`, attendee names. Not the raw payload (meetings can carry 38+ documents).

### 1.6 `list_meetings`
- **Params:** `council` (name or ID, required), `date_from`/`date_to` (**confirmed supported upstream**), `limit` (default 20, max 100), `cursor`
- **Returns:** `{total, meetings: [{meeting_id, name, committee, date, n_documents, n_decisions}], cursor}`
- **Why:** browsing a council's activity chronologically is the second-most-common agent move after search. Note in the description: no server-side sort upstream, so "latest meetings" means a `date_from` window, not assuming order.

### 1.7 `list_decisions`
- **Params:** `council` (name or ID), `date_from`/`date_to`, `is_key`, `limit`, `cursor`
- **Returns:** `{total, decisions: [{decision_id, purpose, outcome, decision_maker, date, council}], cursor}`
- **Why:** 35k decisions is the highest-signal entity for the opposition-research and transparency tracks; deserves first-class access rather than being buried inside meetings.

### 1.8 `get_overview`
- **Params:** `council` (optional name or ID)
- **Returns:** with no args: dataset totals (320 councils, ~130k meetings, ~1.59M documents / 6.5k flagged minutes, ~35k decisions). With a council: that council's meeting/document/decision counts (one `per_page=1` call per entity, reading `total`).
- **Why:** grounds the agent ("is this dataset big enough to answer X?"), enables comparison-track questions cheaply, and doubles as a health check / demo opener.

**Deliberately excluded:** anything touching `/people` (empty — 0 records; tool descriptions and the skill both state "person data is not available; attendee names appear only inside meetings"), a bulk-text tool (amplification risk + context bombs), and per-document classification listing (folded into `get_document`).

**Resources & prompts:** one MCP **resource**, `councilgateway://guide` — a ~400-word quirks document (coverage stats, classification sparsity, empty-text caveat, no-date-filter-on-search, pagination limits). One MCP **prompt**, `investigate_topic(topic, council?)`, encoding the recommended flow (resolve → search classified-first → topline triage → targeted `get_document_text` with `find`). Both are cheap to add in FastMCP; tools remain the primary surface since resource/prompt support is uneven across clients.

---

## 2. Tech stack + hosting

**Current landscape (web-verified 22 Aug 2026):**
- MCP spec revision **2026-07-28 is final** and makes the protocol **stateless**: the `Mcp-Session-Id` header, `initialize` handshake and GET/SSE resumability are gone; every request is self-contained. All Tier-1 SDKs shipped support; clients are mid-migration, so servers must still negotiate with 2025-era clients. **Practical takeaway: use a maintained framework and run stateless — never hand-roll the transport.**
- **FastMCP** (Python) is the mature high-level framework; `mcp.run(transport="http", stateless_http=True)` serves streamable HTTP at `/mcp` and handles version negotiation.
- **Cloud Run** has first-class MCP hosting docs: deploy from source (no Dockerfile needed), HTTPS URL out of the box, streaming supported, public access via `--allow-unauthenticated`.
- **Vercel's `mcp-handler`** supports the latest spec inside Next.js/Nuxt routes — fine, but it drags in a JS framework for what is a pure API wrapper.

| | **Python + FastMCP on Cloud Run** ✅ | TypeScript + mcp-handler on Vercel | Official Python SDK, hand-wired |
|---|---|---|---|
| Boilerplate | Minimal — decorator per tool | Moderate — Next.js scaffolding | Most |
| Fit for a vibe-coder | Excellent; single `server.py` | OK, but framework noise | Poor |
| Deploy | `gcloud run deploy --source .` | `vercel deploy` | manual |
| Streaming/long requests | Native | Fluid compute needed; duration limits | Native |
| Cost at hackathon scale | ~£0 (scale-to-zero) | ~£0 | ~£0 |

**Recommendation: Python 3.12 + FastMCP (stateless mode) + httpx, deployed to Cloud Run from source.** One file, one command, and Kevin already has GCP.

**Auth & abuse:** no auth — public open data, and every login step kills adoption. But because upstream has *no* rate limits, the MCP server must not become an amplification vector: (1) in-process per-IP token bucket, ~60 req/min, returning a polite tool error; (2) hard caps in the tool schemas (`limit ≤ 25/100`, `max_chars ≤ 60,000`); (3) each tool call maps to at most 2 upstream requests — no fan-out tools; (4) Cloud Run `--max-instances 3 --concurrency 40` bounds cost and upstream load; (5) 20s upstream timeout. Proportionate for a no-auth public server; OAuth is out of scope.

---

## 3. Deployment plan

**Repo:** `server.py` (everything), `requirements.txt` (`fastmcp`, `httpx`, `rapidfuzz`). No Dockerfile needed — Google buildpacks detect Python; bind `mcp.run(host="0.0.0.0", port=int(os.environ["PORT"]))` (Cloud Run injects `PORT`).

```bash
gcloud run deploy council-gateway-mcp \
  --source . --region europe-west1 \
  --allow-unauthenticated \
  --max-instances 3 --concurrency 40 --memory 512Mi
```

Env vars: `COUNCIL_API_BASE=https://councilgateway.poteris.co.uk/council-api` (the only one; `GRAPH_URL` optional — see §4). Server URL: `https://council-gateway-mcp-<hash>.europe-west1.run.app/mcp`.

**How strangers connect** (verified against current client UX):
- **Claude.ai / desktop:** Settings → Connectors → *Add custom connector* → paste the `/mcp` URL. No-auth servers connect directly (paid plans).
- **Claude Code:** `claude mcp add --transport http council-gateway https://…/mcp`
- **ChatGPT:** Settings → Apps & Connectors → enable **Developer mode** (Plus/Pro) → *Create connector* → paste URL, auth = none. (Plain connectors only accept search/fetch-shaped deep-research servers — ours is a full tool server, so developer mode is the path.)
- **Cursor / generic:** `.cursor/mcp.json` → `{"mcpServers": {"council-gateway": {"url": "https://…/mcp"}}}`.

Publish a tiny landing README (repo + the voting-page entry) with these four snippets copy-pasteable.

---

## 4. GraphDB merge path — REVISED for the off/on demo beat

Keep v1 fully insulated: all tools call a thin internal `gateway.py` adapter (functions like `search()`, `get_doc()`), never httpx directly. Design changes from v1 of this plan (to support demoing graph-off vs graph-on):

- **Register the two graph tools ALWAYS, not conditionally.** `find_connections(entity_id, entity_type, depth≤2)` and `trace_decision(decision_id)` (decision → meeting → committee → council → attendees path) exist in the tool list from day one. When no graph backend is configured they return `{available: false, hint: "connection tracing requires the graph backend; document search and text tools still work"}`. This gives the graph-off demo an *honest refusal* instead of a missing tool — and means client tool caches never differ between modes.
- **Check `GRAPH_URL` at request time, not import time.** Read `os.environ.get("GRAPH_URL")` (or a module-level flag refreshed per request) inside the adapter, so behaviour follows the deployed revision's env without code changes. Never change v1 tool signatures.
- The adapter grows a second backend (`graph.py`, Cypher/Gremlin behind the same function shapes); tools that benefit (e.g. `get_meeting` attendee enrichment) upgrade when `GRAPH_URL` is set; unset, everything works as today.
- One line — `"graph features: available|unavailable"` — in `get_overview` so agents discover capability at runtime.

**Demo toggle mechanics (decide before Hour 4):** a Cloud Run env-var change creates a new revision (~30–60s) — do NOT do that live on stage. Two clean options:
1. **Two revision tags (recommended):** deploy once with graph off, once with `GRAPH_URL` set, tagging each (`--tag graph-off`, `--tag graph-on`). Tags get stable distinct URLs (`https://graph-on---council-gateway-mcp-<hash>.run.app/mcp`). Add BOTH as connectors in claude.ai before the demo; the "toggle" is asking the same question in a chat using the other connector. Zero dead air, both pre-tested.
2. Pre-switch traffic between revisions during the applause of the previous beat (`gcloud run services update-traffic`) — works but riskier under pressure.

**Demo beat (cuttable — see `03-demo-narrative.md` §7):** ask a *relationship* question, not the same document question twice. Graph off → honest "can't trace connections" (also demos the refusal design); graph on → full chain in one visible `trace_decision` call. The demo must stand without the graph and soar with it; do not let the main script depend on the teammate's component landing by 17:00.

---

## 5. Companion skills for other LLM clients

Write the quirks knowledge **once** as a canonical block, wrap it three ways. The quirks: `/people` is empty; classifications cover only a small fraction of 1.59M docs (absence ≠ irrelevance — fall back to full-text); `extract_status=success` can mean empty text (check `text_length_chars` first); full minutes are huge — always use `find`/chunking; search has no date filter; result window dies past ~10k — narrow by council instead of paging deep; coverage is UK local government, meeting-centric, strongest Nov 2023→present.

1. **Anthropic `SKILL.md`** — ship it. Frontmatter description triggering on UK council / local-government research; body = quirks block + the recommended investigation flow (resolve → overview → classified search → topline triage → targeted text reads) + 3 worked examples. Distribute as a zip in the repo.
2. **ChatGPT custom-GPT instruction block** — ship it (same content, imperative voice, pasted into a GPT that has the connector enabled). This is the one-click experience for ChatGPT users.
3. **Generic system-prompt snippet** (~150 words) in the README for Cursor/other clients.

Skip anything fancier — the tool descriptions themselves carry 80% of the quirk knowledge; the skills are belt-and-braces.

---

## 6. Build order (~4 hours, demo 17:10)

**Hour 1 — walking skeleton:** FastMCP `server.py` with `resolve_council` + `search_documents` (document mode only), stateless HTTP; deploy to Cloud Run immediately; connect from claude.ai. *Deploying at hour 1, not hour 4, is the whole game — connector UX issues surface early.*

**Hour 2 — MVP complete:** `get_document`, `get_document_text` (chunking + `find`), `get_meeting`. This is the demoable cut.

**Hour 3 — polish:** merged classification-first search, `list_meetings`, `list_decisions`, `get_overview`, cursor guardrails, rate limiter, tool-descriptions pass. **Add the two graph tool stubs here** (always-registered, honest-refusal responses per §4) — 15 minutes of work, independent of the teammate's progress.

**Hour 4 — distribution & rehearsal:** SKILL.md + GPT block + README connect snippets; MCP prompt + resource if time; rehearse the demo twice. **If teammate's graph is live:** wire `graph.py`, deploy the `graph-on` tagged revision, add the second connector, rehearse the off/on beat once. **Stretch (cut first):** graph off/on beat, MCP prompt/resource, text LRU cache, ChatGPT live demo.

**Demo script (3 min):** (1) Open claude.ai, show the connector added with *just a URL* — "anyone in this room can do this right now." (2) Ask: *"What has Hackney decided recently about low-traffic neighbourhoods? Quote the minutes."* — narrate the visible tool cascade: resolve → search → topline triage → `get_document_text(find="low traffic")` returning the exact passage from a 200-page PDF without flooding context. (3) Comparison kicker: *"Which of Hackney, Islington and Camden mentions it most?"* via `get_overview`/search totals. (3b, cuttable) Graph off/on relationship beat per §4. (4) Close on reach: the same URL works in ChatGPT developer mode and Cursor — "we didn't build an app, we made 1.59 million council documents native to every AI assistant."

---

**Sources:** MCP 2026-07-28 spec changelog (modelcontextprotocol.io) · MCP release blog · FastMCP HTTP deployment docs (gofastmcp.com) · Cloud Run "host MCP servers" docs + remote-MCP tutorial (cloud.google.com) · vercel/mcp-handler + Vercel MCP docs · Anthropic custom-connectors help (support.claude.com) · OpenAI developer-mode & MCP help (help.openai.com) · Simon Willison's connector walkthrough (til.simonwillison.net).
