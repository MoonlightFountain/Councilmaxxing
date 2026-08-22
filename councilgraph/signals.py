"""Deterministic policy-signal scanner (HACK_DAY_SPLIT_PLAN B2).

Pure functions over text so they are unit-testable without a database:
  * positive terms per signal type come from config/topics.yaml (signal_taxonomy) plus the
    extra P0 terms listed in the hack plan (withdraw, decommission, cease...);
  * a match is dropped when a negative-context phrase ("avoid cuts", "no reduction",
    "risk of closure") or a known false-friend ("cut-off date") sits right around it;
  * the evidence window is the exact text 300 chars before / 500 after the match.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import yaml

from .settings import CONFIG_DIR, EVIDENCE_CHARS_AFTER, EVIDENCE_CHARS_BEFORE

# Extra positive terms from the hack plan, on top of config/topics.yaml.
EXTRA_POSITIVE: dict[str, list[str]] = {
    "proposed_reduction": [
        "withdraw funding",
        "withdrawal of funding",
        "withdraw the funding",
        "reduction in funding",
        "reduce the service",
        "savings target",
        "budget cut",
        # lower-precision forms of the hack plan's bare "reduction" term; kept transparent via matched_term
        "reduction in",
        "reduction of",
        "reduction to",
        "reductions to",
    ],
    "proposed_closure": [
        "cease the service",
        "cease operation",
        "closure of",
        "close the",
        "mothball",
    ],
    "service_restructuring": [
        "restructure",
        "restructuring of",
    ],
}

# Phrases that mean the matched word is NOT a cut/closure signal (applies to every group).
GLOBAL_NEGATIVE: list[str] = [
    "cut-off",
    "cut off",
    "cutoff",
    "short cut",
    "shortcut",
    "clear cut",
    "clear-cut",
    "haircut",
    "cut and paste",
    "cut across",
    "cut through",
    "cut the ribbon",
    "grass cut",
    "cutting",  # grass cutting, cutting-edge
]

# How far around a match we look for negative context.
NEG_LOOKBEHIND = 80
NEG_LOOKAHEAD = 40

TERM_GROUP_ALIASES: dict[str, list[str]] = {
    "all": ["proposed_reduction", "proposed_closure", "service_restructuring"],
    "cuts": ["proposed_reduction", "proposed_closure"],
    "reduction": ["proposed_reduction"],
    "reductions": ["proposed_reduction"],
    "closure": ["proposed_closure"],
    "closures": ["proposed_closure"],
    "restructuring": ["service_restructuring"],
    "restructure": ["service_restructuring"],
}


@dataclass(frozen=True)
class Term:
    signal_type: str
    term: str
    pattern: re.Pattern


@dataclass(frozen=True)
class Hit:
    signal_type: str
    matched_term: str
    char_start: int
    char_end: int
    excerpt: str


def _term_regex(term: str) -> re.Pattern:
    # words separated by any whitespace/hyphen, optional plural, whole-word boundaries
    words = [re.escape(w) for w in term.split()]
    body = r"[\s\-]+".join(words)
    return re.compile(rf"\b{body}(?:s|es)?\b", re.IGNORECASE)


@lru_cache(maxsize=1)
def taxonomy() -> dict[str, dict[str, list[str]]]:
    """signal_type -> {'positive': [...], 'negative': [...]} merged from YAML + extras."""
    with open(CONFIG_DIR / "topics.yaml", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    out: dict[str, dict[str, list[str]]] = {}
    for signal_type, spec in cfg["signal_taxonomy"].items():
        positive = list(spec.get("positive_terms", [])) + EXTRA_POSITIVE.get(signal_type, [])
        negative = list(spec.get("negative_context", []))
        # de-dupe while preserving order
        out[signal_type] = {
            "positive": list(dict.fromkeys(t.lower() for t in positive)),
            "negative": list(dict.fromkeys(t.lower() for t in negative)),
        }
    return out


def signal_types_for(term_group: str) -> list[str]:
    key = (term_group or "all").strip().lower()
    tax = taxonomy()
    if key in tax:
        return [key]
    if key in TERM_GROUP_ALIASES:
        return TERM_GROUP_ALIASES[key]
    raise ValueError(
        f"Unknown term_group '{term_group}'. Use one of: all, "
        + ", ".join(sorted(tax))
        + " (aliases: cuts, closure, reduction, restructuring)."
    )


@lru_cache(maxsize=16)
def compile_terms(term_group: str) -> tuple[Term, ...]:
    tax = taxonomy()
    terms: list[Term] = []
    for st in signal_types_for(term_group):
        for t in tax[st]["positive"]:
            terms.append(Term(st, t, _term_regex(t)))
    # longest terms first so "proposed closure" wins over "closure of" at the same spot
    terms.sort(key=lambda x: -len(x.term))
    return tuple(terms)


def negative_phrases(term_group: str) -> list[str]:
    tax = taxonomy()
    neg: list[str] = []
    for st in signal_types_for(term_group):
        neg.extend(tax[st]["negative"])
    neg.extend(GLOBAL_NEGATIVE)
    return list(dict.fromkeys(neg))


def prefilter_regex(term_group: str) -> str:
    """Cheap OR-pattern (case-insensitive, RE2-safe) used to let DuckDB skip documents early."""
    stems = sorted({t.term.split()[0] for t in compile_terms(term_group)} | {"closure", "cut"})
    return "(" + "|".join(re.escape(s) for s in stems) + ")"


def _is_negative(text_lower: str, start: int, end: int, negatives: list[str]) -> bool:
    window = text_lower[max(0, start - NEG_LOOKBEHIND) : end + NEG_LOOKAHEAD]
    return any(p in window for p in negatives)


def scan_text(
    text: str,
    term_group: str = "all",
    max_per_doc: int = 3,
    min_gap: int = 200,
) -> tuple[list[Hit], int]:
    """Return (hits, excluded_count) for one document's text.

    Hits are ordered by position, overlapping/near-duplicate matches (<min_gap chars apart)
    are collapsed, and at most max_per_doc are returned so one agenda pack can't flood results.
    """
    if not text:
        return [], 0
    terms = compile_terms(term_group)
    negatives = negative_phrases(term_group)
    text_lower = text.lower()
    raw: list[tuple[int, int, Term]] = []
    for term in terms:
        for m in term.pattern.finditer(text):
            raw.append((m.start(), m.end(), term))
    raw.sort(key=lambda r: (r[0], -(r[1] - r[0])))

    hits: list[Hit] = []
    excluded = 0
    last_pos = -10**9
    for start, end, term in raw:
        if start - last_pos < min_gap:
            continue  # same passage already reported
        if _is_negative(text_lower, start, end, negatives):
            excluded += 1
            last_pos = start
            continue
        ws = max(0, start - EVIDENCE_CHARS_BEFORE)
        we = min(len(text), end + EVIDENCE_CHARS_AFTER)
        hits.append(Hit(term.signal_type, term.term, start, end, text[ws:we]))
        last_pos = start
        if len(hits) >= max_per_doc:
            break
    return hits, excluded
