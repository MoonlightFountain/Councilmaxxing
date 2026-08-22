"""Build a hand-made stub DuckDB that satisfies the agreed contract (HACK_DAY_SPLIT_PLAN).

Synthetic data only - no real councillor rows, no real document text. It deliberately
reproduces the defects seen in the real daily files so Track B code is exercised properly:
  * one meeting with 61 document rows (must count as ONE meeting);
  * one decision with 24 document rows (must count as ONE decision);
  * raw party labels in many variants + a vacancy + a "Telephone:" garbage label;
  * duplicate councillor identifiers in raw (deduped in core);
  * blank / short / duplicate document text (~70% usable coverage);
  * meeting dates shifted +1 day from raw, with date_method recorded;
  * sentences with negative context ("avoid cuts", "no reduction", "risk of cuts", "cut-off").

Usage:  uv run python -m scripts.make_stub_db [--out artifacts/councilgraph.duckdb]
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import re
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "artifacts" / "councilgraph.duckdb"


# ----------------------------------------------------------------------------- party normaliser
# Same logic Track A is expected to implement from config/party_aliases.yaml; included here so
# the stub's party_norm column is consistent with what the real DB will carry.


def load_party_registry() -> tuple[dict[str, str], list[str]]:
    with open(ROOT / "config" / "party_aliases.yaml", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    alias_to_label: dict[str, str] = {}
    for spec in cfg["parties"].values():
        for alias in spec.get("aliases", []):
            alias_to_label[alias.strip().lower()] = spec["label"]
    reject: list[str] = []
    for item in cfg.get("reject_as_party", []):
        # NOTE: `- telephone:` in the YAML parses as {"telephone": None}, not a string.
        if isinstance(item, dict):
            reject.extend(str(k).lower() for k in item)
        else:
            reject.append(str(item).lower())
    return alias_to_label, reject


def normalize_party(raw: str | None, registry=None) -> str:
    alias_to_label, reject = registry or load_party_registry()
    s = re.sub(r"\s+", " ", (raw or "").strip().lower())
    s = s.removeprefix("the ")
    if any(r in s for r in reject):
        return "unknown"
    if s in alias_to_label:
        label = alias_to_label[s]
        return "unknown" if label == "Unknown or unresolved" else label
    return "unknown"


# ----------------------------------------------------------------------------- synthetic data

COUNCILS = {
    "Southend-on-Sea": {"id": "SOS", "host": "democracy.southend.gov.uk"},
    "Cheshire East": {"id": "CHE", "host": "moderngov.cheshireeast.gov.uk"},
    "Adur": {"id": "ADU", "host": "democracy.adur-worthing.gov.uk"},
}

# (council, division, identifier, name, raw_party) - identifiers repeat on purpose (duplicates)
COUNCILLORS = [
    ("Southend-on-Sea", "Milton", "50123", "Councillor Jane Example", "Labour"),
    ("Southend-on-Sea", "Milton", "50123", "Cllr Jane Example", "Labour Party"),  # duplicate id
    ("Southend-on-Sea", "Kursaal", "50124", "Councillor Amir Stub", "Labour Party"),
    ("Southend-on-Sea", "Victoria", "50125", "Councillor Priya Sample", "Labour Group"),
    ("Southend-on-Sea", "Westborough", "50126", "Councillor Tom Placeholder", "labour"),
    ("Southend-on-Sea", "St Luke's", "50127", "Councillor Dee Mockley", "Labour"),
    ("Southend-on-Sea", "Chalkwell", "50128", "Councillor Sam Fixture", "Labour"),
    ("Southend-on-Sea", "Shoeburyness", "50129", "Councillor Ola Dummy", "Labour and Co-operative"),
    ("Southend-on-Sea", "Leigh", "50130", "Councillor Max Stubbs", "Conservative"),
    ("Southend-on-Sea", "Belfairs", "50131", "Councillor Ros Testcase", "Conservatives"),
    ("Southend-on-Sea", "Blenheim Park", "50132", "Councillor Ian Exemplar", "Conservative Party"),
    ("Southend-on-Sea", "Eastwood Park", "50133", "Councillor Una Mocker", "Local Conservatives"),
    ("Southend-on-Sea", "Prittlewell", "50134", "Councillor Ken Specimen", "The Conservative Party"),
    ("Southend-on-Sea", "St Laurence", "50135", "Councillor Viv Sampler", "Conservative"),
    ("Southend-on-Sea", "West Leigh", "50136", "Councillor Leo Demo", "Liberal Democrats"),
    ("Southend-on-Sea", "Southchurch", "50137", "Councillor Ana Placeholder", "Lib Dem"),
    ("Southend-on-Sea", "Thorpe", "50138", "Councillor Bea Example", "Liberal Democrat"),
    ("Southend-on-Sea", "West Shoebury", "50139", "Councillor Gus Independent", "Independent"),
    ("Southend-on-Sea", "Kursaal", "50140", "Councillor Mia Nonparty", "Independent"),
    ("Southend-on-Sea", "Milton", "50141", "Councillor Eve Greenish", "Green Party"),
    ("Southend-on-Sea", "Southchurch", "50142", "Councillor Rob Reformer", "Reform UK"),
    ("Southend-on-Sea", "Chalkwell", "50143", "Vacancy", ""),
    ("Southend-on-Sea", "Victoria", "50144", "Councillor Pat Garbled", "Telephone: 01702 215000"),
    ("Cheshire East", "Crewe Central", "60201", "Councillor Ash Sample", "Labour"),
    ("Cheshire East", "Crewe North", "60202", "Councillor Bel Stub", "Labour Party"),
    ("Cheshire East", "Macclesfield South", "60203", "Councillor Cal Example", "Labour"),
    ("Cheshire East", "Nantwich North", "60204", "Councillor Dot Fixture", "Labour"),
    ("Cheshire East", "Wilmslow East", "60205", "Councillor Eli Placeholder", "Conservative"),
    ("Cheshire East", "Knutsford", "60206", "Councillor Fay Mock", "Conservatives"),
    ("Cheshire East", "Poynton West", "60207", "Councillor Gil Demo", "Conservative Party"),
    ("Cheshire East", "Alderley Edge", "60208", "Councillor Hal Specimen", "Conservative"),
    ("Cheshire East", "Sandbach Elworth", "60209", "Councillor Ivy Indie", "Independent"),
    ("Cheshire East", "Congleton East", "60210", "Councillor Jay Indie", "Independent"),
    ("Cheshire East", "Wilmslow West", "60211", "Councillor Kay Liberal", "Liberal Democrats"),
    ("Cheshire East", "Shavington", "60212", "Councillor Lou Rolename", "Chairman"),
    ("Adur", "Southlands", "70301", "Councillor Mo Sample", "Labour"),
    ("Adur", "Marine", "70302", "Councillor Nat Stub", "Labour Party"),
    ("Adur", "Peverel", "70303", "Councillor Oli Example", "Labour"),
    ("Adur", "Widewater", "70304", "Councillor Pip Fixture", "Labour"),
    ("Adur", "St Mary's", "70305", "Councillor Quin Green", "Green Party"),
    ("Adur", "Buckingham", "70306", "Councillor Rae Green", "Green"),
    ("Adur", "Hillside", "70307", "Councillor Sid Tory", "Conservative"),
    ("Adur", "Eastbrook", "70308", "Councillor Tam Indie", "Independent"),
]

# meeting_key suffix, council, committee, meeting_name (title date = raw date + 1), canonical date, MId, doc_count
MEETINGS = [
    ("M1", "Southend-on-Sea", "Cabinet", "Cabinet - Tuesday, 18th August, 2026 6.30 pm", dt.date(2026, 8, 18), 5149, 61),
    ("M2", "Southend-on-Sea", "Policy and Resources Scrutiny Committee", "Policy and Resources Scrutiny Committee - Thursday, 20th August, 2026 6.30 pm", dt.date(2026, 8, 20), 5163, 9),
    ("M3", "Cheshire East", "Adults and Health Committee", "Adults and Health Committee - Monday, 17th August, 2026 10.00 am", dt.date(2026, 8, 17), 11565, 14),
    ("M4", "Cheshire East", "Council", "Council - Wednesday, 19th August, 2026 11.00 am", dt.date(2026, 8, 19), 11567, 6),
    ("M5", "Adur", "Joint Strategic Sub-Committee", "Joint Strategic Sub-Committee - Tuesday, 18th August, 2026 6.30 pm", dt.date(2026, 8, 18), 2210, 4),
]

DECISIONS = [
    ("D1", "Southend-on-Sea", dt.date(2026, 8, 18), 2231, 24, "Library Service Review - Outcome of Consultation"),
    ("D2", "Cheshire East", dt.date(2026, 8, 17), 1877, 3, None),
    ("D3", "Adur", dt.date(2026, 8, 18), 1428, 2, None),
]

FILLER = (
    "This report provides an update on the delivery of the programme agreed by the Committee at "
    "its meeting in March 2026. Members are asked to note the progress made against each "
    "workstream, the revised milestones set out in the table below and the risks recorded in the "
    "corporate risk register. The Director confirmed that the programme remains within the "
    "approved envelope and that a further update will be brought to the Committee in the autumn. "
)

LIBRARY_REPORT = """SOUTHEND-ON-SEA CITY COUNCIL

