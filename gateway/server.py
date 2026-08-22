"""Council Gateway MCP server - bring your own LLM to 320 UK councils.

Task-shaped tools over the Council Gateway API (councilgateway.poteris.co.uk): resolve a council by
name, search summaries-first with full-text fallback, triage a document by its topline, jump to the
passage you need inside a 200-page minutes PDF. Two graph tools are always registered and answer
honestly when the graph backend is not configured (GRAPH_URL).

Run (stdio, Claude Desktop / Claude Code):   python server.py
Run (streamable HTTP, stateless, Cloud Run): PORT=8080 python server.py   -> http://host:8080/mcp
"""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext

try:  # package import (tests) vs. script import (Cloud Run: `python server.py`)
    from . import api_client, graph
    from .api_client import UpstreamError
except ImportError:  # pragma: no cover
    import api_client  # type: ignore
    import graph  # type: ignore
    from api_client import UpstreamError  # type: ignore

VERSION = "1.0.0"
# Shared egress IPs (claude.ai, ChatGPT) mean one "client" can be a whole room - keep this generous.
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "300"))
SEARCH_MAX = 25
LIST_MAX = 100
TEXT_DEFAULT = 20_000
TEXT_MAX = 60_000

GUIDE = """# Council Gateway MCP - quirks guide

Coverage: 320 UK councils (of ~400), ~130k meetings, ~1.59M documents with extracted text, ~179k
formal decisions (~35k flagged "key"). Meeting-centric; strongest from Nov 2023 to present. "Not
found here" never means "didn't happen" - say so.

1. People data is NOT available (/people is empty). Attendee names appear only inside get_meeting
   and inside document classifications. Do not promise councillor voting records.
2. Classifications (LLM-derived topline/keywords/decisions) exist for only a small fraction of
   documents. search_documents runs classification-first then backfills full-text; absence of a
   classification is not absence of relevance.
3. extract_status=success can still mean empty text. Check text_length_chars from get_document
   before calling get_document_text.
4. Full minutes are huge. Always use get_document_text with `find` and/or paging (next_offset);
   never ask for everything.
5. Search has NO date filter. To look at a period, use list_meetings / list_decisions with
   date_from/date_to, then read documents from those meetings.
6. Search results beyond ~10k are unavailable upstream; narrow by council or query instead of
   paging deep. Page size is capped at 25.
7. list endpoints have no server-side sort; "latest" means a date_from window, not list order.
8. Every answer should quote the exact passage and give the pdf_url / source link ("receipts").
9. Graph tools (find_connections, trace_decision) answer {available:false} unless the graph
   backend is configured; everything else works regardless.
"""

log = logging.getLogger("council-gateway")
logging.basicConfig(level=logging.INFO, format="%(message)s")


class CallLogger(Middleware):
    """One structured log line per tool call (Cloud Run logs) - lets us narrate the cascade."""

    async def on_call_tool(self, context: MiddlewareContext, call_next):
        t = time.monotonic()
        msg = context.message
        name = getattr(msg, "name", "?")
        args = getattr(msg, "arguments", None) or {}
        try:
            result = await call_next(context)
        except Exception as e:
            log.warning(json.dumps({"tool": name, "args": args, "ms": int((time.monotonic() - t) * 1000), "error": str(e)[:200]}))
            raise
        log.info(json.dumps({"tool": name, "args": args, "ms": int((time.monotonic() - t) * 1000), "ok": True}))
        return result


mcp = FastMCP(
    "council-gateway",
    version=VERSION,
    middleware=[CallLogger()],
    instructions=(
        "UK local-council records: 320 councils, ~130k meetings, ~1.59M documents (extracted minutes "
        "text), ~179k decisions. Typical flow: resolve_council -> search_documents (summary-first, "
        "full-text fallback) -> get_document (topline triage, check text_length_chars) -> "
        "get_document_text with `find` to pull the exact passage -> quote it with pdf_url. "
        "No people/voting data; search has no date filter (use list_meetings/list_decisions for "
        "dates). Read resource councilgateway://guide for the full quirks list."
    ),
)

# ----------------------------------------------------------------------------- rate limiting


