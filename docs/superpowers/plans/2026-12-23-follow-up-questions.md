# Follow-up questions (conversation context, without saved conversations)

**Goal:** a follow-up such as "and in 24.4?" or "how do I configure it?" is understood from the conversation on
screen, so it is answered as the complete question the user meant. This was the main feedback on the app (2026-12-22):
"it is not carrying the context if we ask 2nd question".

**Branch:** `feature/follow-up-questions`, from `feature/auth-step3`.

**Not in this plan:** saving conversations per user on the server (a later step; it will reuse everything here and
only change where the history comes from), streaming answers, a re-ranker, feedback buttons.

## How production RAG apps do it, and what we take from it

1. Keep the conversation's history.
2. Rewrite each follow-up into a complete question with a small, fast model, using the recent turns.
3. Search with the rewritten question.
4. Answer with the instructions, the recent turns, the new passages and the question.
5. Log the rewritten question; test with multi-turn conversations.

We do all five. For now the history comes from the browser: the web app already holds the open conversation's turns,
so it sends the last few with each question and the server stays stateless.

## Decisions (defaults, change if needed)

| Decision | Default |
|---|---|
| Rewrite model | Claude Haiku on the server (`REWRITE_MODEL`); the answering model's provider. On the laptop with Ollama: the local model (slower) or rewriting off |
| History sent | The last 4 answered turns of the open chat |
| Answer text per turn | Cut to 2,000 characters by the web app (enough to resolve "it", "that version") |
| "Searched for: ..." line | Shown under an answer whose question was rewritten |
| Paid runs | Costs stated and approved before any live Claude run; Haiku pricing checked first |

## Keeping conversations and topics apart

- **Two chats:** only the open chat's turns are sent. New chat remounts the chat page, so it starts with no history;
  the sidebar lists only the open chat's questions. The server keeps no conversation state, so requests (and users)
  can't mix: each request carries its own history. The app shell is keyed by username, so another user on the same
  browser starts empty.
- **A new topic in the same chat:** the rewrite prompt uses history only to resolve references ("it", "that",
  "this version", "what about...", "and in 24.4?") and returns a complete or unrelated question unchanged. Checks in
  code, since the model can still get it wrong:
  - a product or version named in the new question wins over the history;
  - the rewrite may not invent: a version number or a master-list product that is in neither the question nor the
    history rejects the rewrite (the original question is used);
  - filters chosen in the web app always win;
  - an error, a timeout, an empty or overly long rewrite: the original question is used. A rewrite never fails a
    request.
- **When answering:** history only explains references; facts and `[n]` citations come only from the current
  passages.
- **Visible:** "Searched for: ..." shows how the question was understood.

## Outcome (2026-12-23)

Steps 1, 2, 4 and 5 are done; step 3 is held back (nothing in the tests called for it).

- Rewrite test (`scripts/score_follow_ups.py tests/data/follow_ups.json`, 19 follow-ups incl. topic switches and
  comparisons): 19/19 with Claude Haiku, about $0.001 a run. Two fixes came out of it: comparisons are written as
  "What changed between X and Y?" (otherwise the app searched them as ordinary questions), and "the same" counts as
  relating two products. A third prompt change (no copying of answer details) was measured, scored no better on
  search (11/15 vs 13/15) and was undone.
- Search check (24.4 guides, fastembed, top 6; files in the developer's acceptance folder): right passage for 13/15
  follow-ups as typed and 13/15 rewritten (11–13 across runs). This index holds one version only, so it cannot show
  the main gain (version switches); searching with both questions and merging was considered and left out (no
  measured need).
- Browser walkthrough (Haiku answers): follow-ups rewritten and answered correctly with "Searched for" shown, a topic
  switch left as asked, New chat sends no history (confirmed in the question log). Follow-ups took 3–4 s.
- Not yet checked: answers written by Opus, and version switches on an index holding several versions.

## Steps

### Step 1: send the recent turns with each question

- API (`src/rag/api/schemas.py`): `ChatRequest.history: list[HistoryTurn] | None`, at most 4 turns;
  `HistoryTurn = {question (1–2,000 characters), answer (1–4,000 characters)}`, extra fields refused. Invalid → 422.
  Accepted and passed on, but not used until Step 2; a request without `history` works exactly as before.
- Web app (`ChatPage.tsx`, `api/types.ts`): with each question, the last 4 answered turns of the open chat
  (`{question, answer}`, the answer cut to 2,000 characters); failed, cancelled and waiting turns are left out. The first
  question of a chat sends no `history`.
- Tests: schema limits (5 turns, too long, extra field, empty → 422), an old-style request unchanged; the web app
  sends nothing on the first question, the last 4 answered turns later, answers cut to 2,000, failed turns left out,
  New chat sends nothing.

### Step 2: rewrite the follow-up

- `src/rag/generation/rewrite.py`: `condense(question, history, chat_model) -> str` with its own prompt (rewrite only,
  keep products and versions, don't answer, output only the question) and the checks above (`accept_rewrite()`:
  length, invented versions/products, empty). Only called when there is history.
- Model: setting `REWRITE_MODEL` (empty = the answering model), same provider as `LLM_PROVIDER`; built in
  `providers.py`, held in `Services.rewrite_model`, short timeout, no long retries. Setting `FOLLOW_UPS`
  (default on) turns rewriting off. Check the Claude API docs (skill) for the Haiku model id and which request
  options it accepts before writing the Claude call.
- `/chat`: rewrite first, then the comparison check (`looks_like_comparison` / `parse_comparison`) and the search run
  on the rewritten question; the user's filters unchanged.
- Response: `standalone_question` (null when not rewritten). Question log: `standalone_question` and the number of
  history turns.
- Tests (fake models): follow-up rewritten and searched with; first question not rewritten; failure, timeout, empty,
  too long, invented version, invented product → original question; a comparison follow-up becomes a comparison;
  filters win; log fields.

### Step 3: recent turns in the answer prompt

- `ANSWER_PROMPT` gets the recent turns as a separate, clearly marked block before the passages, with the rule: use
  the conversation only to understand what the question refers to; facts and citations only from the passages.
- Token budget: at most the 4 turns as sent (bounded by the Step 1 limits).
- Tests: the prompt contains the turns only when given; citations still only to current passages; the fixed
  "I don't know" still works. Re-check answers with the real model (prompt wording changes behaviour).

### Step 4: show it in the web app

- "Searched for: ..." under an answer that has a `standalone_question`.
- Tests, then `npm run typecheck && npm test && npm run build`.

### Step 5: check that it really works

1. Multi-turn test set (`tests/data` or a scratch file, not client text): 10–15 short conversations from the boss's
   questions, e.g. "What's new in Documentum 26.4?" → "How do I configure it?"; a comparison → "what about
   platforms?"; topic switches (Documentum → InfoArchive) that must come back unchanged. For each follow-up: is the
   rewrite right, is the answering passage found.
2. Deliberate breakages, to prove the tests catch faults.
3. Live run with Claude: cost stated and approved first.
4. Browser walkthrough: a question, a follow-up, a topic switch, New chat.
5. Report the results as they are; commit only when asked.

## Effort

About 1–1½ days including testing.