Cabinet - 18 August 2026

Report of the Executive Director (Neighbourhoods and Environment) to Cabinet

Library Service Review - Outcome of Consultation

1. Purpose of Report
1.1 To report the outcome of the public consultation on the future of the library service and to seek approval for the revised delivery model set out in Appendix 1.

2. Recommendations
2.1 That Cabinet notes the consultation responses summarised in Appendix 2 and the equality impact assessment at Appendix 3.
2.2 That Cabinet approves the proposed closure of Westcliff Library with effect from 1 April 2027, with the building declared surplus to requirements and the book stock redistributed to the remaining branches.
2.3 That Cabinet notes that the mobile library route serving Shoeburyness is unaffected by the proposals, the Scrutiny Committee having stressed that the Council should avoid cuts to that route.
2.4 That Cabinet approves a service reduction in opening hours at Leigh Library from 50 to 35 hours per week from October 2026, delivering a full-year saving of £180,000 against the 2027/28 budget gap.
2.5 That the Executive Director be authorised to finalise the implementation plan in consultation with the Cabinet Member for Communities.

3. Background
3.1 The consultation ran for twelve weeks. The cut-off date for consultation responses was 30 June 2026 and 1,284 responses were received, of which 62% opposed any change to the Westcliff branch.
3.2 The Council's Medium Term Financial Strategy identifies a savings target of £12.4m over three years, of which the library service is expected to contribute £0.4m.
3.3 Usage data for the last three years is set out in Appendix 4. Visits to Westcliff Library have fallen by 38% since 2019 while digital lending has grown by 71%.

