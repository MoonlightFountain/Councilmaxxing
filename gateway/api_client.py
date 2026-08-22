"""Thin adapter over the Council Gateway API (read-only, no auth).

Every MCP tool goes through this module - never httpx directly - so the graph backend (graph.py)
can be swapped in behind the same function shapes without touching tool code.

Verified against https://councilgateway.poteris.co.uk/council-api/openapi.json on 22 Aug 2026:
  GET /councils, /councils/{id}, /meetings, /meetings/{id}, /documents/{id}?include_text,
  /documents/{id}/classifications, /documents/{id}/file (302 -> 600s signed URL), /decisions,
  /search?q&council_id&mode=document|classification&size&offset  (size=100 -> 500; offset>=10000 -> 500)
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict
from typing import Any
from urllib.parse import unquote

import httpx
from rapidfuzz import fuzz, process

DEFAULT_BASE = "https://councilgateway.poteris.co.uk/council-api"
TIMEOUT = 20.0
TEXT_CACHE_SIZE = 50
COUNCIL_CACHE_TTL = 6 * 3600
TOTALS_CACHE_TTL = 600
SEARCH_MAX_OFFSET = 9_900  # upstream 500s at offset >= 10,000
# Filtered count queries time out upstream; these were measured live on 22 Aug 2026.
KNOWN_TOTALS = {"meetings": 130_481, "documents": 1_590_525, "decisions": 179_198, "key_decisions": 35_152, "minutes_documents": 6_471}
KNOWN_TOTALS_AS_OF = "2026-08-22"

_STRIP_WORDS = re.compile(
    r"\b(london borough of|royal borough of|city of|metropolitan|borough|district|county|city|council|unitary|the)\b",
    re.IGNORECASE,
)


def base_url() -> str:
    return os.environ.get("COUNCIL_API_BASE", DEFAULT_BASE).rstrip("/")


class UpstreamError(RuntimeError):
    """Upstream returned an error we can't do anything about; message is safe to show an agent."""


