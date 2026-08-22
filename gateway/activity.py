"""Pure helpers for the activity / cadence tools - no network, fully unit-tested.

Why this exists: the dataset is backward-looking (no future meetings) and meeting metadata is
thin (topline/attendees mostly empty), so the only cheap, reliable signals are the meeting NAME
("Cabinet - Monday 20 July 2026 6.00 pm, MOVED") and decision toplines. This module turns those
into committee, date, time, schedule flags, money amounts, topic buckets and a cadence estimate.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

MONTHS = {
    m: i
    for i, names in enumerate(
        (("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",),
         ("june", "jun"), ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"),
         ("october", "oct"), ("november", "nov"), ("december", "dec")),
        start=1,
    )
    for m in names
}
_DATE_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?\s+(\d{4})\b")
_TIME_RE = re.compile(r"\b(\d{1,2})[.:](\d{2})\s*([ap])\.?m\.?\b", re.IGNORECASE)
_WEEKDAY_RE = re.compile(r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b")
# Upper-case only on purpose: ModernGov appends ", MOVED" / ", NEW" / ", CANCELLED" to names.
_FLAG_RE = re.compile(r"\b(MOVED|NEW|CANCELLED|POSTPONED|WITHDRAWN|RESCHEDULED)\b")
_MONEY_RE = re.compile(r"£\s?(\d[\d,]*(?:\.\d+)?)\s*(billion|bn|million|mn|m|thousand|k)?\b", re.IGNORECASE)
_MULT = {"billion": 1e9, "bn": 1e9, "million": 1e6, "mn": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}

# Compact copy of config/topics.yaml (the gateway deploys from gateway/ alone). Order matters:
# first match wins ties; keep specific phrases before generic words.
TOPICS: dict[str, tuple[str, ...]] = {
    "housing_homelessness": ("housing", "homeless", "temporary accommodation", "tenanc", "rough sleep", "landlord"),
    "planning_development": ("planning", "local plan", "section 106", "hmo", "masterplan", "development"),
    "transport_highways": ("transport", "highway", "traffic", "parking", "cycling", "pedestrian", "20 mph", "20mph", "ltn", "roads", "bus"),
    "adult_social_care": ("adult social care", "social care", "care home", "domiciliary", "safeguarding adults"),
    "children_send_education": ("children", "send", "special educational", "school", "education", "childcare", "early years"),
    "climate_environment": ("climate", "carbon", "net zero", "biodiversity", "air quality", "flood", "environment"),
    "finance_budget": ("budget", "financial", "finance", "funding", "savings", "expenditure", "revenue", "council tax", "capital programme", "procurement", "contract"),
    "waste": ("waste", "recycling", "refuse", "bins"),
    "licensing_public_safety": ("licensing", "licence", "public safety", "police", "anti-social", "community safety"),
    "communities_equalities": ("equalit", "community", "refugee", "asylum", "inclusion", "diversity", "voluntary"),
    "governance_constitution": ("governance", "constitution", "standards", "code of conduct", "scrutiny", "terms of reference", "appoint"),
    "economy_high_streets": ("economy", "economic", "high street", "business", "regeneration", "employment", "skills"),
    "leisure_culture": ("leisure", "librar", "parks", "swimming", "paddling", "culture", "sport"),
}


@dataclass
class ParsedMeeting:
    name: str
    committee: str
    date: date | None
    date_source: str  # "name" | "api" | "none"
    time: str | None  # "19:00"
    flags: list[str] = field(default_factory=list)
    meeting_id: int | None = None
    url: str | None = None

    @property
    def weekday(self) -> str | None:
        return self.date.strftime("%A") if self.date else None


def _committee_of(name: str) -> str:
    parts = name.split(" - ")
    if len(parts) > 1:
        for i in range(1, len(parts)):
            rest = " - ".join(parts[i:])
            if _DATE_RE.search(rest) or _WEEKDAY_RE.search(rest):
                return " - ".join(parts[:i]).strip()
    s = _DATE_RE.sub("", name)
    s = _TIME_RE.sub("", s)
    s = _WEEKDAY_RE.sub("", s)
    s = _FLAG_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip(" ,-–")
    return s or name


def parse_meeting_name(name: str, api_date: str | None = None, meeting_id: int | None = None, url: str | None = None) -> ParsedMeeting:
    """Committee, date, time and flags from a meeting name; the API date is only a fallback.

    Upstream `date` can sit a day before the date in the name ("Council - Tuesday 28 July 2026"
    -> 2026-07-27), so the name wins whenever it parses.
    """
    name = (name or "").strip()
    flags = sorted(set(_FLAG_RE.findall(name)))
    d: date | None = None
    source = "none"
    m = _DATE_RE.search(name)
    if m:
        day, mon, yr = m.groups()
        mi = MONTHS.get(mon.lower())
        if mi:
            try:
                d, source = date(int(yr), mi, int(day)), "name"
            except ValueError:
                d = None
    if d is None and api_date:
        try:
            d, source = date.fromisoformat(api_date[:10]), "api"
        except ValueError:
            d = None
    t: str | None = None
    tm = _TIME_RE.search(name)
    if tm:
        h, mnt, ap = int(tm.group(1)), tm.group(2), tm.group(3).lower()
        h = h % 12 + (12 if ap == "p" else 0)
        t = f"{h:02d}:{mnt}"
    return ParsedMeeting(name=name, committee=_committee_of(name), date=d, date_source=source, time=t,
                         flags=flags, meeting_id=meeting_id, url=url)


def money_in(text: str | None) -> list[int]:
    """All £ amounts in a text as integers: "up to £1,932,000", "£1.9m", "£150k", "£2.5 million"."""
    out: list[int] = []
    for num, unit in _MONEY_RE.findall(text or ""):
        try:
            val = float(num.replace(",", ""))
        except ValueError:
            continue
        val *= _MULT.get((unit or "").lower(), 1)
        if val >= 1:
            out.append(int(round(val)))
    return out


def _hits(low: str, word: str) -> int:
    # Every token must start a word ("transport" is not "sport"); stems still extend ("librar" ->
    # libraries). Short tokens (send, ltn, hmo, bus, bins) must be whole words: "spending" != "send".
    tail = r"\b" if len(word) <= 4 else ""
    return len(re.findall(rf"\b{re.escape(word)}{tail}", low))


def topics_for(text: str | None, limit: int = 3) -> list[str]:
    """Deterministic topic buckets for a title/topline (word-boundary match for short tokens, ranked by hits)."""
    low = (text or "").lower()
    if not low:
        return []
    scores = {k: sum(_hits(low, w) for w in words) for k, words in TOPICS.items()}
    ranked = [k for k, s in sorted(scores.items(), key=lambda kv: (-kv[1], list(TOPICS).index(kv[0]))) if s > 0]
    return ranked[:limit]


def estimate_cadence(dates: list[date], today: date) -> dict | None:
    """Project the next meeting date from past dates. None when there are too few to say.

    Honest by construction: returns median gap, spread, a +/- window and a confidence label;
    callers must label the result as an estimate.
    """
    ds = sorted({d for d in dates if d})
    if len(ds) < 3:
        return None
    gaps = [(b - a).days for a, b in zip(ds, ds[1:], strict=False) if (b - a).days > 0]
    if len(gaps) < 2:
        return None
    med = statistics.median(gaps)
    sd = statistics.pstdev(gaps)
    step = max(1, round(med))
    nxt = ds[-1] + timedelta(days=step)
    steps = 1
    while nxt < today and steps < 12:
        nxt += timedelta(days=step)
        steps += 1
    cv = sd / med if med else 1.0
    if med >= 120 or steps >= 12:
        conf = "low"
    elif len(ds) >= 6 and cv < 0.35 and steps <= 1:
        conf = "high"
    elif len(ds) >= 3 and steps <= 2 and cv < 0.8:
        conf = "medium"
    else:
        conf = "low"
    return {
        "median_gap_days": int(round(med)),
        "gap_stdev_days": round(sd, 1),
        "estimated_next_date": nxt.isoformat(),
        "window_days": int(min(21, max(3, round(sd)))),
        "confidence": conf,
        "steps_projected": steps,
    }


def summarise_committees(meetings: list[ParsedMeeting], today: date) -> list[dict]:
    """Group parsed meetings by committee -> one summary row each (sorted by next estimate)."""
    groups: dict[str, list[ParsedMeeting]] = {}
    for p in meetings:
        groups.setdefault(p.committee, []).append(p)
    rows: list[dict] = []
    for committee, ms in groups.items():
        dated = sorted((m for m in ms if m.date), key=lambda m: m.date)  # type: ignore[arg-type]
        last = dated[-1] if dated else None
        first = dated[0] if dated else None
        weekdays = Counter(m.weekday for m in dated if m.weekday)
        times = Counter(m.time for m in dated if m.time)
        est = estimate_cadence([m.date for m in dated], today)  # type: ignore[misc]
        rows.append({
            "committee": committee,
            "meetings_seen": len(ms),
            "first_meeting_date": first.date.isoformat() if first else None,
            "last_meeting": {"date": last.date.isoformat(), "name": last.name, "meeting_id": last.meeting_id, "url": last.url} if last else None,
            "usual_weekday": weekdays.most_common(1)[0][0] if weekdays else None,
            "usual_time": times.most_common(1)[0][0] if times else None,
            **(est or {"median_gap_days": None, "gap_stdev_days": None, "estimated_next_date": None, "window_days": None, "confidence": "insufficient_data", "steps_projected": None}),
        })
    rows.sort(key=lambda r: (r["estimated_next_date"] is None, r["estimated_next_date"] or "", -r["meetings_seen"]))
    return rows