4. Other Options
4.1 Retaining all branches at current hours would require the saving to be found elsewhere within the Neighbourhoods directorate.
4.2 Transfer of Westcliff Library to a community group was explored; no viable expression of interest was received by the deadline.
"""

SCRUTINY_MINUTES = """Policy and Resources Scrutiny Committee - 20 August 2026

Minutes

Present: Councillors Stubbs (Chair), Example, Sample, Placeholder, Fixture, Demo, Testcase.

412. Quarter One Financial Monitoring
The Committee received the quarter one monitoring report. The Section 151 Officer highlighted the risk of cuts to discretionary services should the overspend in adult social care continue into quarter three, and undertook to bring options to the next meeting.

Resolved: that the report be noted.

413. Youth Service Budget Consultation
The Committee recorded its view that the Council should avoid cuts to the youth service in 2026/27 and asked for this to be reflected in the budget consultation document before publication in September.

414. Waste Fleet Review
Officers confirmed that there will be no reduction in the frequency of refuse collection following the fleet review, and that the change relates only to the depot from which rounds are dispatched. A member asked whether grass cutting schedules would also change and was told they would not.

415. Customer Access Strategy
The Committee noted the proposed closure of the Civic Centre cash office from January 2027, with face-to-face payments moving to PayPoint outlets and the remaining counter staff redeployed within the Customer Contact Centre. Members asked that the equality impact assessment be circulated before the Cabinet decision.

