# Councilmaxxing

**Bring your own LLM to 320 UK councils.** One pasted URL makes ~1.59M council documents, ~130k meetings and ~179k decisions native to Claude, ChatGPT, Cursor or any MCP client — with verbatim quotes and source links. Built at the Campaign Lab Council Data Hack Day, 22 Aug 2026.

**Live MCP endpoint (graph-off):** `https://council-gateway-mcp-508695152452.europe-west1.run.app/mcp`

| Folder | What | Owner / status |
|---|---|---|
| [`gateway/`](gateway/) | **Council Gateway MCP server** — 11 task-shaped tools (+ 2 graph tools), 2 prompts, stateless HTTP, Cloud Run | Kevin · live |
| `graph/` *(coming)* | Graph backend (decision → meeting → committee → council, attendees) behind `GRAPH_URL` — contract in [05-graph-backend-handoff.md](05-graph-backend-handoff.md) | Karan · in progress |
| [`councilgraph/`](councilgraph/) | Offline governed DuckDB layer (party composition, cut/closure signals) from the original split plan | Kevin · secondary |

Docs: [02-mcp-server-build-plan.md](02-mcp-server-build-plan.md) · [03-demo-narrative.md](03-demo-narrative.md) · [04-integration-brief.md](04-integration-brief.md) · [05-graph-backend-handoff.md](05-graph-backend-handoff.md) · [06-skills-product-extension.md](06-skills-product-extension.md)

```bash
make setup && make test            # uv, Python 3.12; offline tests (mocked upstream)
COUNCIL_LIVE=1 make test-gateway-live
PORT=8080 uv run python gateway/server.py   # local streamable HTTP at /mcp
make deploy                        # Cloud Run, project councilmaxxing
```

---

# CouncilGraph (offline DuckDB layer)

> Council records are searchable, but agents still have to guess what a council, a meeting,
> a decision or a "cut" means. CouncilGraph resolves the raw daily exports into a governed
> DuckDB and exposes **three typed, evidence-backed functions** over it — as REST and as MCP
> tools — so any model can answer *"who runs Council X?"* and *"what cuts are on the table,
> show me the exact sentence"* without inventing joins or SQL.

Built at the Campaign Lab **Council Data Hack Day**, 22 Aug 2026. One governed layer any model can use.

```
  daily CSVs ─┐                                   ┌─ FastAPI  /v1/...   (humans, notebooks, /docs)
  councillors ┼─► ingest (Track A) ─► DuckDB ─► service.py ─┤
  decisions  ─┘     raw.* / core.*     file      3 typed fns └─ MCP tools (Claude, any MCP client)
                                                    │
                              artifacts/demo/*.json (precomputed, demo never depends on live code)
```

