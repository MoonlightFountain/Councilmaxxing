"""The service layer: the three contract functions (+ two helpers) that REST and MCP both call.

    party_composition(council)         -> PartyComposition
    activity_summary(council=None)     -> ActivitySummary
    find_signals(term_group, council)  -> SignalResult
    list_councils() / resolve_council()
    data_status()

All SQL is parameterised and table names come only from db.CONTRACT. Callers never pass SQL.
"""

from __future__ import annotations

from typing import Any

import duckdb

from . import db
from .models import (
    ActivitySummary,
    CouncilList,
    DataStatus,
    PartyComposition,
    Signal,
    SignalResult,
)
from .settings import USABLE_TEXT_MIN_CHARS, db_path
from .signals import prefilter_regex, scan_text, signal_types_for

UNRESOLVED_LABELS = {"", "unknown", "unknown or unresolved", "unresolved", "none", "null"}
TRUTHY = {"t", "true", "1", "yes", "y"}


class CouncilNotFound(LookupError):
    def __init__(self, query: str, candidates: list[str]):
        super().__init__(f"Council '{query}' not found")
        self.query = query
        self.candidates = candidates


def _truthy(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    return str(v).strip().lower() in TRUTHY


# --------------------------------------------------------------------------- councils


def _council_names(con: duckdb.DuckDBPyConnection) -> list[str]:
    parts = []
    if db.has_table(con, "core.memberships"):
        parts.append("SELECT council AS n FROM core.memberships")
    if db.has_table(con, "core.meetings"):
        parts.append("SELECT council_name AS n FROM core.meetings")
    if db.has_table(con, "core.decisions"):
        parts.append("SELECT council_name AS n FROM core.decisions")
    if not parts:
        return []
    sql = "SELECT DISTINCT n FROM (" + " UNION ALL ".join(parts) + ") WHERE n IS NOT NULL AND trim(n) <> '' ORDER BY n"
    return [r[0] for r in con.execute(sql).fetchall()]


def list_councils(q: str | None = None) -> CouncilList:
    with db.connect() as con:
        names = _council_names(con)
    if q:
        ql = q.strip().lower()
        names = [n for n in names if ql in n.lower()]
    return CouncilList(count=len(names), councils=names)


def _resolve(con: duckdb.DuckDBPyConnection, name: str) -> str:
    names = _council_names(con)
    s = (name or "").strip().lower()
    if not s:
        raise CouncilNotFound(name, names[:10])
    exact = [n for n in names if n.lower() == s]
    if exact:
        return exact[0]
    subs = [n for n in names if s in n.lower()]
    if len(subs) == 1:
        return subs[0]
    # tolerate "X council" / "X borough council" phrasing
    stripped = s.replace(" city council", "").replace(" borough council", "").replace(" council", "").strip()
    subs2 = [n for n in names if stripped and stripped in n.lower()]
    if len(subs2) == 1:
        return subs2[0]
    raise CouncilNotFound(name, subs or subs2)


def resolve_council(name: str) -> str:
    with db.connect() as con:
        return _resolve(con, name)


# --------------------------------------------------------------------------- contract fn 1


def party_composition(council: str) -> PartyComposition:
    with db.connect() as con:
        canonical = _resolve(con, council)
        rows = con.execute(
            "SELECT party_norm, party_raw, is_vacancy, count(*) AS n "
            "FROM core.memberships WHERE lower(council) = lower(?) "
            "GROUP BY 1, 2, 3 ORDER BY 1, 2",
            [canonical],
        ).fetchall()

    seats: dict[str, int] = {}
    vacancies = 0
    unresolved = 0
    unresolved_labels: list[str] = []
    total = 0
    for party_norm, party_raw, is_vacancy, n in rows:
        total += n
        if _truthy(is_vacancy):
            vacancies += n
            continue
        label = (party_norm or "").strip()
        if label.lower() in UNRESOLVED_LABELS:
            unresolved += n
            raw = (party_raw or "").strip() or "(blank)"
            if raw not in unresolved_labels:
                unresolved_labels.append(raw)
            continue
        seats[label] = seats.get(label, 0) + n
    seats = dict(sorted(seats.items(), key=lambda kv: (-kv[1], kv[0])))
    return PartyComposition(
        council=canonical,
        seats_by_party=seats,
        vacancies=vacancies,
        unresolved_count=unresolved,
        unresolved_labels=unresolved_labels,
        total_observed=total,
    )


# --------------------------------------------------------------------------- contract fn 2


def _count(con, sql: str, params: list) -> int:
    v = con.execute(sql, params).fetchone()[0]
    return int(v or 0)


def activity_summary(council: str | None = None) -> ActivitySummary:
    with db.connect() as con:
        canonical = _resolve(con, council) if council else None
        where = "WHERE lower(council_name) = lower(?)" if canonical else ""
        params = [canonical] if canonical else []

        meeting_count = _count(con, f"SELECT count(*) FROM core.meetings {where}", params)
        decision_count = _count(con, f"SELECT count(*) FROM core.decisions {where}", params)
        doc_count = _count(con, f"SELECT sum(doc_count) FROM core.meetings {where}", params) + _count(
            con, f"SELECT sum(doc_count) FROM core.decisions {where}", params
        )

        # Text coverage from the raw document rows (all VARCHAR): usable = >=100 trimmed chars.
        usable = 0
        raw_total = 0
        for t in ("raw.minutes_docs", "raw.decision_docs"):
            if db.has_table(con, t):
                raw_total += _count(con, f"SELECT count(*) FROM {t} {where}", params)
                usable += _count(
                    con,
                    f"SELECT count(*) FROM {t} {where} {'AND' if where else 'WHERE'} "
                    f"length(trim(coalesce(file_text, ''))) >= {USABLE_TEXT_MIN_CHARS}",
                    params,
                )
        if raw_total == 0 and db.has_table(con, "core.doc_texts"):
            # raw layer absent: fall back to the curated text table
            usable = _count(con, f"SELECT count(*) FROM core.doc_texts {where}", params)
            raw_total = doc_count
        denominator = raw_total or doc_count
        rate = round(usable / denominator, 4) if denominator else 0.0

        date_method = None
        if db.has_column(con, "core.meetings", "date_method"):
            vals = con.execute(
                f"SELECT DISTINCT date_method FROM core.meetings {where}", params
            ).fetchall()
            date_method = ", ".join(sorted(str(v[0]) for v in vals if v[0])) or None

    return ActivitySummary(
        council=canonical,
        meeting_count=meeting_count,
        decision_count=decision_count,
        doc_count=doc_count,
        docs_with_usable_text=usable,
        text_coverage_rate=rate,
        date_method=date_method,
    )


# --------------------------------------------------------------------------- contract fn 3


def find_signals(
    term_group: str = "all",
    council: str | None = None,
    limit: int = 20,
    max_per_doc: int = 3,
) -> SignalResult:
    signal_types_for(term_group)  # validates early -> ValueError with the allowed list
    limit = max(1, min(int(limit), 200))
    with db.connect() as con:
        canonical = _resolve(con, council) if council else None
        # Optional columns: use them when Track A provides them, degrade gracefully otherwise.
        url_parts = []
        if db.has_column(con, "core.doc_texts", "source_url"):
            url_parts.append("d.source_url")
        if db.has_column(con, "core.meetings", "source_url"):
            url_parts.append("m.source_url")
        join_decisions = db.has_column(con, "core.doc_texts", "decision_key") and db.has_table(con, "core.decisions")
        if join_decisions and db.has_column(con, "core.decisions", "source_url"):
            url_parts.append("dd.source_url")
        url_expr = f"coalesce({', '.join(url_parts)})" if url_parts else "NULL"
        if join_decisions:
            decision_join = "LEFT JOIN core.decisions dd ON dd.decision_key = d.decision_key"
            meeting_expr = "coalesce(m.meeting_name, 'Decision ' || dd.decision_key)"
            date_expr = "coalesce(m.date, dd.date)"
        else:
            decision_join = ""
            meeting_expr = "m.meeting_name"
            date_expr = "m.date"

        conds = ["d.file_text IS NOT NULL", "regexp_matches(d.file_text, ?, 'i')"]
        params: list[Any] = [prefilter_regex(term_group)]
        if canonical:
            conds.append("lower(d.council_name) = lower(?)")
            params.append(canonical)
        sql = f"""
            SELECT d.doc_key, d.council_name, d.file_text,
                   {meeting_expr} AS meeting, CAST({date_expr} AS VARCHAR) AS date,
                   {url_expr} AS source_url
            FROM core.doc_texts d
            LEFT JOIN core.meetings m ON m.meeting_key = d.meeting_key
            {decision_join}
            WHERE {' AND '.join(conds)}
            ORDER BY {date_expr} DESC NULLS LAST, (d.meeting_key IS NULL), d.doc_key
        """
        rows = con.execute(sql, params).fetchall()

    signals: list[Signal] = []
    excluded_total = 0
    docs_scanned = 0
    seen_excerpts: set[str] = set()  # same report attached to a meeting AND a decision -> one signal
    for doc_key, council_name, text, meeting_name, date, source_url in rows:
        docs_scanned += 1
        hits, excluded = scan_text(text, term_group, max_per_doc=max_per_doc)
        excluded_total += excluded
        for h in hits:
            if h.excerpt in seen_excerpts:
                continue
            seen_excerpts.add(h.excerpt)
            signals.append(
                Signal(
                    council=council_name,
                    date=date,
                    meeting=meeting_name,
                    signal_type=h.signal_type,
                    matched_term=h.matched_term,
                    excerpt=h.excerpt,
                    source_url=source_url,
                    doc_key=str(doc_key),
                    char_start=h.char_start,
                    char_end=h.char_end,
                )
            )
        if len(signals) >= limit:
            signals = signals[:limit]
            break
    return SignalResult(
        term_group=term_group,
        council=canonical,
        count=len(signals),
        docs_scanned=docs_scanned,
        excluded_negative_context=excluded_total,
        signals=signals,
    )


# --------------------------------------------------------------------------- status


def data_status() -> DataStatus:
    path = db_path()
    if not path.exists():
        return DataStatus(
            db_path=str(path), db_exists=False, contract_ok=False, tables={}, councils=0,
            note="DB file missing. Run `make stub` or set COUNCILGRAPH_DUCKDB_PATH.",
        )
    with db.connect() as con:
        rep = db.contract_report(con)
        n = len(_council_names(con))
    note = "Contract satisfied." if rep["contract_ok"] else "Contract NOT satisfied - see missing_required per table."
    return DataStatus(
        db_path=str(path), db_exists=True, contract_ok=rep["contract_ok"],
        tables=rep["tables"], councils=n, note=note,
    )
