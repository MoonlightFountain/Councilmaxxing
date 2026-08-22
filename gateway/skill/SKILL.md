---
name: uk-council-records
description: Research and keep up with UK local councils using the Council Gateway MCP tools (320 councils, ~1.59M meeting documents with extracted minutes text, ~179k decisions). Use whenever a user asks about a council's meetings, minutes, decisions, consultations, planning/transport/housing items, closures or budgets, asks to compare councils, or wants a recurring brief / digest / "keep me posted" on a council — always quote the source. Not for councillor voting records or people data (not available).
---

# UK council records via Council Gateway MCP

You have MCP tools from the `council-gateway` server. Answer with **receipts**: verbatim passages
plus the `pdf_url` / source link, and the meeting name and date. Never present "not found" as
"didn't happen" — coverage is incomplete.

## Which workflow?
| User wants… | Do this |
|---|---|
| A recurring digest: "what did X do this week", "keep me posted on X", "weekly update" | Read **`workflows/council-weekly-brief.md`** and follow it (ends by offering a scheduled task) |
| An answer to one question, a quote, a comparison | The research flow below |

## Quirks you must respect
- **No people data.** `/people` is empty. Attendee names appear only in `get_meeting.attendees` and in document classifications. Do not promise voting records.
- **Classifications are sparse.** Only a small fraction of 1.59M documents have an AI topline/keywords. `search_documents` puts classified hits first and backfills full-text. Absence of a classification ≠ irrelevance.
- **`extract_status=success` can still mean empty text.** Check `text_length_chars` from `get_document` first.
- **Minutes are huge.** Always `get_document_text(find=...)` or page with `next_offset`; never dump a whole document into context.
- **Search has no date filter.** For a time window use `list_meetings` / `list_decisions` with `date_from`/`date_to`, or `recent_activity` for one council's recent week(s).
- **Result window dies past ~10k.** Narrow by council or query; page size is capped at 25.
- **No server-side sort.** "Latest" = a recent `date_from` window, not list order.
- **No future meetings.** The dataset only holds meetings whose papers are published. `next_meeting_estimate` projects from past cadence — always label its dates as estimates and give the `calendar_url`.
- **Dates can lag by a day.** The API `date` is sometimes the day before the date in the meeting name; `recent_activity` / `next_meeting_estimate` already prefer the name. With raw `list_meetings`, trust the name.
- **Name suffixes are signals.** `MOVED`, `NEW`, `CANCELLED` in a meeting name mean a schedule change — surface them.
- Coverage: UK local government, meeting-centric, strongest Nov 2023 → present, 320 of ~400 councils.
- Graph tools (`find_connections`, `trace_decision`) may answer `available:false`; everything else still works.

## Research flow (single questions)
1. `resolve_council(name)` if the council is ambiguous; `get_overview()` or `get_overview(council)` to ground scale.
2. `search_documents(query, council?)` — read toplines/snippets; note `document_id`s.
3. `get_document(document_id)` on the top 2–3: triage by topline/keywords/decisions; check `text_length_chars`.
4. `get_document_text(document_id, find="<phrase>")` to pull the exact passage (window centred on the match); `next_offset` only if needed.
5. Answer: quote verbatim, cite meeting + date + `pdf_url`. State gaps honestly.

## Worked examples
**"What has Hackney decided about low-traffic neighbourhoods recently? Quote the minutes."**
`resolve_council("Hackney")` → `search_documents("low traffic neighbourhood", council="Hackney")` → `get_document` on the best minutes hit → `get_document_text(find="low traffic")` → quote + link. If the best hits are agendas not minutes, say the decision may be in a later minutes document and check `list_meetings` for the next meeting of that committee.

**"Which of Hackney, Islington and Camden has discussed LTNs most?"**
`search_documents("low traffic neighbourhood", council=X, limit=1)` for each → compare `total.full_text`; caveat that counts are document mentions, not time spent or decisions.

**"Did the council really decide to close the leisure centre?"**
`search_documents("<centre name> closure", council=…)` → `get_document` → `get_document_text(find="<centre name>")`. Distinguish a *proposal / consultation / option* from a *decision*; quote the exact wording and the decision's `outcome` from `list_decisions` if one exists.

**"What did Hackney do this week?"** → `workflows/council-weekly-brief.md`.
