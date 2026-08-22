# Workflow: council-weekly-brief

**Job:** "What did my council do this week?" — a short, linked digest of one council's recent
activity that the user can have delivered on a schedule. This is the retention workflow: it must
always end by offering to set itself up as a recurring task.

**Triggers:** "what did <council> do this week / this month / recently", "weekly council update",
"keep me posted on <council>", "brief me on <council> every week", "anything new at <council>?",
"send me a digest of <council>", "what's <council> been deciding".

## Inputs
- `council` — always confirm with `resolve_council` on the first run (ambiguous names: Newcastle,
  Richmond, Kingston…). Reuse the confirmed `council_id` afterwards.
- `window` — default last 7 days; if the user names a cadence ("every fortnight"), use it. Pass
  `days=` or explicit `date_from`/`date_to`.
- `topics` (optional) — words the user cares about ("schools", "parking", "the leisure centre").
  Map to the `topics` buckets returned by the tools, and also use them as `find=` phrases.

## Flow (3 tool calls in the normal case)
1. `recent_activity(council, days=7)` — one call returns meetings (committee, date, flags,
   document titles, topics), decisions (key first, money extracted), `money_mentions`,
   `topic_counts`. Default cap is 10 meetings; it reports `meetings_truncated` — say so if > 0.
2. `next_meeting_estimate(council)` — cadence-based projections per committee. **Every date from
   this tool is an estimate** (the dataset holds no future meetings). Print the top 3 by date with
   their `confidence`, and the `calendar_url` so the user can confirm.
3. Only for the top 1–2 items the user would care about: `get_document(document_id)` then
   `get_document_text(document_id, find="<item phrase>")` to pull one quotable sentence. Do not
   read whole packs. Skip this step entirely in a scheduled run if the window is quiet.

Fallback when `recent_activity` is rate-limited or times out: `list_meetings(council, date_from,
date_to)` → `get_meeting` on at most 5 → `list_decisions(council, date_from, date_to, limit=100)`.

## Output contract (≤ 250 words; every bullet carries a link)
```
<Council> — week to <date>
Met: <n> meetings — <committee (date)>, … [links]
Decided (key decisions first): • <topline> — <decision_maker>, <date> [link] (≤ 5)
Money: • £<amount> — <what> [link] (top 3, from `money_mentions`)
Schedule changes: • <meeting> — MOVED/NEW/CANCELLED [link]   (omit if none)
On the agenda (from document titles): <2–4 notable items, e.g. "Graffiti Removal Policy + EqIA"> [meeting link]
Likely next (ESTIMATES — confirm at <calendar_url>): • Cabinet ~Mon 14 Sep, 18:00 (high) • …
Not covered: <window quirks: meetings truncated, decisions with no topline, coverage gaps>
```
Then ONE offer, verbatim shape:
> Want this every week? I can set up a scheduled task with this exact prompt:
> "Run the council-weekly-brief workflow for <council> (council_id <id>), last 7 days, topics: <…>."

- If the client supports scheduled tasks / routines, create it on a clear yes (weekly, the user's
  preferred day/time). If it doesn't, print the prompt text for the user to paste into one.
- Never send anything. If the user wants it emailed to a group, create a **draft** they send.

## Rules that keep it honest
- Prefer `date` from the tool (it already trusts the meeting name over the API date, which can lag
  by a day). If a meeting has `date_source: "api"`, add "(date from listing)".
- A decision topline that just says "approve recommendations" carries no information — drop it or
  summarise the count ("+4 procedural approvals").
- `money_gbp` is extracted from the topline/purpose by regex: it is the amount *mentioned*, not
  necessarily the amount *spent*. Say "up to £1.93M" when the text says "up to".
- "Not found" ≠ "didn't happen": coverage is strongest Nov 2023 → present, 320 of ~400 councils,
  and a meeting appears only once its papers are published.
- Quiet week? Say so in one line and still print the "likely next" block — that is what the user
  set the task up for.
