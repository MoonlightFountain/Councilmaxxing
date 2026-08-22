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
from collections import Counter
from datetime import date, timedelta
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext

try:  # package import (tests) vs. script import (Cloud Run: `python server.py`)
    from . import activity, api_client, graph
    from .api_client import UpstreamError
except ImportError:  # pragma: no cover
    import activity  # type: ignore
    import api_client  # type: ignore
    import graph  # type: ignore
    from api_client import UpstreamError  # type: ignore

VERSION = "1.1.0"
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
10. There are NO future meetings: a meeting appears only once its papers are published.
    next_meeting_estimate projects from past cadence - every date it returns is an ESTIMATE;
    say so and give the calendar_url.
11. The API `date` can sit a day BEFORE the date in the meeting name ("Council - Tuesday 28 July
    2026" -> 2026-07-27). recent_activity / next_meeting_estimate already prefer the name; with
    raw list_meetings, trust the name.
12. Meeting-name suffixes MOVED / NEW / CANCELLED are schedule-change signals - surface them.
    Use recent_activity(council, days) for "what happened this week" (3 calls instead of 15).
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
        "dates). For 'what did council X do this week' use recent_activity + next_meeting_estimate "
        "(no future meetings exist; estimates are labelled). Read resource councilgateway://guide "
        "for the full quirks list; prompt weekly_brief encodes the digest workflow."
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


# ----------------------------------------------------------------------------- activity / cadence tools


def _today() -> date:
    return date.today()


def _parse_date(s: str) -> date | None:
    s = (s or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError as e:
        raise ToolError(f"Bad date '{s}' - use YYYY-MM-DD") from e


def _scan_meetings(c: api_client.GatewayClient, council_id: int, date_from: date, date_to: date,
                   max_pages: int = 5) -> tuple[list[activity.ParsedMeeting], int, bool]:
    """Meetings in a window as ParsedMeeting (committee/date from the NAME), paging upstream (<=5x100)."""
    out: list[activity.ParsedMeeting] = []
    page, total = 1, 0
    while page <= max_pages:
        data = c.meetings(council_id, date_from.isoformat(), date_to.isoformat(), page, LIST_MAX)
        items = data.get("items") or []
        total = int(data.get("total") or 0)
        for m in items:
            out.append(activity.parse_meeting_name(m.get("name") or "", (m.get("date") or "")[:10] or None,
                                                   meeting_id=int(m["id"]), url=m.get("url")))
        if not items or page * LIST_MAX >= total:
            break
        page += 1
    return out, total, page * LIST_MAX < total


@mcp.tool
def recent_activity(council: str, days: int = 7, date_from: str = "", date_to: str = "", max_meetings: int = 10) -> dict:
    """One call for "what did this council do recently": meetings + decisions in a window.

    Returns {council, window, meetings:[{meeting_id, name, committee, date, date_source, time,
    flags:[MOVED|NEW|CANCELLED], n_documents, has_minutes, document_titles, topics, url}],
    meetings_total, meetings_truncated, decisions:[{decision_id, topline, outcome, decision_maker,
    date, is_key, money_gbp, topics, url}] (key decisions first), money_mentions (top 10 by amount),
    topic_counts, hint}. Dates come from the meeting NAME (the API date can lag a day). `days`
    default 7 (max 92) counted back from `date_to` (default today); or pass date_from/date_to.
    max_meetings default 10 (max 15) - each meeting costs one upstream call for its document titles.
    Follow with next_meeting_estimate for "what's coming" and get_document_text(find=) for quotes.
    """
    days = max(1, min(int(days), 92))
    max_meetings = max(1, min(int(max_meetings), 15))

    def run() -> dict[str, Any]:
        c = api_client.client()
        cid = c.resolve_council_id(council)
        if cid is None:
            raise ToolError("council is required")
        to = _parse_date(date_to) or _today()
        frm = _parse_date(date_from) or (to - timedelta(days=days))
        if frm > to:
            raise ToolError("date_from must be on or before date_to")
        # Upstream dates can lag the name by a day: widen the fetch by a day each side, then filter
        # on the name-derived date.
        parsed, total, more = _scan_meetings(c, cid, frm - timedelta(days=1), to + timedelta(days=1), max_pages=2)
        inwin = [p for p in parsed if p.date and frm <= p.date <= to]
        inwin.sort(key=lambda p: p.date, reverse=True)  # type: ignore[arg-type,return-value]
        truncated = max(0, len(inwin) - max_meetings) + (total - len(parsed) if more else 0)
        meetings: list[dict[str, Any]] = []
        for p in inwin[:max_meetings]:
            try:
                full = c.meeting(p.meeting_id)  # type: ignore[arg-type]
            except UpstreamError:
                full = {}
            docs = full.get("documents") or []
            titles = [t for t in (c.title_from_url(d.get("url")) for d in docs) if t]
            meetings.append({
                "meeting_id": p.meeting_id,
                "name": p.name,
                "committee": (full.get("committee") or {}).get("name") or p.committee,
                "date": p.date.isoformat(),  # type: ignore[union-attr]
                "date_source": p.date_source,
                "time": p.time,
                "flags": p.flags,
                "n_documents": len(docs),
                "has_minutes": any(str(d.get("is_minutes")).lower() == "true" for d in docs),
                "document_titles": titles[:12],
                "topics": activity.topics_for(" ".join(titles)),
                "url": p.url or full.get("url"),
            })
        dd = c.decisions(cid, frm.isoformat(), to.isoformat(), None, 1, LIST_MAX)
        decisions: list[dict[str, Any]] = []
        for d in dd.get("items", []):
            text = " ".join(x for x in (d.get("topline"), d.get("purpose")) if x)
            amounts = activity.money_in(text)
            decisions.append({
                "decision_id": int(d["id"]),
                "topline": d.get("topline"),
                "outcome": d.get("outcome") or None,
                "decision_maker": d.get("decision_maker"),
                "date": (d.get("date") or "")[:10] or None,
                "is_key": str(d.get("is_key")).lower() == "true",
                "money_gbp": max(amounts) if amounts else None,
                "topics": activity.topics_for(text),
                "url": d.get("url"),
            })
        decisions.sort(key=lambda d: (d["is_key"], d["date"] or ""), reverse=True)
        money = sorted((d for d in decisions if d["money_gbp"]), key=lambda d: -d["money_gbp"])[:10]
        counts: Counter[str] = Counter()
        for m in meetings:
            counts.update(m["topics"])
        for d in decisions:
            counts.update(d["topics"])
        notes: list[str] = []
        if not inwin:
            notes.append("No meetings with published papers in this window - a quiet period or papers not yet scraped; 'not found' is not 'did not happen'.")
        if truncated:
            notes.append(f"{truncated} further meeting(s) in the window not expanded (max_meetings={max_meetings}); raise max_meetings or narrow the window.")
        if int(dd.get("total") or 0) > LIST_MAX:
            notes.append(f"Only the first {LIST_MAX} of {dd.get('total')} decisions returned; narrow the window.")
        notes.append("Meeting dates are taken from the meeting name; money_gbp is the amount mentioned in the topline, not audited spend. Call next_meeting_estimate for what is coming (estimates only).")
        return {
            "council": c.council_name(cid),
            "council_id": cid,
            "window": {"from": frm.isoformat(), "to": to.isoformat()},
            "meetings": meetings,
            "meetings_total": len(inwin),
            "meetings_truncated": truncated,
            "decisions": decisions,
            "decisions_total": int(dd.get("total") or 0),
            "money_mentions": [{"decision_id": d["decision_id"], "money_gbp": d["money_gbp"], "topline": d["topline"], "url": d["url"]} for d in money],
            "topic_counts": dict(counts.most_common()),
            "hint": " ".join(notes),
        }

    return _guard(run)


def _committee_rows(c: api_client.GatewayClient, council: str, lookback_days: int) -> tuple[int, list[dict[str, Any]], bool]:
    cid = c.resolve_council_id(council)
    if cid is None:
        raise ToolError("council is required")
    today = _today()
    frm = today - timedelta(days=lookback_days)
    parsed, _total, more = _scan_meetings(c, cid, frm - timedelta(days=1), today + timedelta(days=1))
    parsed = [p for p in parsed if p.date and frm <= p.date <= today]
    return cid, activity.summarise_committees(parsed, today), more


@mcp.tool
def next_meeting_estimate(council: str, committee: str = "", lookback_days: int = 365) -> dict:
    """ESTIMATE when each committee next meets, from its past cadence - the dataset has no future
    meetings. Returns {estimate: true, council, as_of, calendar_url, committees:[{committee,
    meetings_seen, last_meeting, usual_weekday, usual_time, median_gap_days, estimated_next_date,
    window_days, confidence: high|medium|low|insufficient_data}]} sorted by estimated date.
    `committee` (optional, fuzzy: "cabinet", "planning") narrows to one. Always tell the user
    these are projections and point them to calendar_url to confirm. lookback_days max 730.
    """
    lookback = max(30, min(int(lookback_days), 730))

    def run() -> dict[str, Any]:
        c = api_client.client()
        cid, rows, more = _committee_rows(c, council, lookback)
        if committee.strip():
            from rapidfuzz import fuzz, process

            names = [r["committee"] for r in rows]
            best = process.extractOne(committee.strip(), names, scorer=fuzz.WRatio, score_cutoff=60) if names else None
            if not best:
                raise ToolError(f"No committee like '{committee}' in the last {lookback} days. Known: {', '.join(names[:25]) or 'none'}")
            rows = [r for r in rows if r["committee"] == best[0]]
        rec = c.council_by_id(cid) or {}
        return {
            "estimate": True,
            "council": rec.get("name"),
            "council_id": cid,
            "as_of": _today().isoformat(),
            "lookback_days": lookback,
            "calendar_url": rec.get("base_scrape_url"),
            "committees": rows[:25],
            "hint": "Projections from past meeting cadence (median gap, last date). The dataset contains no future meetings; "
                    "confirm on the council's calendar. confidence=high needs >=6 regular meetings and the last one recent."
                    + (" Lookback truncated at 500 meetings." if more else ""),
        }

    return _guard(run)


@mcp.tool
def list_committees(council: str, lookback_days: int = 365) -> dict:
    """Committees that have met at this council recently (derived from meeting names), with
    counts and first/last dates - use it to offer "which committees should I watch?" choices.
    """
    lookback = max(30, min(int(lookback_days), 730))

    def run() -> dict[str, Any]:
        c = api_client.client()
        cid, rows, more = _committee_rows(c, council, lookback)
        rows.sort(key=lambda r: (-r["meetings_seen"], r["committee"]))
        return {
            "council": c.council_name(cid),
            "council_id": cid,
            "lookback_days": lookback,
            "committees": [{k: r[k] for k in ("committee", "meetings_seen", "first_meeting_date", "usual_weekday", "usual_time")}
                           | {"last_meeting_date": (r["last_meeting"] or {}).get("date")} for r in rows],
            "truncated": more,
        }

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


@mcp.prompt
def weekly_brief(council: str, days: int = 7, topics: str = "") -> str:
    """Digest of one council's recent activity (met / decided / money / schedule changes / likely next), ending with a scheduled-task offer."""
    t = f" Topics the user cares about: {topics}." if topics else ""
    return (
        f"Produce a weekly brief for {council} covering the last {days} days.{t}\n\n"
        f"1. resolve_council(\"{council}\") to confirm the council (state the match).\n"
        f"2. recent_activity(council, days={days}) - meetings (committee, date, flags, document titles, topics), "
        "decisions (key first, money extracted), money_mentions, topic_counts. Report meetings_truncated if > 0.\n"
        "3. next_meeting_estimate(council) - ESTIMATES only; show the top 3 by date with confidence and the calendar_url.\n"
        "4. For at most 2 items the user would care about, get_document then get_document_text(find=...) for one quotable sentence.\n\n"
        "Write <= 250 words, every bullet with a link: Met / Decided (key first; fold 'approve recommendations' "
        "items into a count) / Money (top 3, say 'up to' when the text does) / Schedule changes (MOVED, NEW, CANCELLED) / "
        "On the agenda (2-4 notable document titles) / Likely next (label ESTIMATES, link calendar) / Not covered.\n"
        "A quiet week is still a brief: say so in one line and keep the 'Likely next' block.\n"
        "End with ONE offer: set this up as a weekly scheduled task with the exact prompt "
        f"'Run the council weekly brief for {council} (council_id <id>), last {days} days{', topics: ' + topics if topics else ''}'. "
        "Never send anything; drafts only."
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