class _Bucket:
    __slots__ = ("tokens", "updated")

    def __init__(self) -> None:
        self.tokens = float(RATE_LIMIT_PER_MIN)
        self.updated = time.monotonic()


_buckets: dict[str, _Bucket] = {}
_buckets_lock = threading.Lock()


def _client_ip() -> str | None:
    try:
        from fastmcp.server.dependencies import get_http_request

        req = get_http_request()
    except Exception:
        return None  # stdio or no request context -> no limiting
    fwd = req.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return req.client.host if req.client else None


def _rate_limit() -> None:
    ip = _client_ip()
    if not ip:
        return
    now = time.monotonic()
    with _buckets_lock:
        b = _buckets.get(ip)
        if b is None:
            b = _buckets[ip] = _Bucket()
            if len(_buckets) > 10_000:  # crude memory bound
                _buckets.clear()
                _buckets[ip] = b
        b.tokens = min(float(RATE_LIMIT_PER_MIN), b.tokens + (now - b.updated) * RATE_LIMIT_PER_MIN / 60.0)
        b.updated = now
        if b.tokens < 1.0:
            raise ToolError(
                f"Rate limit: this server allows {RATE_LIMIT_PER_MIN} tool calls per minute per client "
                "to protect the upstream open-data API. Please wait a moment and retry."
            )
        b.tokens -= 1.0


def _guard(fn, *args, **kwargs):
    _rate_limit()
    try:
        return fn(*args, **kwargs)
    except UpstreamError as e:
        raise ToolError(str(e)) from e


# ----------------------------------------------------------------------------- cursors


def _enc(d: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).decode()


def _dec(cursor: str | None) -> dict[str, Any]:
    if not cursor:
        return {}
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
    except Exception as e:
        raise ToolError("Invalid cursor - pass the cursor string exactly as returned by the previous call.") from e


# ----------------------------------------------------------------------------- 1.1 resolve_council


@mcp.tool
def resolve_council(name: str) -> dict:
    """Resolve a council name ("Hackney", "Barnet council", "Cheshire East") to its council_id.

    Returns the best match plus up to 4 alternates with match scores (100 = exact). Fuzzy,
    instant, no upstream call after warm-up. Other tools accept a name directly, so call this
    when you need to confirm WHICH council the user means or when a name is ambiguous.
    """
    return _guard(api_client.client().resolve_council, name)


# ----------------------------------------------------------------------------- 1.2 search_documents


def _doc_hit(c: api_client.GatewayClient, h: dict[str, Any]) -> dict[str, Any]:
    src = h.get("source") or {}
    rec = h.get("record") or {}
    hl = h.get("highlight") or {}
    snippets = [c.strip_highlight(s) for v in hl.values() for s in v][:2]
    org_ids = src.get("organisation_ids") or []
    return {
        "document_id": int(rec.get("id") or src.get("id")),
        "title": c.title_from_url(rec.get("url")),
        "council": c.council_name(org_ids[0]) if org_ids else None,
        "meeting_id": src.get("meeting_id"),
        "meeting_name": src.get("meeting_name"),
        "snippet": " … ".join(snippets) or None,
        "is_minutes": str(rec.get("is_minutes")).lower() == "true",
        "has_classification": False,
    }


def _class_hit(c: api_client.GatewayClient, h: dict[str, Any]) -> dict[str, Any] | None:
    src = h.get("source") or {}
    rec = h.get("record") or {}
    doc_id = rec.get("document_id")
    if not doc_id:
        return None
    org_ids = src.get("organisation_ids") or []
    keywords = src.get("keywords") or []
    return {
        "document_id": int(doc_id),
        "title": src.get("about") or None,
        "council": c.council_name(org_ids[0]) if org_ids else None,
        "meeting_id": None,
        "meeting_name": None,
        "snippet": src.get("topline") or None,
        "keywords": keywords[:8] if isinstance(keywords, list) else keywords,
        "is_minutes": None,
        "has_classification": True,
    }


