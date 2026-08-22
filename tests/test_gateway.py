"""Gateway MCP tests. Offline by default (mocked upstream); `COUNCIL_LIVE=1` adds live smoke tests."""

from __future__ import annotations

import json
import os
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastmcp import Client

from gateway import api_client, graph
from gateway.api_client import GatewayClient
from gateway.server import mcp

COUNCILS = [
    {"id": 1, "name": "Hackney", "council_type_label": "modern_gov", "majority_party": "LAB", "base_scrape_url": "https://hackney.moderngov.co.uk/x"},
    {"id": 2, "name": "Cheshire East", "council_type_label": "modern_gov", "majority_party": "NOC", "base_scrape_url": None},
    {"id": 3, "name": "Islington", "council_type_label": "modern_gov", "majority_party": "LAB", "base_scrape_url": None},
]
LONG_TEXT = ("Minutes of the Cabinet. " * 400) + "The Cabinet agreed to close the Clissold Leisure Centre for refurbishment from March. " + ("More text. " * 1500)


def _handler(request: httpx.Request) -> httpx.Response:
    p = urlparse(str(request.url))
    path = p.path.replace("/council-api", "")
    q = {k: v[0] for k, v in parse_qs(p.query).items()}
    if path == "/councils":
        return httpx.Response(200, json={"items": COUNCILS, "page": 1, "per_page": 100, "total": len(COUNCILS)})
    if path == "/search":
        if q.get("mode") == "classification":
            hits = [{"id": "c1", "score": 9, "source": {"organisation_ids": [1], "about": "Cabinet re LTNs", "keywords": ["low traffic neighbourhood", "transport"], "topline": "Cabinet agreed the LTN consultation."}, "highlight": {"keywords": ["<strong>low</strong>"]}, "record": {"id": "c1", "document_id": "100"}}]
            return httpx.Response(200, json={"total": 1, "mode": "classification", "hits": hits})
        if int(q.get("offset", 0)) >= 10000:
            return httpx.Response(500)
        hits = [
            {"id": 100, "score": 5, "source": {"id": 100, "meeting_id": 7, "meeting_name": "Cabinet - 1 Feb 2026", "organisation_ids": [1]}, "highlight": {"text": ["<strong>Low</strong> <strong>Traffic</strong> Neighbourhood scheme"]}, "record": {"id": "100", "url": "https://hackney.moderngov.co.uk/documents/s1/LTN+Report", "is_minutes": "False"}},
            {"id": 101, "score": 4, "source": {"id": 101, "meeting_id": 7, "meeting_name": "Cabinet - 1 Feb 2026", "organisation_ids": [1]}, "highlight": {"text": ["minutes mention <strong>traffic</strong>"]}, "record": {"id": "101", "url": "https://hackney.moderngov.co.uk/documents/s2/Minutes", "is_minutes": "True"}},
        ]
        return httpx.Response(200, json={"total": 2, "mode": "document", "hits": hits})
    if path == "/documents/100":
        body = {"id": "100", "source_type": "Meeting", "source_id": "7", "url": "https://hackney.moderngov.co.uk/documents/s1/LTN+Report", "kind": "unclassified", "extract_status": "success", "is_minutes": "False"}
        if q.get("include_text") == "true":
            body["text"] = LONG_TEXT
        return httpx.Response(200, json=body)
    if path == "/documents/100/classifications":
        return httpx.Response(200, json={"items": [{"id": 1, "document_id": 100, "model": "gpt", "output": {"topline": "Cabinet agreed the LTN consultation.", "about": "Cabinet re LTNs", "keywords": ["ltn"], "decisions": [{"summary": "Consult on LTN", "outcome": "Agreed", "contentiousness_score": 7, "extra": "x"}], "attendees": ["A Person"]}}], "total": 1})
    if path == "/documents/101":
        body = {"id": "101", "source_type": "Meeting", "source_id": "7", "url": "https://x/Minutes", "extract_status": "success", "is_minutes": "True"}
        if q.get("include_text") == "true":
            body["text"] = ""
        return httpx.Response(200, json=body)
    if path == "/documents/101/classifications":
        return httpx.Response(200, json={"items": [], "total": 0})
    if path == "/meetings/7":
        return httpx.Response(200, json={"id": "7", "council_id": "1", "name": "Cabinet - 1 Feb 2026", "date": "2026-02-01T00:00:00", "committee": {"name": "Cabinet"}, "attendees": [{"name": "Cllr A"}, "Cllr B"], "documents": [{"id": 100, "url": "https://x/LTN+Report", "is_minutes": "False"}], "decisions": [{"id": 55, "purpose": "Approve LTN", "date": "2026-02-01"}], "url": "https://x/m/7"})
    if path == "/meetings":
        if "date_from" not in q:  # totals probe from get_overview
            return httpx.Response(200, json={"items": [], "total": 130481})
        assert q.get("council_id") == "1" and q.get("date_from") == "2026-01-01"
        return httpx.Response(200, json={"items": [{"id": "7", "name": "Cabinet - 1 Feb 2026", "date": "2026-02-01T00:00:00", "topline": None, "url": "https://x/m/7"}], "page": int(q.get("page", 1)), "per_page": 1, "total": 3})
    if path == "/decisions":
        items = [{"id": "55", "council_id": "1", "purpose": "Approve LTN", "outcome": "Approved", "decision_maker": "Cabinet", "date": "2026-02-01", "is_key": "True", "topline": "LTN approved", "url": "https://x/d/55"}]
        return httpx.Response(200, json={"items": items, "page": 1, "per_page": 1, "total": 1})
    if path == "/documents":
        return httpx.Response(200, json={"items": [], "total": 1590525})
    return httpx.Response(404)


