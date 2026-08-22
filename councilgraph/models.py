"""Pydantic models = the typed contract returned by REST and MCP alike (no SQL from callers)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SNAPSHOT_CAVEAT = (
    "Latest observed membership snapshot from the councillors export, not a tenure history. "
    "Counts are source observations after dedupe on (council, source identifier); duplicates "
    "and unresolved party labels are counted, not dropped. Not a demographic representation metric."
)

SIGNAL_CAVEAT = (
    "Machine candidates from a deterministic keyword scan with negative-context exclusions. "
    "A candidate indicates a source-backed mention of a proposed reduction/closure/restructure, "
    "not a completed action. Read the excerpt and source before relying on it."
)


class CouncilList(BaseModel):
    count: int
    councils: list[str]


class CouncilNotFoundError(BaseModel):
    error: Literal["council_not_found"] = "council_not_found"
    query: str
    candidates: list[str] = Field(default_factory=list)
    hint: str = "Use list_councils to see covered councils."


class PartyComposition(BaseModel):
    council: str
    seats_by_party: dict[str, int] = Field(
        description="Observed, non-vacant, resolved memberships by normalised party label."
    )
    vacancies: int
    unresolved_count: int = Field(description="Memberships whose party label could not be normalised.")
    unresolved_labels: list[str] = Field(default_factory=list, description="The raw labels left unresolved.")
    total_observed: int = Field(description="All membership observations for the council, incl. vacancies/unresolved.")
    caveat: str = SNAPSHOT_CAVEAT


class ActivitySummary(BaseModel):
    council: str | None = Field(description="None = all councils in the DB.")
    meeting_count: int = Field(description="Distinct canonical meetings (not document rows).")
    decision_count: int = Field(description="Distinct canonical decisions (not document rows).")
    doc_count: int = Field(description="Document observations attached to those meetings and decisions.")
    docs_with_usable_text: int
    text_coverage_rate: float = Field(description="docs_with_usable_text / doc_count; 0.0 when doc_count is 0.")
    date_method: str | None = Field(default=None, description="How meeting dates were resolved (from core.meetings.date_method).")
    caveat: str = (
        "Counts are distinct canonical meetings/decisions; one meeting can carry dozens of document rows. "
        "Usable text = >=100 trimmed characters; this is extraction coverage, not publication coverage."
    )


class Signal(BaseModel):
    council: str
    date: str | None
    meeting: str | None
    signal_type: str = Field(description="proposed_reduction | proposed_closure | service_restructuring")
    matched_term: str
    excerpt: str = Field(description="Exact text window: 300 chars before / 500 after the match.")
    source_url: str | None
    doc_key: str
    char_start: int = Field(description="Offset of the matched term in the document text.")
    char_end: int
    status: Literal["machine_candidate"] = "machine_candidate"


class SignalResult(BaseModel):
    term_group: str
    council: str | None
    count: int
    docs_scanned: int
    excluded_negative_context: int = Field(description="Matches dropped because of phrases like 'avoid cuts', 'no reduction', 'risk of closure'.")
    signals: list[Signal]
    caveat: str = SIGNAL_CAVEAT


class DataStatus(BaseModel):
    db_path: str
    db_exists: bool
    contract_ok: bool
    tables: dict[str, dict]
    councils: int
    note: str