@mcp.tool
def search_documents(
    query: str,
    council: str = "",
    scope: str = "all",
    limit: int = 10,
    cursor: str = "",
) -> dict:
    """Search council documents (minutes, agendas, reports, decisions) across 320 UK councils.

    Summary-first: hits with an AI classification (topline, keywords) come first, then full-text
    hits are backfilled and de-duplicated. Each hit has a document_id for get_document /
    get_document_text. `council` = name or id (optional). `scope` = "all" (default) or
    "classified_only". `limit` max 25. Pass back `cursor` for the next page.
    NO date filter exists upstream - for a time window use list_meetings / list_decisions.
    Full-text hits carry meeting_id/meeting_name; classified hits carry keywords + topline instead.
    """
    if len(query.strip()) < 2:
        raise ToolError("query must be at least 2 characters")
    if scope not in ("all", "classified_only"):
        raise ToolError('scope must be "all" or "classified_only"')
    limit = max(1, min(int(limit), SEARCH_MAX))

    def run() -> dict[str, Any]:
        c = api_client.client()
        council_id = c.resolve_council_id(council)
        st = _dec(cursor) or {"mode": "classification", "offset": 0, "seen": []}
        results: list[dict[str, Any]] = []
        seen: set[int] = set(st.get("seen", []))
        totals: dict[str, int] = {}
        hint: str | None = None
        mode, offset = st["mode"], int(st["offset"])
        next_cursor: str | None = None

        if mode == "classification":
            data = c.search(query, "classification", council_id, limit, offset)
            totals["classified"] = int(data.get("total") or 0)
            hits = [x for x in (_class_hit(c, h) for h in data.get("hits", [])) if x]
            for x in hits:
                if x["document_id"] not in seen:
                    seen.add(x["document_id"])
                    results.append(x)
            consumed = len(data.get("hits", []))
            if consumed and offset + consumed < totals["classified"] and len(results) >= limit:
                next_cursor = _enc({"mode": "classification", "offset": offset + consumed, "seen": []})
            else:
                mode, offset = "document", 0  # fall through to full-text backfill
                if scope == "classified_only":
                    mode = "done"

        if mode == "document" and len(results) < limit:
            want = limit - len(results)
            try:
                data = c.search(query, "document", council_id, want, offset)
            except UpstreamError as e:
                if "Result window" in str(e):
                    data, hint = {"total": None, "hits": []}, str(e)
                else:
                    raise
            if data.get("total") is not None:
                totals["full_text"] = int(data.get("total") or 0)
            raw_hits = data.get("hits", [])
            for h in raw_hits:
                x = _doc_hit(c, h)
                if x["document_id"] not in seen:
                    seen.add(x["document_id"])
                    results.append(x)
            consumed = len(raw_hits)
            new_offset = offset + consumed
            if consumed and new_offset < (totals.get("full_text") or 0):
                if new_offset > api_client.SEARCH_MAX_OFFSET:
                    hint = "narrow your query or filter by council - upstream cannot page past ~10k results"
                else:
                    next_cursor = _enc({"mode": "document", "offset": new_offset, "seen": sorted(seen)[-200:]})

        out: dict[str, Any] = {
            "total": {"classified": totals.get("classified", 0), "full_text": totals.get("full_text")},
            "council": c.council_name(council_id) if council_id else None,
            "results": results[:limit],
            "cursor": next_cursor,
        }
        if hint:
            out["hint"] = hint
        elif not results:
            out["hint"] = "No hits. Try a shorter/different phrase, drop the council filter, or browse list_meetings for the period."
        return out

    return _guard(run)


# ----------------------------------------------------------------------------- 1.3 get_document