@pytest.fixture(autouse=True)
def mock_client(monkeypatch):
    api_client.set_client(GatewayClient(base="https://mock/council-api", transport=httpx.MockTransport(_handler)))
    monkeypatch.delenv("GRAPH_URL", raising=False)
    yield
    api_client.set_client(None)


def _data(res):
    sc = getattr(res, "structured_content", None)
    if sc:
        return sc.get("result", sc) if isinstance(sc, dict) and "result" in sc else sc
    return json.loads(res.content[0].text)


def test_resolve_council_fuzzy():
    c = api_client.client()
    assert c.resolve_council("hackney council")["match"]["council_id"] == 1
    assert c.resolve_council("Cheshire East Council")["match"]["name"] == "Cheshire East"
    r = c.resolve_council("Islingtn")
    assert r["match"]["name"] == "Islington" and r["match"]["score"] > 80
    assert len(r["alternates"]) <= 4
    assert c.resolve_council("2")["match"]["name"] == "Cheshire East"


async def test_tool_surface():
    async with Client(mcp) as client:
        tools = {t.name for t in await client.list_tools()}
        assert tools == {
            "resolve_council", "search_documents", "get_document", "get_document_text", "get_meeting",
            "list_meetings", "list_decisions", "get_overview", "find_connections", "trace_decision",
        }
        assert "list_councillors" not in tools
        res = [r.uri for r in await client.list_resources()]
        assert any(str(u) == "councilgateway://guide" for u in res)
        assert {p.name for p in await client.list_prompts()} == {"investigate_topic"}


async def test_search_merges_classified_first_and_dedupes():
    async with Client(mcp) as client:
        d = _data(await client.call_tool("search_documents", {"query": "low traffic", "council": "Hackney", "limit": 5}))
        ids = [r["document_id"] for r in d["results"]]
        assert ids == [100, 101]  # doc 100 from classification, doc 100 full-text hit deduped, 101 backfilled
        assert d["results"][0]["has_classification"] is True and d["results"][0]["snippet"].startswith("Cabinet agreed")
        assert d["results"][1]["meeting_name"] == "Cabinet - 1 Feb 2026" and d["results"][1]["is_minutes"] is True
        assert d["results"][1]["snippet"] == "minutes mention traffic"
        assert d["council"] == "Hackney" and d["cursor"] is None
        d2 = _data(await client.call_tool("search_documents", {"query": "low traffic", "scope": "classified_only"}))
        assert [r["document_id"] for r in d2["results"]] == [100]
        bad = await client.call_tool("search_documents", {"query": "x"}, raise_on_error=False)
        assert bad.is_error


async def test_get_document_and_text_find():
    async with Client(mcp) as client:
        d = _data(await client.call_tool("get_document", {"document_id": 100}))
        assert d["text_length_chars"] == len(LONG_TEXT)
        assert d["pdf_url"].endswith("/documents/100/file")
        assert d["classification"]["decisions"] == [{"summary": "Consult on LTN", "outcome": "Agreed", "contentiousness_score": 7}]
        assert "find" in d["hint"]
        t = _data(await client.call_tool("get_document_text", {"document_id": 100, "find": "clissold leisure", "max_chars": 600}))
        assert t["matched_at"] == LONG_TEXT.lower().index("clissold leisure")
        assert "Clissold Leisure Centre" in t["text"] and len(t["text"]) <= 600
        assert t["next_offset"] and t["total_chars"] == len(LONG_TEXT)
        empty = _data(await client.call_tool("get_document", {"document_id": 101}))
        assert empty["text_length_chars"] == 0 and "do not call get_document_text" in empty["hint"]
        miss = _data(await client.call_tool("get_document_text", {"document_id": 100, "find": "zzz-not-here"}))
        assert miss["matched_at"] is None and "not found" in miss["hint"]