class GatewayClient:
    def __init__(self, base: str | None = None, transport: httpx.BaseTransport | None = None):
        self._base = base or base_url()
        self._http = httpx.Client(base_url=self._base, timeout=TIMEOUT, transport=transport,
                                  headers={"User-Agent": "council-gateway-mcp/1.0 (+hack day)"})
        self._lock = threading.Lock()
        self._councils: list[dict[str, Any]] | None = None
        self._councils_at = 0.0
        self._totals: dict[str, Any] | None = None
        self._totals_at = 0.0
        self._text_cache: OrderedDict[int, str] = OrderedDict()

    # ------------------------------------------------------------------ low level

    def get(self, path: str, **params: Any) -> Any:
        params = {k: v for k, v in params.items() if v is not None and v != ""}
        try:
            r = self._http.get(path, params=params)
        except httpx.TimeoutException as e:
            raise UpstreamError(f"Council Gateway timed out after {TIMEOUT:.0f}s on {path}") from e
        except httpx.HTTPError as e:
            raise UpstreamError(f"Council Gateway unreachable: {e.__class__.__name__}") from e
        if r.status_code == 404:
            raise UpstreamError(f"Not found upstream: {path}")
        if r.status_code >= 400:
            raise UpstreamError(f"Council Gateway returned HTTP {r.status_code} for {path}")
        return r.json()

    # ------------------------------------------------------------------ councils

    def councils(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._councils is not None and time.time() - self._councils_at < COUNCIL_CACHE_TTL:
                return self._councils
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            data = self.get("/councils", page=page, per_page=100)
            items.extend(data["items"])
            if len(items) >= data["total"] or not data["items"]:
                break
            page += 1
        with self._lock:
            self._councils, self._councils_at = items, time.time()
        return items

    def council_by_id(self, council_id: int) -> dict[str, Any] | None:
        for c in self.councils():
            if int(c["id"]) == int(council_id):
                return c
        return None

    def council_name(self, council_id: Any) -> str | None:
        if council_id is None:
            return None
        c = self.council_by_id(int(council_id))
        return c["name"] if c else None

    @staticmethod
    def _norm(name: str) -> str:
        s = _STRIP_WORDS.sub(" ", name)
        s = re.sub(r"[^a-z0-9 ]+", " ", s.lower())
        return re.sub(r"\s+", " ", s).strip()

    def resolve_council(self, name_or_id: str | int, alternates: int = 4) -> dict[str, Any]:
        """Fuzzy-resolve a council name (or accept a numeric id). Returns {match, alternates}."""
        councils = self.councils()
        s = str(name_or_id).strip()
        if s.isdigit():
            c = self.council_by_id(int(s))
            if not c:
                raise UpstreamError(f"No council with id {s}")
            return {"match": self._compact_council(c, 100.0), "alternates": []}
        q = self._norm(s)
        if not q:
            raise UpstreamError("Empty council name")
        choices = {i: self._norm(c["name"]) for i, c in enumerate(councils)}
        exact = [i for i, n in choices.items() if n == q]
        if exact:
            best = [(choices[exact[0]], 100.0, exact[0])]
            rest = process.extract(q, choices, scorer=fuzz.WRatio, limit=alternates + 1)
            rest = [r for r in rest if r[2] != exact[0]][:alternates]
        else:
            ranked = process.extract(q, choices, scorer=fuzz.WRatio, limit=alternates + 1)
            if not ranked:
                raise UpstreamError(f"No council matches '{name_or_id}'")
            best, rest = ranked[:1], ranked[1:]
        match = self._compact_council(councils[best[0][2]], round(float(best[0][1]), 1))
        return {
            "match": match,
            "alternates": [self._compact_council(councils[i], round(float(sc), 1)) for _, sc, i in rest],
        }

    def resolve_council_id(self, council: str | int | None) -> int | None:
        if council is None or str(council).strip() == "":
            return None
        return int(self.resolve_council(council)["match"]["council_id"])

    @staticmethod
    def _compact_council(c: dict[str, Any], score: float) -> dict[str, Any]:
        return {
            "council_id": int(c["id"]),
            "name": c["name"],
            "type": c.get("council_type_label"),
            "majority_party": c.get("majority_party"),
            "score": score,
        }

    # ------------------------------------------------------------------ search

    def search(self, q: str, mode: str, council_id: int | None, size: int, offset: int) -> dict[str, Any]:
        if offset > SEARCH_MAX_OFFSET:
            raise UpstreamError("Result window exhausted (offset > 9,900). Narrow the query or filter by council.")
        return self.get("/search", q=q, council_id=council_id, mode=mode, size=min(size, 50), offset=offset)

    @staticmethod
    def strip_highlight(s: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"</?strong>", "", s or "")).strip()

    @staticmethod
    def title_from_url(url: str | None) -> str | None:
        if not url:
            return None
        tail = url.rstrip("/").rsplit("/", 1)[-1]
        tail = unquote(tail).replace("+", " ").strip()
        return tail or None

    # ------------------------------------------------------------------ documents

    def document(self, document_id: int, include_text: bool = False) -> dict[str, Any]:
        d = self.get(f"/documents/{int(document_id)}", include_text=True if include_text else None)
        if include_text:
            self._cache_text(int(document_id), d.get("text") or "")
        return d

    def document_classification(self, document_id: int) -> dict[str, Any] | None:
        data = self.get(f"/documents/{int(document_id)}/classifications", per_page=1)
        items = data.get("items") or []
        return items[0] if items else None

    def document_text(self, document_id: int) -> str:
        document_id = int(document_id)
        with self._lock:
            if document_id in self._text_cache:
                self._text_cache.move_to_end(document_id)
                return self._text_cache[document_id]
        d = self.get(f"/documents/{document_id}", include_text=True)
        text = d.get("text") or ""
        self._cache_text(document_id, text)
        return text

    def _cache_text(self, document_id: int, text: str) -> None:
        with self._lock:
            self._text_cache[document_id] = text
            self._text_cache.move_to_end(document_id)
            while len(self._text_cache) > TEXT_CACHE_SIZE:
                self._text_cache.popitem(last=False)

    def pdf_url(self, document_id: int) -> str:
        # Stable route; the API 302s to a 600-second signed URL, so never return the signed one.
        return f"{self._base}/documents/{int(document_id)}/file"

    # ------------------------------------------------------------------ meetings / decisions

    def meeting(self, meeting_id: int) -> dict[str, Any]:
        return self.get(f"/meetings/{int(meeting_id)}")

    def meetings(self, council_id: int, date_from: str | None, date_to: str | None, page: int, per_page: int) -> dict[str, Any]:
        return self.get("/meetings", council_id=council_id, date_from=date_from, date_to=date_to,
                        page=page, per_page=min(per_page, 100))

    def decisions(self, council_id: int | None, date_from: str | None, date_to: str | None,
                  is_key: bool | None, page: int, per_page: int) -> dict[str, Any]:
        return self.get("/decisions", council_id=council_id, date_from=date_from, date_to=date_to,
                        is_key=None if is_key is None else str(is_key).lower(),
                        page=page, per_page=min(per_page, 100))

    def decision(self, decision_id: int) -> dict[str, Any]:
        return self.get(f"/decisions/{int(decision_id)}")

    # ------------------------------------------------------------------ totals

    def total(self, entity: str, **filters: Any) -> int:
        data = self.get(f"/{entity}", per_page=1, **filters)
        return int(data.get("total") or 0)

    def dataset_totals(self) -> dict[str, Any]:
        """Unfiltered totals are fast upstream (<3s); filtered ones time out, so they are constants."""
        with self._lock:
            if self._totals and time.time() - self._totals_at < TOTALS_CACHE_TTL:
                return self._totals
        totals: dict[str, Any] = {"councils": len(self.councils())}
        for entity in ("meetings", "documents", "decisions"):
            try:
                totals[entity] = self.total(entity)
            except UpstreamError:
                totals[entity] = KNOWN_TOTALS[entity]
        totals["key_decisions"] = KNOWN_TOTALS["key_decisions"]
        totals["minutes_documents"] = KNOWN_TOTALS["minutes_documents"]
        totals["as_of"] = KNOWN_TOTALS_AS_OF
        with self._lock:
            self._totals, self._totals_at = totals, time.time()
        return totals

    def council_counts(self, council_id: int, budget_s: float = 8.0) -> dict[str, Any]:
        """Per-council counts. Upstream filtered counts can take 20s+, so each is attempted with a
        short timeout and reported as None (with a hint) rather than blocking the tool."""
        out: dict[str, Any] = {}
        for entity in ("meetings", "decisions", "documents"):
            try:
                r = self._http.get(f"/{entity}", params={"council_id": council_id, "per_page": 1}, timeout=budget_s)
                out[entity] = int(r.json().get("total") or 0) if r.status_code < 400 else None
            except httpx.HTTPError:
                out[entity] = None
        return out


_client: GatewayClient | None = None
_client_lock = threading.Lock()


def client() -> GatewayClient:
    """Process-wide client (lazy, so importing the server never hits the network)."""
    global _client
    with _client_lock:
        if _client is None:
            _client = GatewayClient()
        return _client


def set_client(c: GatewayClient | None) -> None:
    """Test hook."""
    global _client
    with _client_lock:
        _client = c