@mcp.tool
def get_document(document_id: int) -> dict:
    """Cheap 'should I read this?' step for one document.

    Returns metadata (title, council, meeting, flags, text_length_chars), the AI classification
    block if one exists (topline, about, keywords, extracted decisions, attendee names), a stable
    pdf_url to the original PDF, and a hint on whether get_document_text is worth calling
    (text_length_chars can be 0 even when extraction 'succeeded').
    """

    def run() -> dict[str, Any]:
        c = api_client.client()
        d = c.document(document_id, include_text=True)  # also warms the text cache
        text_len = len(d.get("text") or "")
        cls = c.document_classification(document_id)
        out: dict[str, Any] = {
            "document_id": int(d["id"]),
            "title": c.title_from_url(d.get("url")),
            "source_type": d.get("source_type"),
            "source_id": d.get("source_id"),
            "meeting_id": d.get("source_id") if d.get("source_type") == "Meeting" else None,
            "decision_id": d.get("source_id") if d.get("source_type") == "Decision" else None,
            "is_minutes": str(d.get("is_minutes")).lower() == "true",
            "kind": d.get("kind"),
            "extract_status": d.get("extract_status"),
            "text_length_chars": text_len,
            "pdf_url": c.pdf_url(document_id),
            "source_url": d.get("url"),
            "classification": None,
        }
        if cls:
            o = cls.get("output") or {}
            decisions = o.get("decisions") or []
            out["classification"] = {
                "topline": o.get("topline"),
                "about": o.get("about"),
                "keywords": o.get("keywords"),
                "decisions": [
                    {k: dd.get(k) for k in ("summary", "outcome", "contentiousness_score") if k in dd}
                    for dd in decisions if isinstance(dd, dict)
                ][:10],
                "attendees": (o.get("attendees") or [])[:40],
                "model": cls.get("model"),
            }
        if text_len == 0:
            out["hint"] = "No extracted text for this document - do not call get_document_text; use pdf_url or another document from the same meeting."
        elif text_len > TEXT_DEFAULT:
            out["hint"] = f"Long document ({text_len:,} chars). Use get_document_text with `find` or page with next_offset."
        else:
            out["hint"] = "Short document - one get_document_text call returns all of it."
        return out

    return _guard(run)


# ----------------------------------------------------------------------------- 1.4 get_document_text