async def test_meeting_lists_and_cursor():
    async with Client(mcp) as client:
        m = _data(await client.call_tool("get_meeting", {"meeting_id": 7}))
        assert m["committee"] == "Cabinet" and m["attendees"] == ["Cllr A", "Cllr B"]
        assert m["documents"] == [{"document_id": 100, "title": "LTN Report", "is_minutes": False}]
        assert m["decisions"][0]["decision_id"] == 55
        lm = _data(await client.call_tool("list_meetings", {"council": "hackney", "date_from": "2026-01-01", "limit": 1}))
        assert lm["total"] == 3 and lm["cursor"]
        lm2 = _data(await client.call_tool("list_meetings", {"council": "hackney", "date_from": "2026-01-01", "limit": 1, "cursor": lm["cursor"]}))
        assert lm2["meetings"]
        ld = _data(await client.call_tool("list_decisions", {"council": "Hackney", "is_key": True}))
        assert ld["decisions"][0]["is_key"] is True and ld["decisions"][0]["council"] == "Hackney"
        bad = await client.call_tool("list_meetings", {"council": "hackney", "cursor": "not-a-cursor"}, raise_on_error=False)
        assert bad.is_error


async def test_graph_tools_refuse_honestly_without_backend():
    async with Client(mcp) as client:
        r = _data(await client.call_tool("trace_decision", {"decision_id": "55"}))
        assert r["available"] is False and "graph backend" in r["hint"]
        r = _data(await client.call_tool("find_connections", {"entity_type": "meeting", "entity_id": "7", "depth": 5}))
        assert r["available"] is False
        bad = await client.call_tool("find_connections", {"entity_type": "planet", "entity_id": "x"}, raise_on_error=False)
        assert bad.is_error
        ov = _data(await client.call_tool("get_overview", {}))
        assert ov["graph_features"] == "unavailable" and ov["totals"]["councils"] == 3


def test_graph_url_checked_at_request_time(monkeypatch):
    assert graph.available() is False
    monkeypatch.setenv("GRAPH_URL", "http://127.0.0.1:9/graph")
    assert graph.available() is True
    r = graph.trace_decision("55")  # backend not really there -> error surfaced, not a crash
    assert r["available"] is True and "error" in r


def test_rate_limiter_is_per_ip(monkeypatch):
    from gateway import server

    monkeypatch.setattr(server, "_client_ip", lambda: "10.0.0.1")
    server._buckets.clear()
    for _ in range(server.RATE_LIMIT_PER_MIN):
        server._rate_limit()
    with pytest.raises(Exception, match="Rate limit"):
        server._rate_limit()
    monkeypatch.setattr(server, "_client_ip", lambda: "10.0.0.2")
    server._rate_limit()  # a different client is unaffected


# ----------------------------------------------------------------------------- live smoke


live = pytest.mark.skipif(not os.environ.get("COUNCIL_LIVE"), reason="set COUNCIL_LIVE=1 to hit the real API")


@live
async def test_live_end_to_end():
    api_client.set_client(GatewayClient())
    async with Client(mcp) as client:
        ov = _data(await client.call_tool("get_overview", {}))
        assert ov["totals"]["councils"] == 320 and ov["totals"]["documents"] > 1_000_000
        rc = _data(await client.call_tool("resolve_council", {"name": "Hackney"}))
        assert rc["match"]["name"] == "Hackney"
        s = _data(await client.call_tool("search_documents", {"query": "low traffic neighbourhood", "council": "Hackney", "limit": 5}))
        assert s["results"], s
        doc_id = s["results"][0]["document_id"]
        d = _data(await client.call_tool("get_document", {"document_id": doc_id}))
        assert d["pdf_url"].endswith("/file")
        if d["text_length_chars"]:
            t = _data(await client.call_tool("get_document_text", {"document_id": doc_id, "find": "traffic", "max_chars": 2000}))
            assert t["text"]
        hov = _data(await client.call_tool("get_overview", {"council": "Hackney"}))
        assert hov["counts"]["meetings"] > 0
        lm = _data(await client.call_tool("list_meetings", {"council": "Hackney", "date_from": "2026-06-01", "limit": 3}))
        assert lm["total"] >= 0
        if lm["meetings"]:
            m = _data(await client.call_tool("get_meeting", {"meeting_id": lm["meetings"][0]["meeting_id"]}))
            assert m["council"] == "Hackney"
