# Council Gateway MCP — from "ask a question" to "solve my headache"
**Skills & product-extension proposal · 22 Aug 2026 · Kevin (+ Claude)**

## 0. Verdict in five lines

1. **Yes, you need custom skills — but not the kind you have.** The shipped `SKILL.md` is a *research protocol* ("resolve → search → triage → quote"). It makes the assistant competent; it gives the user no reason to come back. Nothing today is *job-shaped*.
2. **The MCP cannot set reminders, and never should.** It is read-only and stateless by design. "Remind me / watch this / tell me when" lives in the **client's** tools (Claude scheduled tasks, calendar and mail connectors). A skill is the glue that composes the MCP's read tools with the user's action tools. That is the whole product move.
3. **The data is backward-looking** (verified live: Hackney meetings 22 Aug → 31 Oct = **0**). "Next meeting" must be *estimated from cadence* and labelled as such until the upstream scrapes forward calendars (ModernGov sits behind Cloudflare — Hackney returned a JS challenge — so we can't cheaply scrape it ourselves).
4. **Retention comes from two things**, not from more tools: (a) a *recurring* job the user sets once (weekly brief, consultation tracker, topic watch) and (b) a *shareable* output (the fact-check reply that kills a Facebook rumour). Build those first.
5. **Ship job workflows twice**: as **MCP prompts** in `server.py` (zero-install, shows up as a menu inside the connector in Claude clients) *and* as a skill bundle for clients that support skills. Add 2–3 small **server-side aggregation tools** so the recurring jobs run in 1–3 calls instead of 15–25 (rate limit is 300/min per client IP; upstream 20 s timeouts).

## 1. What the MCP is today (and how it's used)

| Layer | What exists | What it does for a user |
|---|---|---|
| Tools (8 + 2) | `resolve_council`, `search_documents`, `get_document`, `get_document_text`, `get_meeting`, `list_meetings`, `list_decisions`, `get_overview`; graph stubs | Lets an LLM *find and quote* one thing |
| Resource | `councilgateway://guide` | Quirks list for the model |
| Prompt | `investigate_topic(topic, council?)` | The one "workflow" — still a Q&A |
| Skill | `gateway/skill/SKILL.md` (+ GPT block, snippet) | Same protocol, three worked examples, all questions |

Usage pattern this produces: **trigger moment → one question → one answer with receipt → leave.** Fine for the demo, zero retention. The narrative in `03-demo-narrative.md` already names the real jobs (casework, meeting prep, FOI-before-you-FOI, rumour-killing, cross-council comparison, weekly briefings) — none of them is packaged.

### Data facts that constrain the design (verified live today)
- **No future meetings.** `list_meetings(Hackney, 2026-08-22 → 2026-10-31)` → `total: 0`. The scrape indexes what has been *published for a past meeting*.
- **Decision toplines are good enough to aggregate.** Recent Hackney decisions carry LLM toplines ("approve procurement of Floating Housing Support… up to £1,932,000 over 7 years"), `is_key`, `decision_maker`, `outcome`. Enough for "top issues" and a weekly digest without reading PDFs.
- **Meeting records are document-title rich, topline poor.** Cabinet 20 Jul 2026: 19 documents with informative titles (Overall Financial Position, Savings Performance Assessment, Graffiti Removal Policy + EqIA, Britannia Masterplan Phase 2b, a paddling-pool petition) but `topline: null`, `attendees: []`, `decisions: []`. Titles are the cheap triage signal; decisions must be joined from `list_decisions` by date.
- **Consultation deadlines are findable in text.** `search_documents("consultation closes", Hackney)` → "The consultation closes at 23:59 on 26 February 2025", "…closes on 12 October 2025". Extractable with a regex after `find=`. Caveat: the document appears when the *meeting* is published, often weeks into the consultation window.
- **Date off-by-one.** "Council – Tuesday 28 July 2026" has `date: 2026-07-27`; "Planning Sub-Committee – Wednesday 29 July" has `2026-07-28`; Cabinet Monday 20 July has `2026-07-20`. Skills must **prefer the date in the meeting name** when they differ. Worth a line in the guide and a fix upstream.
- **Meeting-name suffixes carry signal**: `MOVED`, `NEW`, `CANCELLED` appear in names. Free "schedule changed" detector for a watch skill.

## 2. Where each capability has to live

| Need | MCP tool (server) | Skill / prompt (client) | Client-side action tool |
|---|---|---|---|
| Find & quote | ✅ exists | protocol (exists) | – |
| Aggregate a period (what happened this week) | **add `recent_activity`** (1 call) | digest formatting, ranking | – |
| Rank top issues | skill now; `top_issues` server tool later | clustering by `config/topics.yaml` | – |
| "Next meeting" | **add `next_meeting_estimate`** (cadence inference) | label as estimate + link to council calendar | calendar event |
| Reminders / watches | ❌ never (stateless) | skill writes the *prompt* for a scheduled task | **scheduled task / routine** |
| Deadline capture | – | regex over `find="consultation closes"` | **calendar event** |
| Send / draft to someone | – | drafts text, never sends | **mail draft** (user approves) |
| Persistent watchlist across devices | server state = a product build (v2) | – | – |

The right-hand column is why skills are the product: the MCP stays pure and public; the *composition* with the user's own tools is where "set a reminder of blah" becomes real.

## 3. Proposed skills — job-shaped, tiered

Each skill = trigger phrases + flow over existing tools + output contract + the client action it ends with. "Calls" = rough tool calls today / with the §4 server additions.

### Tier 1 — build now (retention + shareability)

**S1 · `council-weekly-brief`** — *"What did my council do this week?"* set once, arrives weekly.
- Flow: `list_meetings(council, last 7 days)` → for each meeting `get_meeting` (titles) → `list_decisions(council, same window, is_key first)` → bucket by `topics.yaml` → 5-bullet brief: *met / decided / money moved (£ in toplines) / schedule changes (MOVED/NEW) / likely next meetings (estimate)*, every bullet with a link.
- Ends with: offer to **create a weekly scheduled task** with the same prompt, and/or a mail draft to a ward group.
- Calls: ~12–20 today / **3** with `recent_activity` + `next_meeting_estimate`.
- Why first: it's the only thing here that makes the connector *come to the user*.

**S2 · `fact-check-a-claim`** — *"Is it true the council is closing the paddling pool?"*
- Flow: extract the entity/claim → `search_documents(entity, council)` → `get_document` on top 2–3 → `get_document_text(find=entity)` → classify the status as **proposal / consultation / option / decision / rejected** by quoting the operative wording → cross-check `list_decisions` for an `outcome`.
- Output contract: verdict line, status, verbatim quote, meeting + date, `pdf_url`, **and a ≤80-word reply the user can paste into the thread.**
- Calls: 4–6. Why: this is the demo's stated success metric ("the rumour dies in the thread") — make it one prompt.

**S3 · `consultation-tracker`** — *"What can I still have a say on in Camden?"*
- Flow: `search_documents("consultation closes" | "closing date" | "have your say", council)` → `get_document_text(find=…)` → regex dates → keep those ≥ today → table: topic, closes on, how to respond (quoted), source.
- Ends with: **calendar events** for each deadline (−3 days reminder), and offer S5 to draft a response.
- Calls: 6–10. Caveat to print: documents surface at meeting publication, so some windows are already short — say so.

**S4 · `meeting-prep`** (councillor / officer / journalist) — *"Brief me for Monday's Cabinet."*
- Flow: find the meeting (`list_meetings` by name/date; or the *last* meeting of that committee if the next isn't indexed yet) → `get_meeting` → group documents by agenda item from titles → for each substantive item `get_document` (topline, `text_length_chars`) → `get_document_text(find=<item keyword>)` for the recommendation paragraph → **prior history**: `search_documents(item, council)` + `list_decisions(council, last 24 months)` → 1-page brief: item, what's being asked, £, what was previously decided (dated), 2 questions to ask.
- Calls: 15–30 (cap items to 6; say which were skipped). The 240-page-pack problem from the narrative, solved as a prompt.

### Tier 2 — next (daily headaches for specific personas)

**S5 · `have-your-say`** — draft a consultation response / planning objection grounded in the council's *own* policy wording (Local Plan, adopted strategy): `search_documents(policy term)` → quotes → a response that cites the council's documents back at it. Ends with a **mail draft** (user sends). Pairs with S3.

**S6 · `foi-or-not`** — before filing an FOI: search what's already published; if found → answer + link (FOI avoided); if not → draft the FOI request stating precisely what was searched and not found. Directly targets "FOI has become the public's search function."

**S7 · `casework-lookup`** (councillor) — resident query → exact minute, decision outcome, `decision_maker`, date → **draft reply to the resident** with receipt. Same flow as S2, different output contract and tone.

**S8 · `top-issues`** (journalist / campaigner / new councillor) — *"Top 10 issues at Cheshire East since May."* `list_decisions(window, up to 100)` + `list_meetings(window)` → cluster toplines/titles by `topics.yaml` + entity names → rank by frequency, `is_key`, £ mentioned, `contentiousness_score` where a classification exists → ranked list, each with 1 quote + link. Promote to a server tool once the ranking rules settle (deterministic, many calls).

**S9 · `council-compare`** — *"How do Hackney, Islington and Camden handle graffiti removal / CTS schemes / 20mph?"* per-council search (`limit=3`) → quote the operative policy → table. Caveat: mention counts ≠ importance.

### Tier 3 — later / needs data or server work

**S10 · `topic-watch`** — "tell me whenever any London council discusses LTN removal." Same as S1 but topic-first and cross-council; needs `search_documents` to have a date filter or `recent_activity` cross-council. Until then: scheduled task + `list_meetings` per council is too many calls — park.

**S11 · `cuts-and-closures-radar`** — lift the `signal_taxonomy` (positive terms, negative context) from `config/topics.yaml` into a skill that scans a council's recent documents weekly. Noisy without the deterministic scanner; better as a server tool over `councilgraph/signals.py`.

**S12 · `who-was-in-the-room`** — attendee/decision tracing. Blocked on the graph backend (`trace_decision`) and on `/people` being empty. Keep the honest refusal.

## 4. Server additions that make Tier 1 reliable (small, non-breaking)

1. **`recent_activity(council, days=7 | date_from/date_to)`** → `{meetings:[{meeting_id, name, committee, date, n_documents, document_titles[:12], flags:[MOVED|NEW|CANCELLED]}], decisions:[… is_key first …], money_mentions:[{decision_id, amount_gbp, topline}]}`. One call replaces the 12–20 the weekly brief needs; upstream calls ≤ 1 + n_meetings (cap 10). Also the natural backbone for S8/S10.
2. **`next_meeting_estimate(council, committee?)`** → for each committee seen in the last 12 months: cadence (median gap), weekday, usual time (from the name), last date, **estimated next date ± window**, `confidence`, and the council's calendar URL (`base_scrape_url`). Always labelled `"estimate": true`. Turns "no future data" into a usable reminder with honest framing.
3. **`list_committees(council)`** — distinct committee names from the last 12 months with counts. Needed for watch setup UX ("which committees?").
4. **Prompts** for each Tier-1 skill in `server.py` (`weekly_brief`, `fact_check`, `consultation_deadlines`, `meeting_prep`). Prompts travel with the URL; skills need an upload. Tool descriptions already carry 80% of quirk knowledge; prompts carry the *jobs*.
5. Guide additions: date off-by-one rule; name suffix flags; "next meeting" = estimate.

Not now: server-side watchlists + email (needs auth, state, a sender reputation — that's a product, not a hack-day extension). Forward-calendar scraping: blocked by Cloudflare on at least Hackney; raise with the upstream provider (Poteris) instead — they already scrape ModernGov.

## 5. Packaging recommendation

- **One skill bundle, hub + workflows**, not nine overlapping skills. `SKILL.md` = the existing protocol + quirks + a router table ("if the user wants X → read `workflows/X.md`"); each workflow file is ≤1 page with trigger phrases, flow, output contract, and the *ending action* (scheduled task / calendar / draft). Overlapping skill descriptions fight each other at trigger time; one description listing the jobs routes cleanly.
- Mirror the Tier-1 workflows as **MCP prompts** (see §4.4) so ChatGPT/Cursor/Claude users who never upload a skill still see a menu of jobs.
- Every workflow ends with the same three lines: what was found, what was *not* searched/found (coverage), and **one offered next action**. The offer is the retention hook — don't bury it.
- Scheduled tasks: the skill should output the exact prompt text for the task (council, topics, cadence) so the user can paste it into a routine, or create it directly where the client supports it.

## 6. Forks for Kevin

| Fork | Option A | Option B | Recommendation |
|---|---|---|---|
| Where jobs live | Skill bundle only | Prompts in server + skill bundle | **B** — prompts are zero-install; cost is ~40 lines |
| Weekly brief without server changes? | Ship skill on 15–20 calls | Add `recent_activity` first | **B** — today's version will time out on busy councils |
| "Next meeting" | Say "not available" | `next_meeting_estimate` with honest labelling | **B** — an estimate with a link beats a refusal for reminders |
| First persona | Residents (S1–S3) | Councillors (S4, S7) | **Residents** for reach; S4 is the one a councillor would pay for — build it second |
| Scope for a first cut | S1 + S2 + S3 + 3 server tools + prompts | All Tier 1+2 | **First cut** — measure repeat use within 7 days before widening |

## 7. What "users love it" would look like (measurable)
- A connector user creates ≥1 scheduled task from S1/S3 in their first session.
- S2 replies get pasted somewhere public (ask for a screenshot in the demo room).
- Repeat use within 7 days > 30% of first-week users (Cloud Run logs already carry one line per tool call — add a per-client hash to count returners).

---

## Appendix A — Draft of S1 as a workflow file (shape reference)

```markdown
# workflow: council-weekly-brief
Trigger: "what did <council> do this week / recently", "weekly council update",
"keep me posted on <council>", "brief me on <council> every <cadence>".

Inputs: council (resolve it), window (default last 7 days; align to the
scheduled-task cadence), topics of interest (optional; map to topics.yaml buckets).

Flow
1. resolve_council(name) → confirm; get_overview(council) only on first run.
2. recent_activity(council, window)  [fallback: list_meetings + get_meeting per meeting,
   cap 10; list_decisions(council, window, limit=100)].
3. Bucket decisions and document titles by topic; pull £ amounts from toplines.
4. Flag meetings whose name contains MOVED / NEW / CANCELLED.
5. next_meeting_estimate(council) → "likely next: Cabinet ~Mon 14 Sep (estimate)".
6. For the top 2 items only, get_document_text(find=<item>) for one quotable line.

Output (≤250 words, every bullet linked)
- Met: …  · Decided (key first): …  · Money: …  · Schedule changes: …
- Likely next meetings (estimates; confirm at <council calendar url>): …
- Not covered: <what the window/coverage may have missed>.
End with ONE offer: "Set this up weekly? I'll create a scheduled task with this
exact prompt (council, topics, cadence)." If the client has no scheduler, print
the prompt text to paste.
Never send anything; draft only.
```