@mcp.tool
def get_document_text(document_id: int, max_chars: int = TEXT_DEFAULT, offset: int = 0, find: str = "") -> dict:
    """Read the extracted text of a document in deliberate chunks.

    max_chars default 20,000 (~5k tokens), max 60,000. Page with `offset` / `next_offset`.
    `find`: jump straight to a window centred on the first case-insensitive match of a phrase
    (e.g. find="leisure centre") - the fastest way to pull an exact quotable passage from
    hundreds of pages. matched_at is the character offset of the match, or null if not found.
    """
    max_chars = max(500, min(int(max_chars), TEXT_MAX))

    def run() -> dict[str, Any]:
        text = api_client.client().document_text(document_id)
        total = len(text)
        start = max(0, int(offset))
        matched_at: int | None = None
        if find.strip():
            idx = text.lower().find(find.strip().lower(), start)
            if idx == -1 and start > 0:
                idx = text.lower().find(find.strip().lower())
            if idx != -1:
                matched_at = idx
                start = max(0, idx - max_chars // 2)
        end = min(total, start + max_chars)
        out: dict[str, Any] = {
            "document_id": int(document_id),
            "text": text[start:end],
            "total_chars": total,
            "offset": start,
            "next_offset": end if end < total else None,
            "matched_at": matched_at,
        }
        if total == 0:
            out["hint"] = "This document has no extracted text."
        elif find.strip() and matched_at is None:
            out["hint"] = f"'{find}' not found in this document; returned text from offset {start}. Try a shorter phrase or another document."
        return out

    return _guard(run)


# ----------------------------------------------------------------------------- 1.5 get_meeting


@mcp.tool
def get_meeting(meeting_id: int) -> dict:
    """One meeting in compact form: name, committee, date, topline, attendee names, documents
    ({document_id, title, is_minutes}) and decisions ({decision_id, purpose, date}).
    Use a document_id from here with get_document / get_document_text.
    """

    def run() -> dict[str, Any]:
        c = api_client.client()
        m = c.meeting(meeting_id)
        docs = m.get("documents") or []
        decisions = m.get("decisions") or []
        attendees = [
            (a.get("name") if isinstance(a, dict) else str(a)) for a in (m.get("attendees") or [])
        ]
        return {
            "meeting_id": int(m["id"]),
            "name": m.get("name"),
            "council": c.council_name(m.get("council_id")),
            "council_id": m.get("council_id"),
            "committee": (m.get("committee") or {}).get("name"),
            "date": (m.get("date") or "")[:10] or None,
            "topline": m.get("topline"),
            "about": m.get("about"),
            "attendees": attendees[:60],
            "additional_attendees": (m.get("additional_attendees") or [])[:30],
            "documents": [
                {"document_id": int(d["id"]), "title": c.title_from_url(d.get("url")),
                 "is_minutes": str(d.get("is_minutes")).lower() == "true"}
                for d in docs
            ],
            "decisions": [
                {"decision_id": int(d["id"]), "purpose": d.get("purpose") or d.get("topline"),
                 "date": (d.get("date") or "")[:10] or None}
                for d in decisions if isinstance(d, dict) and d.get("id")
            ],
            "url": m.get("url"),
            "n_documents": len(docs),
        }

    return _guard(run)


# ----------------------------------------------------------------------------- 1.6 list_meetings


def _page_cursor(page: int, per_page: int, total: int) -> str | None:
    return _enc({"page": page + 1}) if page * per_page < total else None


@mcp.tool
def list_meetings(council: str, date_from: str = "", date_to: str = "", limit: int = 20, cursor: str = "") -> dict:
    """List a council's meetings, ideally within a date window (YYYY-MM-DD; both supported).

    Returns {total, council, meetings:[{meeting_id, name, date, topline, url}], cursor}.
    No server-side sort upstream: "latest meetings" means a recent date_from window, not
    assuming order. limit max 100.
    """
    limit = max(1, min(int(limit), LIST_MAX))

    def run() -> dict[str, Any]:
        c = api_client.client()
        council_id = c.resolve_council_id(council)
        if council_id is None:
            raise ToolError("council is required")
        page = int(_dec(cursor).get("page", 1))
        data = c.meetings(council_id, date_from or None, date_to or None, page, limit)
        total = int(data.get("total") or 0)
        return {
            "total": total,
            "council": c.council_name(council_id),
            "meetings": [
                {"meeting_id": int(m["id"]), "name": m.get("name"), "date": (m.get("date") or "")[:10] or None,
                 "topline": m.get("topline"), "url": m.get("url")}
                for m in data.get("items", [])
            ],
            "cursor": _page_cursor(page, limit, total),
        }

    return _guard(run)


# ----------------------------------------------------------------------------- 1.7 list_decisions


@mcp.tool
def list_decisions(
    council: str = "",
    date_from: str = "",
    date_to: str = "",
    is_key: bool | None = None,
    limit: int = 20,
    cursor: str = "",
) -> dict:
    """List formal decisions (~179k; ~35k flagged key). Filter by council (name/id), date window
    (YYYY-MM-DD) and is_key. Returns {total, decisions:[{decision_id, purpose, outcome,
    decision_maker, date, is_key, topline, council, url}], cursor}. limit max 100.
    """
    limit = max(1, min(int(limit), LIST_MAX))

    def run() -> dict[str, Any]:
        c = api_client.client()
        council_id = c.resolve_council_id(council)
        page = int(_dec(cursor).get("page", 1))
        data = c.decisions(council_id, date_from or None, date_to or None, is_key, page, limit)
        total = int(data.get("total") or 0)
        return {
            "total": total,
            "council": c.council_name(council_id) if council_id else None,
            "decisions": [
                {"decision_id": int(d["id"]), "purpose": d.get("purpose"), "outcome": d.get("outcome"),
                 "decision_maker": d.get("decision_maker"), "date": (d.get("date") or "")[:10] or None,
                 "is_key": str(d.get("is_key")).lower() == "true", "topline": d.get("topline"),
                 "council": c.council_name(d.get("council_id")), "url": d.get("url")}
                for d in data.get("items", [])
            ],
            "cursor": _page_cursor(page, limit, total),
        }

    return _guard(run)


# ----------------------------------------------------------------------------- 1.8 get_overview


@mcp.tool
def get_overview(council: str = "") -> dict:
    """Ground yourself: with no args, dataset totals (councils, meetings, documents, decisions)
    and coverage caveats; with a council, that council's meeting/document/decision counts and
    majority party. Also reports whether graph features are available. Cheap - use it first.
    """

    def run() -> dict[str, Any]:
        c = api_client.client()
        graph_line = "available" if graph.available() else "unavailable"
        if not council.strip():
            t = c.dataset_totals()
            return {
                "scope": "dataset",
                "totals": t,
                "totals_note": f"Unfiltered totals live; key_decisions/minutes_documents are constants measured {t.get('as_of')} (filtered counts time out upstream).",
                "coverage": "UK local government, meeting-centric, strongest Nov 2023 to present; 320 of ~400 councils. 'Not found' never means 'did not happen'.",
                "people_data": "not available (/people is empty); attendee names appear inside get_meeting and classifications",
                "graph_features": graph_line,
                "server_version": VERSION,
            }
        cid = c.resolve_council_id(council)
        rec = c.council_by_id(cid) or {}
        counts = c.council_counts(cid)
        out: dict[str, Any] = {
            "scope": "council",
            "council_id": cid,
            "name": rec.get("name"),
            "type": rec.get("council_type_label"),
            "majority_party": rec.get("majority_party"),
            "committee_system_url": rec.get("base_scrape_url"),
            "counts": counts,
            "graph_features": graph_line,
        }
        if any(v is None for v in counts.values()):
            out["hint"] = "Some per-council counts were unavailable (upstream count queries are slow); null means unknown, not zero. Use search_documents totals or list_meetings/list_decisions instead."
        return out

    return _guard(run)


# ----------------------------------------------------------------------------- graph tools (always registered)


@mcp.tool
def find_connections(entity_type: str, entity_id: str, depth: int = 1) -> dict:
    """Graph: entities connected to a council / committee / meeting / decision / document / person
    up to `depth` hops (max 2). Returns {available:false, hint} when the graph backend is not
    configured on this server - document search and text tools still work in that case.
    """
    et = entity_type.strip().lower()
    if et not in graph.ENTITY_TYPES:
        raise ToolError(f"entity_type must be one of {', '.join(graph.ENTITY_TYPES)}")
    _rate_limit()
    return graph.find_connections(et, entity_id, depth)


@mcp.tool
def trace_decision(decision_id: str) -> dict:
    """Graph: trace one decision back through meeting -> committee -> council, with attendees.
    Returns {available:false, hint} when the graph backend is not configured on this server.
    """
    _rate_limit()
    return graph.trace_decision(decision_id)


# ----------------------------------------------------------------------------- resource + prompt


@mcp.resource("councilgateway://guide", mime_type="text/markdown", description="Quirks, coverage and recommended flow for this dataset")
def guide() -> str:
    return GUIDE


@mcp.prompt
def investigate_topic(topic: str, council: str = "") -> str:
    """Recommended investigation flow for a topic, optionally within one council."""
    where = f" at {council}" if council else ""
    return (
        f"Investigate what UK councils{where} have recorded about: {topic}.\n\n"
        "Follow this flow and keep receipts:\n"
        f"1. {'resolve_council(\"' + council + '\") to confirm the council, then ' if council else ''}"
        "get_overview to understand coverage.\n"
        f"2. search_documents(query=\"{topic}\"{', council=\"' + council + '\"' if council else ''}) - classified hits first; "
        "read the toplines.\n"
        "3. For the 2-3 most relevant hits call get_document: use the topline/keywords to triage and check text_length_chars.\n"
        f"4. Call get_document_text(document_id, find=\"{topic}\") to pull the exact passage; page with next_offset only if needed.\n"
        "5. Answer with verbatim quotes, the meeting name/date, and the pdf_url for each claim. "
        "State clearly when nothing was found (coverage is incomplete) - never present absence as proof."
    )


def _warm_up() -> None:
    """Pre-load the council list so the first real call doesn't pay the 2s warm-up."""
    try:
        n = len(api_client.client().councils())
        log.info(json.dumps({"warmup": "councils", "count": n}))
    except Exception as e:  # never block startup
        log.warning(json.dumps({"warmup": "failed", "error": str(e)[:200]}))


if __name__ == "__main__":
    threading.Thread(target=_warm_up, daemon=True).start()
    port = os.environ.get("PORT")
    if port:
        mcp.run(transport="http", host="0.0.0.0", port=int(port), path="/mcp", stateless_http=True)
    else:
        mcp.run()
