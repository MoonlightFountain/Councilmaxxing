"""Acceptance for B1: one MCP tool call round-trips in an MCP client (in-process AND over stdio)."""

import json
import os
import sys

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from councilgraph.mcp_server import mcp


def _payload(result):
    # fastmcp returns structured content when available, else text blocks
    if getattr(result, "structured_content", None):
        sc = result.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) else sc
    return json.loads(result.content[0].text)


async def test_in_process_roundtrip():
    async with Client(mcp) as client:
        tools = {t.name for t in await client.list_tools()}
        assert {"party_composition", "activity_summary", "find_signals", "list_councils", "data_status"} <= tools
        res = await client.call_tool("party_composition", {"council": "southend"})
        data = _payload(res)
        assert data["council"] == "Southend-on-Sea"
        assert data["seats_by_party"]["Labour"] == 6
        res = await client.call_tool("find_signals", {"term_group": "closure", "council": "Southend-on-Sea"})
        data = _payload(res)
        assert data["count"] >= 1 and data["signals"][0]["status"] == "machine_candidate"
        res = await client.call_tool("party_composition", {"council": "Narnia"})
        assert _payload(res)["error"] == "council_not_found"


async def test_stdio_roundtrip():
    transport = StdioTransport(
        command=sys.executable,
        args=["-m", "councilgraph.mcp_server"],
        env={**os.environ, "COUNCILGRAPH_DUCKDB_PATH": os.environ["COUNCILGRAPH_DUCKDB_PATH"]},
    )
    async with Client(transport) as client:
        res = await client.call_tool("activity_summary", {"council": "Southend-on-Sea"})
        data = _payload(res)
        assert data["meeting_count"] == 2 and data["decision_count"] == 1
