# Council Gateway MCP — Demo Narrative
**Campaign Lab Council Data Hack Day · 22 Aug 2026 · Kevin (GPP)**
Built from a three-perspective review of the build plan: strategic consultant (synthesis), a serving UK councillor (political/operational reality), and a local resident (lived experience). Bullet logic for slides — not slides yet.

---

## 1. The problem today

**One sentence:** Every decision UK councils make is *technically public and practically invisible* — published, but buried in 1.59 million PDFs across 320 differently-broken websites that no normal person, and no AI, can actually read.

- **For residents, information is an ambush.** You learn about the LTN from a laminated notice on a lamppost with 21 days to object; you learn the leisure centre is closing from the swimming teacher. Finding the *why* means a ModernGov maze of committees you've never heard of and PDFs called "Item 7 — Appendix C". Most people try once, give up after 20 minutes, and never try again.
- **The vacuum is filled by the rumour mill.** Local papers are gone (one "local democracy reporter" can cover seven councils). First contact with a council decision is now a distorted Facebook post — and because nobody can check, the loudest, angriest version wins. When you can't find out why, you assume the worst. That is the trust problem in one sentence.
- **Councils can't search their own memory.** A cabinet member: "I've had a democratic services officer spend half a day clicking through archives to answer 'when did we last review this fee schedule?' The answer exists. It's in a PDF. Nobody can find it."
- **Decision-makers vote on packs they haven't read.** 240-page agenda packs land at the 5-working-day legal minimum; councillors with day jobs read the exec summary and trust the rest. Scrutiny fails not from lack of will but lack of capacity — no researchers, no way to interrogate prior decisions or compare neighbouring councils.
- **FOI has become the public's search function.** A meaningful share of FOI requests are for things *already published* — because published-but-unfindable is indistinguishable from secret.
- **And the moment is now:** AI assistants are where people already ask questions — but ask ChatGPT or Claude what your council decided last Tuesday and it can only guess. The data exists (this room scraped it); the assistants can't reach it.

## 2. Why we are building this (the idea)

**One sentence:** We didn't build another app nobody will download — we made 1.59 million council documents native to every AI assistant, with one pasted URL.

- **The insight:** the missing piece isn't another dashboard or portal — it's a *connector*. People already have a natural-language interface they trust and use daily. The bottleneck is that it can't see council data. MCP is the standard plug; we built the socket.
- **What it is:** a public, no-auth MCP server over the Council Gateway dataset — 320 councils, ~130k meetings, 1.59M documents with extracted minutes text, ~35k decisions since Jan 2023. Eight task-shaped tools designed for how agents actually work: resolve a council by name, search (summary-first, full-text fallback), triage a document by its topline before spending tokens, and jump straight to the passage — "the bit about the leisure centre" in a 200-page minutes PDF, in one call.
- **Receipts by design, not by promise.** The architecture forces verbatim ground truth: the assistant quotes the exact extracted passage and links the real source PDF. Both our councillor and our resident independently said the same thing — *no receipt, no trust*. A summary without a link is a gimmick; a quoted minute with a link is a tool.
- **Zero adoption friction.** No app, no account, no council login. Claude: paste a URL in Connectors. ChatGPT: developer-mode connector. Cursor: three lines of JSON. Anyone in the demo room can be using it before the next presenter is on stage.
- **Built to be built on:** one server serves every track in this room — opposition research, journalist tooling, comparison leaderboards, weekly briefings all become prompts, not projects. Graph-DB and councillor-data teams can plug in behind the same tool surface without breaking anyone.

## 3. What problem we solve — and what success looks like

**One sentence:** We collapse "20 minutes of PDF archaeology by a specialist" into "one plain-English question by anyone" — and every answer comes with a receipt.

**For residents** — from rumour to receipts:
- Trigger moments, not daily use: the planning notice, the council-tax letter, the half-believed Facebook rumour. "Did the council actually decide to close the leisure centre?" answered in two minutes from the actual minutes.
- Success: someone posts the conspiracy version on Facebook, and within the hour someone replies with the quoted minute and the link. The rumour dies in the thread instead of running for three weeks. People may still be furious — but *accurately* furious, at the real scheme, inside the real consultation window.

**For councillors and councils** — a working institutional memory:
- Casework: pull the exact minute a resident is asking about instead of a Sunday-morning ModernGov excavation. Meeting prep: "what have we previously decided on this site?" Cross-council comparison — today a manual trawl of four differently-broken websites at 11pm — becomes a one-line prompt.
- Success signals a council would notice: FOI requests for already-published material go **down**; scrutiny members arrive with questions grounded in prior decisions and neighbouring-council comparisons — with no research budget appearing from anywhere; residents at surgeries quote actual minutes instead of Facebook paraphrases.

**For the ecosystem** — infrastructure, not an app:
- Success is other people's projects: every journalist tool, attendance tracker, and comparison leaderboard in this room can sit on this server instead of re-wrangling the API.
- The measurable near-term win: within a week, strangers we've never met are asking their own AI assistant questions about their own council — because adoption is a URL, not a download.

## 4. Why this project is needed (why us, why now, honestly)

- **Transparency law already did its job — publication happened. Usability never did.** This is the last-mile problem: the gap between "legally public" and "practically knowable" is exactly where trust in local government is bleeding out. We close that gap with data that already exists.
- **Why now (three curves crossing):** local journalism has collapsed (the human translation layer is gone) · AI assistants have become the default way millions ask questions (the new front door exists) · MCP just became a stable, stateless standard supported by every major client (the plug fits). Twelve months ago this build wasn't possible in a day; today it was.
- **Urgency kicker — LGR:** local government reorganisation is abolishing and merging councils; their websites and archives will be switched off. This dataset — made queryable — may end up the *surviving public record* of decisions those councils made. Transparency infrastructure is easiest to build before the filing cabinets are skipped.
- **Why this beats the alternatives:** another portal = one more website nobody visits; a chatbot on one council's site = one council, their framing, their budget cycle. A neutral, open connector serves all 320 councils at once and meets people inside the interface they already use.
- **Honest limits (say them on stage — they buy trust):** no councillor/voting records yet — today this is a *documents* tool on its way to being a *democracy* tool; coverage is ~Nov 2023 onward, 320 of ~400 councils, so "not found" must never be presented as "didn't happen"; summaries cover a fraction of documents (full-text fills the gap); and the whole design answers hallucination risk the only credible way — verbatim quotes, source links, honest refusals.

## 5. Closing lines (tested in persona voice)

- **Councillor:** "Every decision my council has made is technically public and practically invisible — this is the difference between transparency as a legal duty and transparency people can actually use."
- **Resident:** "You just ask it like a normal question and it shows you the exact bit of the minutes, with the link — took me two minutes to prove the leisure-centre thing on Facebook was rubbish."
- **Team close:** "We didn't build an app. We made 1.59 million council documents native to every AI assistant — and anyone in this room can connect to it right now."

---

### Suggested demo arc (maps to build plan's 3-min script)
1. **Cold open on the pain** (15s): screenshot of a real ModernGov meeting page — "this is transparency today."
2. **The one-URL moment** (30s): paste the connector URL into claude.ai live — "that's the whole install."
3. **Resident question** (60s): "What has Hackney decided recently about low-traffic neighbourhoods? Quote the minutes." Narrate the visible tool cascade → exact passage from a 200-page PDF, with source link.
4. **Councillor question** (45s): "Which of Hackney, Islington and Camden has discussed it most?" — the impossible-yesterday comparison.
5. **Close on reach** (30s): same URL in ChatGPT/Cursor + the team close line.