Resolved: that Cabinet be advised of the Committee's comments.
"""

ADULTS_REPORT = """CHESHIRE EAST COUNCIL

Adults and Health Committee - 17 August 2026

Report of the Executive Director of Adults, Health and Integration

Day Opportunities and Hydrotherapy Provision - Outcome of Review

1. Report Summary
1.1 This report sets out the outcome of the review of in-house day opportunities and hydrotherapy provision commissioned by the Committee in November 2025, together with the findings of the twelve-week public engagement exercise which closed on 3 July 2026. A total of 412 responses were received and are summarised in Appendix A. The review considered demand, occupancy, building condition and the availability of alternative provision in the independent sector.

2. Recommendations
2.1 That the Committee approves the decision to decommission the hydrotherapy pool at Crewe Lifestyle Centre from 31 March 2027, noting that the plant has reached the end of its serviceable life and that replacement would cost an estimated £1.1m.
2.2 That the Committee notes the engagement responses at Appendix A and the equality impact assessment at Appendix B, and the mitigation measures proposed for existing users, including transport to alternative provision at Macclesfield and Leighton Hospital.

3. Day Opportunities
3.1 That the Committee approves the service redesign of adult day opportunities described in section 6, which will consolidate services currently delivered across four sites into two community hubs, with personalised outreach for people who cannot travel.
"""

ADUR_MINUTES = """Joint Strategic Sub-Committee - 18 August 2026

Minutes

Present: Councillors Sample (Chair), Stub, Example, Fixture, Green, Tory, Indie.

JSSC/21/26 Community Transport Funding
The Sub-Committee considered a report on the Shoreham Community Transport scheme following the end of the Section 106 contribution that had supported it since 2021. The operator had been consulted and had indicated that the service could continue on a reduced basis with fare income alone.

Resolved: that the Sub-Committee agrees to withdraw funding from the Shoreham Community Transport scheme with effect from 1 October 2026, and that officers write to the operator to confirm the position and to offer assistance in identifying alternative grant sources.

