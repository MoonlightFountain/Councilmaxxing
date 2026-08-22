# CouncilGraph - Track B (interface + demo). All commands run inside the uv-managed venv.
.PHONY: setup stub api mcp mcp-http test test-gateway-live gateway gateway-http lint demo secret-scan verify status deploy skill-zip

DB ?= artifacts/councilgraph.duckdb
comma := ,
export COUNCILGRAPH_DUCKDB_PATH ?= $(DB)

setup:            ## install deps into .venv (Python 3.12)
	uv sync --python 3.12

stub:             ## build the hand-made stub DuckDB (synthetic data)
	uv run python -m scripts.make_stub_db --out $(DB)

status:           ## does the DB at $(DB) satisfy the contract?
	uv run python -c "from councilgraph.service import data_status; print(data_status().model_dump_json(indent=2))"

api:              ## REST on http://127.0.0.1:8080 (docs at /docs)
	uv run uvicorn councilgraph.api:app --host 127.0.0.1 --port 8080 --reload

mcp:              ## MCP over stdio (what Claude Desktop / Claude Code launch)
	uv run python -m councilgraph.mcp_server

mcp-http:         ## MCP over streamable HTTP on http://127.0.0.1:8000/mcp
	uv run fastmcp run councilgraph/mcp_server.py --transport http --port 8000

test:
	uv run pytest -q

test-gateway-live:   ## end-to-end against the real Council Gateway API
	COUNCIL_LIVE=1 uv run pytest -q tests/test_gateway.py -k live

gateway:          ## Council Gateway MCP over stdio
	uv run python gateway/server.py

gateway-http:     ## Council Gateway MCP, stateless streamable HTTP on :8080/mcp
	PORT=8080 uv run python gateway/server.py

deploy:           ## Cloud Run from source (graph-off, serves main URL)
	gcloud run deploy council-gateway-mcp --source gateway --project councilmaxxing --region europe-west1 --allow-unauthenticated --max-instances 3 --concurrency 40 --memory 512Mi --min-instances 1 --tag graph-off

deploy-graph-on:  ## GRAPH_URL=https://... [GRAPH_TOKEN=...] make deploy-graph-on  -> tagged URL, main traffic untouched
	@test -n "$(GRAPH_URL)" || (echo "set GRAPH_URL=https://..." && exit 1)
	gcloud run deploy council-gateway-mcp --source gateway --project councilmaxxing --region europe-west1 --allow-unauthenticated --max-instances 3 --concurrency 40 --memory 512Mi --min-instances 1 --tag graph-on --no-traffic --set-env-vars GRAPH_URL=$(GRAPH_URL)$(if $(GRAPH_TOKEN),$(comma)GRAPH_TOKEN=$(GRAPH_TOKEN))

logs:             ## recent tool calls on Cloud Run (structured: tool, args, ms)
	gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="council-gateway-mcp" AND jsonPayload.tool:*' --project councilmaxxing --freshness 1h --limit 40 --format "value(timestamp,jsonPayload.tool,jsonPayload.ms,jsonPayload.args)"

lint:
	uv run ruff check councilgraph gateway scripts tests

skill-zip:        ## rebuild gateway/uk-council-records-skill.zip from gateway/skill (SKILL.md + workflows/)
	cd gateway/skill && rm -f ../uk-council-records-skill.zip && zip -r ../uk-council-records-skill.zip SKILL.md workflows -x '*.DS_Store' && unzip -l ../uk-council-records-skill.zip

demo:             ## precompute demo JSON into artifacts/demo/ (demo never depends on live code)
	uv run python -m scripts.precompute_demo --out artifacts/demo

secret-scan:      ## crude but honest: fail if anything key-like or any CSV is staged for git
	@! git ls-files --cached --others --exclude-standard | grep -Ei '\.(csv|parquet|duckdb|env|pem|key)$$' || (echo "!! data/secret files would be committed" && exit 1)
	@! git ls-files --cached --others --exclude-standard -z | xargs -0 grep -IEn '(api[_-]?key|secret|password|token)\s*[:=]\s*["'"'"']?[A-Za-z0-9_\-]{12,}' 2>/dev/null || (echo "!! possible secret in tracked files" && exit 1)
	@echo "secret scan: clean"

verify: lint test secret-scan