**Two servers live here.** [`gateway/`](gateway/) is the public **Council Gateway MCP** over the live API (the hack-day headline — see the
[Council Gateway MCP](#council-gateway-mcp-gateway--the-public-connector) section and [02-mcp-server-build-plan.md](02-mcp-server-build-plan.md)).
`councilgraph/` (this section) is the governed/offline DuckDB layer from the original split plan.

---

## The contract (agreed 13:45, both tracks)

Track A builds everything **left** of the DuckDB file; Track B everything **right** of it.
Until the real file lands, Track B runs on a hand-made stub with the same tables.

**One file:** `artifacts/councilgraph.duckdb` (override with `COUNCILGRAPH_DUCKDB_PATH`).

**Tables** (`required` columns must exist; `optional` ones are used when present — `make status` checks this):

| table | required columns | optional |
|---|---|---|
| `raw.minutes_docs` | as loaded from the CSV, all VARCHAR (`council_name`, `file_text`, …) | |
| `raw.decision_docs` | as loaded, all VARCHAR | |
| `raw.councillors` | `council_id, raw_division, raw_identifier, url, raw_name, raw_party` | |
| `core.meetings` | `meeting_key, council_name, meeting_name, date, doc_count` | `date_method, source_url` |
| `core.decisions` | `decision_key, council_name, date, doc_count` | `date_method, source_url` |
| `core.memberships` | `council, person_name, party_raw, party_norm, is_vacancy` | |
| `core.doc_texts` | `doc_key, meeting_key, council_name, file_text` (usable text only) | `source_url, decision_key` |

Notes for Track A: `council` / `council_name` are the **council name** string (same spelling across
tables); `is_vacancy` may be BOOLEAN or `'t'/'f'`; unresolved parties are `party_norm = 'unknown'`
(or blank); `source_url` on `core.doc_texts` is what makes the evidence link work — please include it.
Gotcha: in `config/party_aliases.yaml`, `- telephone:` parses as a dict, not a string.

**Three query functions** (Python, Pydantic-typed, no SQL from the caller) — [`councilgraph/service.py`](councilgraph/service.py):

| function | returns |
|---|---|
| `party_composition(council)` | `{council, seats_by_party, vacancies, unresolved_count, unresolved_labels, total_observed, caveat}` |
| `activity_summary(council?)` | `{council, meeting_count, decision_count, doc_count, docs_with_usable_text, text_coverage_rate, date_method, caveat}` |
| `find_signals(term_group, council?, limit)` | `{term_group, council, count, docs_scanned, excluded_negative_context, caveat, signals:[{council, date, meeting, signal_type, matched_term, excerpt, source_url, doc_key, char_start, char_end, status:"machine_candidate"}]}` |

Plus two helpers exposed on both transports: `list_councils(q?)` and `data_status()` (contract check).

### Honest-by-design
- Counts are **distinct canonical meetings/decisions**; a 61-document meeting counts as 1.
- Party composition is a **latest observed membership snapshot**, not a tenure history; unresolved labels are counted and listed, never dropped.
- Signals are **machine candidates** from a deterministic keyword scan ([`config/topics.yaml`](config/topics.yaml) `signal_taxonomy` + the plan's P0 terms) with negative-context exclusions (*avoid cuts*, *no reduction*, *risk of closure*, *cut-off date*…). Every signal carries the exact 300/500-char excerpt, offsets and source URL. Excluded matches are counted.
- Dates: `core.meetings.date_method` is surfaced verbatim (`raw+1d_title_confirmed` today).

---

## Quick start

```bash
make setup      # uv sync, Python 3.12
make stub       # build artifacts/councilgraph.duckdb with synthetic data (3 councils, 5 meetings, 3 decisions)
make test       # 22 tests incl. MCP round-trip in-process and over stdio
make demo       # precompute artifacts/demo/*.json
make api        # http://127.0.0.1:8080/docs
```

Swap in the real DB when Track A delivers — nothing else changes:

```bash
COUNCILGRAPH_DUCKDB_PATH=/path/to/real/councilgraph.duckdb make status   # contract check
COUNCILGRAPH_DUCKDB_PATH=/path/to/real/councilgraph.duckdb make demo     # re-precompute on real data
```

### REST

| endpoint | |
|---|---|
| `GET /health` | DB path, contract check, row counts |
| `GET /v1/councils?q=` | councils in the DB |
| `GET /v1/councils/{council}/composition` | `party_composition` |
| `GET /v1/activity?council=` | `activity_summary` |
| `GET /v1/signals?term_group=all&council=&limit=20` | `find_signals` |

`term_group`: `all` · `proposed_reduction` · `proposed_closure` · `service_restructuring` (aliases `cuts`, `closure`, `reduction`, `restructuring`). Council names are matched case-insensitively, by unique substring, and tolerate "… Council"; a miss returns 404 with candidates.

### MCP

Tools: `list_councils`, `party_composition`, `activity_summary`, `find_signals`, `data_status` — thin wrappers over the same service module, so REST and MCP return identical JSON (tested).

**Claude Desktop** (`claude_desktop_config.json` → Settings → Developer → Edit Config), **Claude Code** (`claude mcp add councilgraph -- <command> <args>`), or any stdio client:

```json
{
  "mcpServers": {
    "councilgraph": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/council-mcp", "python", "-m", "councilgraph.mcp_server"],
      "env": { "COUNCILGRAPH_DUCKDB_PATH": "/ABSOLUTE/PATH/TO/council-mcp/artifacts/councilgraph.duckdb" }
    }
  }
}
```

Remote clients: `make mcp-http` → streamable HTTP at `http://127.0.0.1:8000/mcp`.

Try: *"What's the party composition of Southend-on-Sea?"* · *"Find candidate closures in Cheshire East and quote the source."* · *"How many distinct meetings vs document rows are in the corpus?"*

---

## Layout

```
councilgraph/
  settings.py     paths, evidence window (300/500), usable-text threshold (100 chars)
  db.py           read-only DuckDB access + CONTRACT + contract_report()
  models.py       Pydantic response models (the typed contract)
  signals.py      deterministic keyword scanner w/ negative context — pure functions, unit-tested
  service.py      the 3 contract functions + list_councils/resolve_council/data_status
  api.py          FastAPI transport
  mcp_server.py   FastMCP transport (stdio / http)
scripts/
  make_stub_db.py     hand-made stub DB reproducing the real data's defects
  precompute_demo.py  writes artifacts/demo/*.json
config/            party_aliases.yaml, topics.yaml (from the planning pack)
tests/             signals, service, REST, MCP (in-process + stdio)
artifacts/         councilgraph.duckdb (gitignored) · demo/ (committed, safe JSON)
gateway/           Council Gateway MCP (server.py, api_client.py, graph.py, skill/) — see below
```

## Fallbacks (from the plan)
- Real DB late → demo on the stub (say so; `index.json` records `db_kind`), show the real ingest running.
- MCP flaky → demo REST via `/docs`, show the MCP tool schema (`list_tools`).
- Signals noisy → hand-pick 3 reviewed examples from `artifacts/demo/`, keep the evidence contract.

## Post-event (cut today on purpose)
dbt, the semantic registry/compiler (`config/metrics.yaml`), per-row date-candidate storage, fuzzy person
resolution, the Next.js UI, month + full-decision files, topic share-of-meetings metrics.

---

## Council Gateway MCP (`gateway/`) — the public connector

Design: [02-mcp-server-build-plan.md](02-mcp-server-build-plan.md) · narrative: [03-demo-narrative.md](03-demo-narrative.md).
Bring your own LLM to the **live** Council Gateway API (councilgateway.poteris.co.uk): 320 councils, ~130k meetings,
~1.59M documents with extracted text, ~179k decisions. Read-only, no key, no account. Task-shaped tools with compact outputs,
opaque cursors and `hint`s for known gotchas.

| Tool | What it does |
|---|---|
| `resolve_council(name)` | Fuzzy name → `council_id` (+ alternates with scores); cached, zero upstream calls after warm-up |
| `search_documents(query, council?, scope?, limit≤25, cursor?)` | Summary-first search: classification hits (topline/keywords) first, full-text backfill, de-duped; refuses to page past ~10k |
| `get_document(document_id)` | Triage: metadata, `text_length_chars`, classification block if any, stable `pdf_url`, hint |
| `get_document_text(document_id, max_chars≤60k, offset?, find?)` | Chunked text; `find` jumps to a window centred on the first match |
| `get_meeting(meeting_id)` | Compact meeting: committee, date, attendees, documents, decisions |
| `list_meetings(council, date_from?, date_to?, limit≤100, cursor?)` | Chronological browsing (date filters confirmed upstream) |
| `list_decisions(council?, date_from?, date_to?, is_key?, limit≤100, cursor?)` | Formal decisions with purpose/outcome/decision-maker |
| `get_overview(council?)` | Dataset or council totals, coverage caveats, `graph_features: available|unavailable` |
| `recent_activity(council, days=7 \| date_from/date_to, max_meetings≤15)` | **One call for "what did this council do this week"**: meetings (committee, name-derived date, MOVED/NEW/CANCELLED flags, document titles, topics) + decisions (key first, £ extracted) + `money_mentions` + `topic_counts` |
| `next_meeting_estimate(council, committee?, lookback_days)` | Per-committee cadence projection (median gap, usual weekday/time, `estimated_next_date`, confidence). **Estimates** — the dataset has no future meetings; returns `calendar_url` to confirm |
| `list_committees(council, lookback_days)` | Committees seen recently (from meeting names) with counts and first/last dates — "which should I watch?" |
| `find_connections`, `trace_decision` | **Always registered.** Answer `{available:false, hint}` until `GRAPH_URL` is set (graph backend seam in [`gateway/graph.py`](gateway/graph.py)) |

Plus resource `councilgateway://guide` (quirks) and prompts `investigate_topic(topic, council?)` and `weekly_brief(council, days?, topics?)` (the digest workflow, zero-install).
Guardrails: per-IP token bucket 60 calls/min, ≤2 upstream requests per tool call (overview: 3), 20s upstream timeout, text LRU cache (50 docs).
Excluded on purpose: anything on `/people` (empty upstream), bulk-text tools.

```bash
make test                              # offline (mocked upstream)
COUNCIL_LIVE=1 make test-gateway-live  # end-to-end against the real API
uv run python gateway/server.py        # stdio
PORT=8080 uv run python gateway/server.py   # stateless streamable HTTP at http://127.0.0.1:8080/mcp
```

**Live (deployed 22 Aug 2026, GCP project `councilmaxxing`):** `https://council-gateway-mcp-508695152452.europe-west1.run.app/mcp`

**Deploy (Cloud Run, from source — no Dockerfile):**
```bash
gcloud run deploy council-gateway-mcp --source gateway --region europe-west1 \
  --allow-unauthenticated --max-instances 3 --concurrency 40 --memory 512Mi
```
Graph on/off demo: deploy twice with `--tag graph-off` and `--tag graph-on --set-env-vars GRAPH_URL=...`; add both tagged URLs as connectors.

**Connect (paste `https://council-gateway-mcp-508695152452.europe-west1.run.app/mcp`):** Claude.ai/desktop → Settings → Connectors → Add custom connector ·
Claude Code → `claude mcp add --transport http council-gateway https://…/mcp` ·
ChatGPT → Settings → Apps & Connectors → Developer mode → Create connector (auth: none) ·
Cursor → `.cursor/mcp.json` → `{"mcpServers": {"council-gateway": {"url": "https://…/mcp"}}}`.
Local stdio (Claude Desktop): `{"command": "uv", "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/council-mcp", "python", "gateway/server.py"]}`.

**Companion skills** ([`gateway/skill/`](gateway/skill/)): `SKILL.md` (Anthropic skill hub, routes to `workflows/council-weekly-brief.md`; zipped as `gateway/uk-council-records-skill.zip` via `make skill-zip`),
`CHATGPT_INSTRUCTIONS.md` (custom-GPT block), `SYSTEM_PROMPT_SNIPPET.md` (Cursor/other). Product rationale and the rest of the skill roadmap: [06-skills-product-extension.md](06-skills-product-extension.md).

### Graph backend contract (for the graph-DB track)
`gateway/graph.py` reads `GRAPH_URL` **at request time** and calls two JSON endpoints — or swap the two function bodies for a direct driver call; tool signatures never change:
- `GET {GRAPH_URL}/connections?entity_type=&entity_id=&depth=` → `{nodes:[{id,type,label}], edges:[{from,to,type}]}`
- `GET {GRAPH_URL}/trace/decision/{decision_id}` → `{path:[{id,type,label}], attendees:[…], edges:[…]}`