JSSC/22/26 Shoreham Harbour Regeneration Update
The Sub-Committee noted the update on the Western Harbour Arm and the progress of the flood defence works.
"""

SHORT_TEXTS = ["Appendix C - Location plan", "Appendix D - Photographs", "Item 7 - Presentation slides", "", None]


def _blob(council: str, idx: int) -> str:
    return f"{COUNCILS[council]['id'].lower()}/2026-08/{hashlib.sha1(f'{council}{idx}'.encode()).hexdigest()[:16]}.pdf"


def _doc_rows_for_meeting(m) -> list[dict]:
    key, council, committee, name, date, mid, n = m
    host = COUNCILS[council]["host"]
    url = f"https://{host}/ieListDocuments.aspx?CId=145&MId={mid}"
    raw_date = (date - dt.timedelta(days=1)).isoformat()
    texts: list[str | None] = []
    # doc 1 = agenda pack with no extracted text (observed defect)
    texts.append(None)
    special = {"M1": LIBRARY_REPORT, "M2": SCRUTINY_MINUTES, "M3": ADULTS_REPORT, "M5": ADUR_MINUTES}
    if key in special:
        texts.append(special[key])
    i = 0
    while len(texts) < n:
        i += 1
        if i % 3 == 0:
            texts.append(SHORT_TEXTS[i % len(SHORT_TEXTS)])  # blank/short -> not usable
        elif i % 7 == 0 and len(texts) > 3:
            texts.append(texts[-1])  # exact duplicate observation
        else:
            texts.append(f"Report {key}-{i}\n\n" + FILLER * 2)
    rows = []
    for j, text in enumerate(texts[:n]):
        rows.append({
            "council_name": council, "committee_name": committee, "meeting_name": name,
            "meeting_date": raw_date, "meeting_source_url": url, "document_kind": "unclassified",
            "document_name": None, "contains_agenda": "f", "contains_attendees": "f",
            "contains_decisions": "f", "is_minutes": "f", "is_media": "f",
            "source_url_discouraged_for_use": f"https://{host}/documents/s{mid}{j:02d}/item.pdf",
            "file_text": text, "file_name": _blob(council, mid * 100 + j),
            "_meeting_key": f"moderngov:{host}:meeting:{mid}",
        })
    return rows


def _doc_rows_for_decision(d) -> list[dict]:
    key, council, date, did, n, purpose = d
    host = COUNCILS[council]["host"]
    url = f"https://{host}/ieDecisionDetails.aspx?ID={did}"
    texts: list[str | None] = []
    if key == "D1":
        texts.append(LIBRARY_REPORT)  # same report attached to the decision (duplicate content)
    i = 0
    while len(texts) < n:
        i += 1
        texts.append(None if i % 4 == 0 else f"Decision paper {key}-{i}\n\n" + FILLER)
    rows = []
    for j, text in enumerate(texts[:n]):
        rows.append({
            "council_name": council, "decision_purpose": purpose, "decision_date": date.isoformat(),
            "meeting_source_url": url, "document_kind": "unclassified", "document_name": None,
            "contains_agenda": "f", "contains_attendees": "f", "contains_decisions": "f",
            "is_minutes": "f", "is_media": "f",
            "source_url_discouraged_for_use": f"https://{host}/documents/d{did}{j:02d}/item.pdf",
            "file_text": text, "file_name": _blob(council, did * 1000 + j),
            "_decision_key": f"moderngov:{host}:decision:{did}",
        })
    return rows


def _usable(text: str | None) -> bool:
    return bool(text) and len(text.strip()) >= 100


# ----------------------------------------------------------------------------- build


def build(out: Path = DEFAULT_OUT) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    wal = out.with_suffix(out.suffix + ".wal")
    if wal.exists():
        wal.unlink()
    registry = load_party_registry()

    con = duckdb.connect(str(out))
    con.execute("CREATE SCHEMA raw; CREATE SCHEMA core; CREATE SCHEMA meta;")

    # raw.councillors (all VARCHAR, duplicates preserved)
    con.execute(
        "CREATE TABLE raw.councillors (council_id VARCHAR, raw_division VARCHAR, raw_identifier VARCHAR, "
        "url VARCHAR, raw_name VARCHAR, raw_party VARCHAR)"
    )
    con.executemany(
        "INSERT INTO raw.councillors VALUES (?, ?, ?, ?, ?, ?)",
        [
            (COUNCILS[c]["id"], div, ident, f"https://{COUNCILS[c]['host']}/mgUserInfo.aspx?UID={ident}", name, party)
            for c, div, ident, name, party in COUNCILLORS
        ],
    )

    # core.memberships: dedupe on (council, identifier) keeping first; normalise party; flag vacancies
    con.execute(
        "CREATE TABLE core.memberships (council VARCHAR, person_name VARCHAR, party_raw VARCHAR, "
        "party_norm VARCHAR, is_vacancy BOOLEAN, source_identifier VARCHAR)"
    )
    seen: set[tuple[str, str]] = set()
    mem_rows = []
    for c, _div, ident, name, party in COUNCILLORS:
        if (c, ident) in seen:
            continue
        seen.add((c, ident))
        is_vac = name.strip().lower() in {"vacancy", "vacant", "casual vacancy"}
        mem_rows.append((c, name, party, "" if is_vac else normalize_party(party, registry), is_vac, ident))
    con.executemany("INSERT INTO core.memberships VALUES (?, ?, ?, ?, ?, ?)", mem_rows)

    # raw.minutes_docs + raw.decision_docs (all VARCHAR), core.meetings, core.decisions, core.doc_texts
    minutes_cols = [
        "council_name", "committee_name", "meeting_name", "meeting_date", "meeting_source_url",
        "document_kind", "document_name", "contains_agenda", "contains_attendees", "contains_decisions",
        "is_minutes", "is_media", "source_url_discouraged_for_use", "file_text", "file_name",
    ]
    decision_cols = [
        "council_name", "decision_purpose", "decision_date", "meeting_source_url", "document_kind",
        "document_name", "contains_agenda", "contains_attendees", "contains_decisions", "is_minutes",
        "is_media", "source_url_discouraged_for_use", "file_text", "file_name",
    ]
    con.execute("CREATE TABLE raw.minutes_docs (" + ", ".join(f"{c} VARCHAR" for c in minutes_cols) + ")")
    con.execute("CREATE TABLE raw.decision_docs (" + ", ".join(f"{c} VARCHAR" for c in decision_cols) + ")")
    con.execute(
        "CREATE TABLE core.meetings (meeting_key VARCHAR PRIMARY KEY, council_name VARCHAR, meeting_name VARCHAR, "
        "date DATE, doc_count INTEGER, date_method VARCHAR, source_url VARCHAR)"
    )
    con.execute(
        "CREATE TABLE core.decisions (decision_key VARCHAR PRIMARY KEY, council_name VARCHAR, date DATE, "
        "doc_count INTEGER, date_method VARCHAR, source_url VARCHAR)"
    )
    con.execute(
        "CREATE TABLE core.doc_texts (doc_key VARCHAR PRIMARY KEY, meeting_key VARCHAR, decision_key VARCHAR, "
        "council_name VARCHAR, file_text VARCHAR, source_url VARCHAR)"
    )

    doc_text_rows = []
    for m in MEETINGS:
        council, name, date = m[1], m[3], m[4]
        rows = _doc_rows_for_meeting(m)
        con.executemany(
            f"INSERT INTO raw.minutes_docs VALUES ({', '.join('?' * len(minutes_cols))})",
            [tuple(r[c] for c in minutes_cols) for r in rows],
        )
        con.execute(
            "INSERT INTO core.meetings VALUES (?, ?, ?, ?, ?, ?, ?)",
            [rows[0]["_meeting_key"], council, name, date, len(rows), "raw+1d_title_confirmed", rows[0]["meeting_source_url"]],
        )
        for r in rows:
            if _usable(r["file_text"]):
                doc_text_rows.append((r["file_name"], r["_meeting_key"], None, council, r["file_text"], r["source_url_discouraged_for_use"]))

    for d in DECISIONS:
        council, date = d[1], d[2]
        rows = _doc_rows_for_decision(d)
        con.executemany(
            f"INSERT INTO raw.decision_docs VALUES ({', '.join('?' * len(decision_cols))})",
            [tuple(r[c] for c in decision_cols) for r in rows],
        )
        con.execute(
            "INSERT INTO core.decisions VALUES (?, ?, ?, ?, ?, ?)",
            [rows[0]["_decision_key"], council, date, len(rows), "raw", rows[0]["meeting_source_url"]],
        )
        for r in rows:
            if _usable(r["file_text"]):
                doc_text_rows.append((r["file_name"], None, r["_decision_key"], council, r["file_text"], r["source_url_discouraged_for_use"]))

    con.executemany("INSERT INTO core.doc_texts VALUES (?, ?, ?, ?, ?, ?)", doc_text_rows)

    con.execute("CREATE TABLE meta.build_info (kind VARCHAR, built_at TIMESTAMP, note VARCHAR)")
    con.execute(
        "INSERT INTO meta.build_info VALUES ('stub', now(), 'Synthetic stub for Track B. Replace with the real artifact from Track A.')"
    )
    con.close()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    path = build(args.out)
    con = duckdb.connect(str(path), read_only=True)
    print(f"Built stub DuckDB at {path}")
    for t in ["raw.councillors", "raw.minutes_docs", "raw.decision_docs", "core.memberships",
              "core.meetings", "core.decisions", "core.doc_texts"]:
        print(f"  {t:20s} {con.execute(f'SELECT count(*) FROM {t}').fetchone()[0]:>5} rows")
    con.close()


if __name__ == "__main__":
    main()
