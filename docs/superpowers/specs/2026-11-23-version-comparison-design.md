# Version comparison: design

Date: 2026-11-23 · Branch: `docs/version-comparison-design` (from `integration` at `b037f14`) · Approach chosen: **A** (a change list prepared once)

## Intent

The project lead asked: *"if i prompt diff. b/w 16.2 to 24.4, our system should tell the output."* Someone types a comparison question in Chat and gets a reliable, cited answer listing what changed between two OpenText Content Server / Content Management versions.

Today Chat answers from 3 retrieved passages. That works for one fact in one version. It cannot answer a comparison: 16.2 → 24.4 spans 22 releases, each with 6–10 pages of new features, and no single passage says "what changed since 16.2".

**What "difference between 16.2 and 24.4" means (decided 2026-11-23):** every change in the releases **after 16.2, up to and including 24.4**. That is 16.4, 16.6, 16.7, 20.2, 20.3, 20.4, 21.1 … 24.3, 24.4, which makes 22 releases. Each release note lists only what changed since the previous release, so the difference between two versions is the sum of the changes in between. Comparing only the 16.2 and 24.4 documents would set "what 16.2 added" against "what 24.4 added", which is not the difference. 16.2's own changes are excluded, because someone on 16.2 already has them. One-version questions ("What's new in 24.4?") keep working as today.

**The likely reader** (our call, from the lead's wording "16.2 to 24.4"): someone planning a move from one version to another, e.g. a client on 16.2 going to 24.4. So the answer leads with what could break the move (removed and deprecated features, platform support), then what's new.

## What the documents look like (checked 2026-11-23, read-only)

- **31 release notes**, one per version: 16.0, 16.2, 16.4, 16.6, 16.7, 20.2–20.4, 21.1–21.4, 22.1–22.4, 23.1–23.4, 24.1–24.4, 25.1–25.4, 26.1, 26.2, 26.4. There is none for 26.3. They are in the deployer's `Downloads\opentext-content-server\<version>\`. Only 16.2, 24.4 and 25.1 are in the app's `documents/` folder so far.
- **The product was renamed twice:** Content Suite Platform (16.0–22.1), Extended ECM (22.2–24.3), Content Management (24.4–26.4). In the app they are all product `content-management`.
- **16.4, 16.6 and 16.7 are 16.2 update packs** ("16 EP4–EP7", Content Server 16.2.4–16.2.11). Release notes from 21.3 onwards include a table that maps release numbers.
- **Every release note has the same three change sections:** *New features* (grouped by component: "Smart View, Document Management, and Mobile", "Content Aviator", "Content Management for Government", Archive Center…), *Discontinued features* and *Deprecated features*. 16.x and 20.x combine them as "2.1 Components and New features" and "2.2 Discontinued and deprecated features". 24.4 uses 2.4 / 2.5 / 2.6.
- **Notices repeat across releases.** For example, the 24.4 notes still say Tempo Box support ended with 22.4, and "Partner Database: deprecated as of 24.1, discontinued with 25.2". A notice can therefore name a version other than the one whose notes it's in.
- **16.x notes are thin.** They list only highlights per component and link to each component's own release notes on OpenText's Knowledge Center, which we have not downloaded.
- **Platform support is in the platform release notes only from 21.3 onwards.** Those have full matrices (client, server, database, application server, Kubernetes, Office, file formats, SAP…), e.g. 21.3 sections 4.1–4.15 and 24.4 section 6. The 16.0–21.2 notes, and their Installation Guides, refer to the separate *Content Server Release Notes* instead.
- **The Content Server Release Notes for 16.0–21.2 were downloaded on 2026-11-23** (the developer's decision, so that "16.2 → 24.4" gets a real platform comparison). There are 5 PDFs, about 120 pages of text, in `Downloads\opentext-content-server\content-server-release-notes\`:

  | Knowledge Center document | Covers | Content |
  |---|---|---|
  | OpenText Content Server 16 Release Notes | 16.0 (16.0.x updates) | full support matrix |
  | OpenText Content Server 16.2 Release Notes (latest version = 16.2.11, Dec 2019) | 16.2, 16.4, 16.6, 16.7 | "Changes – 16.2.0" … "Changes – 16.2.11", one section per quarterly update; support matrix as of 16.2.11 |
  | Content Server 20 Release Notes | 20.2, 20.3, 20.4 | "Changes – 20.2 / 20.3 / 20.4"; matrix as of 20.4 |
  | Content Server 21.1 Release Notes | 21.1 | changes + matrix |
  | Content Server 21.2 Release Notes | 21.2 | changes + matrix |

  - They are **much more detailed** than the 16.x–21.2 platform notes: the 16.2 one alone has 117 pages, against 16 for the platform note. They also state platform changes as sentences, e.g. "beginning with Content Server 20.4, support for Microsoft SQL Server 2014 is no longer available".
  - **Update numbering.** Content Server 16.2 had quarterly updates 16.2.0–16.2.11. The platform "EP" releases bundle them: EP2 = 16.2.0–16.2.3, EP4 = 16.2.4–16.2.5, EP5 = 16.2.6–16.2.7, EP6 = 16.2.8–16.2.9, EP7 = 16.2.10–16.2.11 (table on page 6 of the Content Server 20 notes). 20.2 is the first update after 16.2.11.
  - **Our Version list has no 16.5 (EP5).** So EP5's changes belong to the first listed version that includes them, 16.6.
- **Size:** about 2.6 million characters in total (16 pages for 16.2, about 60 for each 22.2+ release).

## Goals

- **A comparison question in Chat gets a complete, cited answer:** "difference between 16.2 and 24.4", "what changed from 22.4 to 24.4", "16.2 vs 24.4", "what's new since 23.1", "what was removed between 21.1 and 24.4", "Smart View changes between 22.4 and 24.4".
- **Complete:** every change stated in the release notes in range is in the list the answer is written from, not just the top 3 passages.
- **Each change counted once:** a notice repeated in later notes is merged. Deprecated-then-removed shows as one item ("deprecated in 24.1, removed in 25.2").
- **Every item is checkable:** it cites the release note and page it came from.
- **Order, for an upgrade reader:** (1) removed, (2) deprecated (still there, will go), (3) platform-support changes, (4) new and changed features by component.
- **Large ranges stay readable:** a summary by component, with the option to ask about one component in full.
- **Coverage is honest:** the answer says which releases in the range it covered, and names any with no release notes (26.3) or not yet processed.

## Non-goals

- Comparing guides (Installation, Upgrade, Administration). They describe how things work, not what changed.
- Fixed issues and known issues: hundreds of defect IDs per release, not useful for "what changed". They can be a later addition.
- Release notes of other components (Archive Center, Records Management, Enterprise Connect…). Only the Content Server ones are used, beside the platform notes. OpenText's online Compatibility Matrix is also out of scope.
- A separate "Compare versions" screen. Chat only for now; a From/To form can come later.
- Other products (Documentum).
- Answering comparisons with Ollama/gemma3:4b. Too slow and too weak for this much text on the laptop CPU; see Constraints.

## Anti-goals (a failure even if it technically works)

- An answer that *looks* complete but silently skipped releases, e.g. a release note not processed yet, or a failed extraction.
- Changes attributed to the wrong release, or a future deprecation presented as already removed.
- A change made up by the model and not in the release notes.
- Paid Claude calls triggered without the operator choosing to, e.g. on every upload, or repeated on every question when the work could be done once.
- Client-licensed release-note text committed to the public repository, e.g. in test fixtures or the change list as a file.

## Constraints

- **Claude API only for the model work** (the lead: "use claude API, don't use on-prem models"). This builds on `feature/claude-provider` (`src/rag/claude.py`, not merged yet). That branch is merged into `integration` first, or this work branches from it. No real-key run until the lead provides the API key.
- Project conventions (CLAUDE.md):
  - one uvicorn worker;
  - plain `def` endpoints;
  - services built on first use;
  - shared glue in `service.py`, not in scripts or endpoints;
  - the SDK only behind our own functions (`providers.py` / `claude.py`);
  - backend errors classified by `providers.unavailable_errors()` / `model_errors()`;
  - unit tests with fakes, integration tests against the Docker database.
- Version order comes from the master Version list (`tags.version_sort_key`, the `version` category's `sort_order`), never from string comparison.
- Release notes are read from the files ingestion reads (`DOCUMENTS_DIR/<product>/<version>/{release-notes,cs-release-notes}/*.pdf`, via `loaders.load_file`, which drops running headers and footers and keeps page numbers).
- The repository is public: no client document text in code, seeds or test fixtures. Tests use made-up release-note snippets.

## Approaches considered

| | Approach | Trade-off | Decision |
|---|---|---|---|
| **A** | **Change list prepared once.** Claude reads each release note once and stores every change as a row (version, component, kind, summary, page). A comparison question selects the rows in range; Claude writes the answer from them. | Complete and de-duplicated. Each question costs cents. Needs a one-time extraction (about $12–18 of Claude usage for 36 notes) and a re-run when a release note is added or changed. | **Chosen** |
| B | Wider search per question: search each release in range separately (e.g. 3 passages each) and give everything to the model. | No new table, but still incomplete (3 passages can't cover 6–10 pages) and poor at merging repeated notices. | Rejected: misses changes |
| C | Send the full change sections of every release in range with each question. | Complete with no preparation, but about 140k tokens per question (roughly $0.60–1 and a minute or more each time), repeating the same reading on every question. | Rejected: cost and time per question |

## Design (decided)

### 1. The change list (new table `release_changes`)

One row per change stated in a release note:

| Column | Meaning |
|---|---|
| `id` | primary key |
| `source` | the release note's `source` path (as on its chunks and `documents` row), e.g. `content-management/24.4/release-notes/…pdf` |
| `file_hash` | hash of the file the rows were extracted from (as ingestion computes it) |
| `extracted_with` | extraction fingerprint: Claude model + `EXTRACTION_VERSION` (prompt/schema version), like `index_fingerprint()` |
| `product`, `version` | from the file's folders |
| `kind` | `new` · `changed` · `deprecated` · `discontinued` |
| `component` | the component heading the change sits under in the notes, as written, e.g. "Smart View, Document Management, and Mobile" |
| `area` | one of a fixed list of areas, for grouping across releases whose component headings differ (see below) |
| `subject` | short name of the feature, e.g. "Navigation menu", "Tempo Box integration" |
| `summary` | one sentence in plain English, only what the notes say |
| `page` | page number in the PDF (as chunks store it) |
| `quote` | a short verbatim extract (≤ 300 chars), so a reader or reviewer can check the summary |
| `deprecated_in`, `removed_in` | for deprecation and discontinuation notices: versions the notice names ("deprecated as of 24.1, discontinued with 25.2" → 24.1 / 25.2), else empty |

**Areas** are a fixed list in code (first version, refined after the first real extraction):
- Smart View & user interface
- Document management
- Search
- Records management & compliance
- Workflow & business processes
- Archive Center & storage
- Microsoft 365 / Office / Teams / Outlook
- SAP
- Salesforce & other business applications
- Content Aviator & AI
- Government
- Administration & configuration
- Security & authentication
- REST API & development
- Installation, upgrade & deployment (incl. Docker/Kubernetes)
- Other

Claude assigns one area per row; anything that doesn't fit goes to "Other".

**Platform support** gets a second small table, `platform_support`: `source`, `file_hash`, `extracted_with`, `version`, `category` (operating system, database, application server, web server, Java, browser, mobile, Office, SAP, Kubernetes, virtualization…), `product_name`, `product_version`, `page`. One row per supported item in that document's support matrix.
- From 21.3 the matrix comes from the platform release note.
- Before that it comes from the Content Server release note.
- A Content Server note that covers several versions (16.2 → 16.2–16.7, 20 → 20.2–20.4) has one matrix, *as of its last update*. That matrix is used for every version it covers, and the answer's caveat says so ("16.2 platform list as of update 16.2.11").

The tables are created on first use like the tag tables (no migrations), with a prefix when the documents table isn't the default (tests).

### 2. Extraction (Claude, once per release note)

- **What is read:** each `release-notes` and `cs-release-notes` file in `DOCUMENTS_DIR` whose `(file_hash, extracted_with)` differs from its stored rows, or that has none. Files whose rows are current are skipped; rows of files no longer on disk are deleted. This mirrors `pipeline.ingest()`.
- **How:**
  - The whole release note is sent, page by page, with page markers (`=== page 12 ===`). Sending the whole note is more robust than finding the sections ourselves: heading names and numbers differ across the three formats, and some old notes put deprecations inside component lists.
  - Claude is asked to return JSON matching a schema (the rows above, plus the platform rows), using the API's structured output so the result always parses. It is told to extract only what the notes state: new features, changed behaviour, deprecations and discontinuations from any section of the note, plus the support-matrix entries, and nothing about fixed or known issues.
  - **Split by page range from the start.** A 60-page note with its support matrix would exceed the wrapper's 16,000-token non-streaming output limit (`claude.MAX_TOKENS`). So each note is sent in ranges of about 10–15 pages, with one page of overlap so a component heading isn't lost at a boundary. Rows from all ranges are combined, and exact duplicates from the overlap are removed. Using streaming with a larger output limit instead is the builder's choice, as long as one request's output can't be cut off. A cut-off (`ClaudeIncomplete`) fails that file and keeps its previous rows. *(Builder check.)*
  - **Two kinds of source per version (16.0–21.2):** the platform `release-notes` file and the Content Server release note. Both are extracted, for change rows *and* platform rows, because the Content Server notes are where the detailed 16.x/20.x changes are. *(Our call.)*
    - **Doc type** `cs-release-notes` ("Content Server release notes", a new value in the master Document type list). Folder = the first version it covers: `content-management/16.0/…`, `16.2/…`, `20.2/…`, `21.1/…`, `21.2/…`.
    - **Each change row's version comes from the update its section names** ("Changes – 16.2.7" → 16.6, "Changes – 20.3" → 20.3), through a fixed update-to-version table in code: 16.2.0–16.2.3 → 16.2; 16.2.4–16.2.5 → 16.4; 16.2.6–16.2.9 → 16.6; 16.2.10–16.2.11 → 16.7; 16.0.x → 16.0; 20.x / 21.x → themselves. Rows whose update can't be determined are dropped and counted.
    - Coverage counts a version as covered when at least one of its sources has rows.
    - Ordinary Chat also searches these files (they're indexed like any document). That's a bonus for one-version questions, not part of this design.
- **Validation before storing:**
  - every row's page exists in that file;
  - its `quote`, with whitespace normalised, appears on that page (rows failing this are dropped and counted, not stored);
  - `kind` and `area` are known values;
  - versions in `deprecated_in` / `removed_in` are in the master Version list (otherwise empty).
- **Storing:** a file's old rows are replaced in one transaction, so a failed run leaves the previous rows in place.
- **Run by a person, never automatically** (decided 2026-11-23: "approved with the button"). Uploads and ingestion never trigger it. There are two ways to start it, both calling the same service function:
  - **The "Prepare" button** on the Documents screen, for day-to-day use such as a new quarterly release note. See section 5.
  - **The command-line script** `scripts/extract_changes.py`, for the first bulk run of all 36 notes and for re-runs.
    - Without `--yes` it lists the files to process, estimates the tokens and cost, and stops.
    - With `--yes` it runs and prints, per file, rows stored, rows dropped by validation, and the API usage.
- **Model:** `claude-opus-5-5` by default for extraction. It's a one-time job where accuracy matters most, and Sonnet 5.5 can be set instead via a setting (e.g. `EXTRACTION_MODEL`). The builder may use the Message Batches API (half price, results within hours) if the SDK wrapper allows it cleanly.
- **Cost (estimate, to confirm on the first real file):** about 800k input tokens and 300–500k output tokens (including thinking) for all 36 notes (31 platform + 5 Content Server). That is roughly $12–18 once on Opus 5.5, and about half that on Sonnet 5.5 or with batches. **Measured 2026-12-01:** the 24.4 notes alone took 64,954 input and 30,980 output tokens ($0.88), about twice the estimate, and `estimate_cost()` is now calibrated on that run: about $23 for all 36 notes (2026-12-08: $21.78 estimated for the 35 still to prepare, plus the $0.88 spent; most older notes are short).

### 3. Recognising a comparison question

- **Deterministic:** the question mentions two known versions (codes from the master Version list, as whole tokens: "16.2" but not "116.25") with comparison wording ("between X and Y", "X to Y", "from X to Y", "X vs Y", "X and Y differ", "upgrade from X to Y"), or one version with "since X" / "after X" (to = the latest version in the list).
  - Order is fixed by the master list ("24.4 vs 16.2" = from 16.2 to 24.4).
  - Same version twice → not a comparison.
  - A version not in the list → not a comparison (normal Chat).
- **Not a comparison:** a single version, or no version. Normal Chat, unchanged.
- **Optional topic:** the rest of the question ("Smart View changes between…", "what was removed between…") goes to the answer step, which focuses on it. A question asking only for removals or only for new features gets only those sections.
- Chat's existing filters: a comparison ignores the Version and Document type filters (it always uses release notes across the range) and honours Product. The answer's scope line says so.

### 4. Answering

1. **Range:** versions `from < v ≤ to` in master-list order, product = the question's product filter or `content-management`.
2. **Coverage check:** for each version in range, whether a release note exists in the library and whether it has change rows.
   - Missing notes (e.g. 26.3) and never-processed ones are listed in the answer's opening line ("Covers 22 releases after 16.2 up to 24.4; not processed yet: 20.3").
   - If none in range have rows → a fixed reply saying so (no model call).
   - **Stale rows are still used.** Rows are stale when the file changed since extraction, or `extracted_with` differs after a model or `EXTRACTION_VERSION` change. A settings change must not make every comparison report "no coverage". The coverage line adds "re-extraction pending: 24.4", and the extraction script's preview lists those files.
   - So `area` tweaks that don't need Claude are applied in code to stored rows, not by bumping `EXTRACTION_VERSION`.
   - *(Builder-check answer; our call.)*
3. **Rows: each row counts toward its *effective version*.**
   - For a `discontinued` row, that's `removed_in` if set. For a `deprecated` row, it's `deprecated_in` if set. Otherwise, and for every `new`/`changed` row, it's the `version` of the note the row is in.
   - A row is selected when its effective version is in range (`from < v ≤ to`), **whichever note it was found in**: earlier than, inside or later than the range.
   - So the 24.4 note repeating "Tempo Box ended with 22.4" is *not* part of 23.4 → 24.4, and a 25.1 note saying "removed in 24.2" *is* part of 16.2 → 24.4.
   - A `deprecated`/`discontinued` row whose effective version is ≤ `to` but whose `removed_in` is after `to` is shown as "deprecated: will be removed in 25.2" (a warning for the upgrade reader), not as removed.
   - *(Builder-check answer; our call.)*
4. **Merge repeated notices only (deterministic first):**
   - merging applies **only to `deprecated`/`discontinued` rows**, i.e. a notice repeated across releases;
   - notices with the same normalised `subject` become one item that keeps every citation;
   - a subject both deprecated and removed in range becomes one "removed" item with both versions;
   - **`new`/`changed` rows are merged only within one version.** The same normalised subject in the same version, typically once in the platform note and once in the Content Server note, is one change; the merged item keeps both citations. Across versions they're never merged: the same subject in different releases ("Content Aviator") is usually a different change each time, so each stays its own item under its release;
   - remaining near-duplicate notices (differently worded subjects) are left to the answer step, which is told to merge notices that are clearly the same.
   - *(Builder-check answer; our call.)*
5. **Platform support.** Expect it to be useful but rough. Plain-text product names from different releases differ ("Windows Server 2019" vs "Microsoft Windows Server 2019 Datacenter"), so:
   - extraction is told to write canonical names per category (e.g. "Windows Server 2019", "SQL Server 2022", "Oracle Database 19c", "PostgreSQL 16", "Tomcat 10.1"), with editions in a separate field that the comparison ignores;
   - every platform row's page must exist, as for change rows;
   - the section carries a one-line caveat ("from the release notes' support matrices; check OpenText's Compatibility Matrix before upgrading");
   - a fully normalised per-category schema is out of scope.

   *(Builder-check answer; our call.)* The comparison method, when both ends have matrices (from 21.3 onwards):
   - set difference of `platform_support` rows between `from` and `to`, by category: "no longer supported" (in `from`, not in `to`) and "newly supported" (in `to`, not in `from`).
   - Every version 16.0–26.4 has a matrix: from the platform notes from 21.3 on, and from the Content Server notes before that.
   - When a version has none (a source not loaded or not extracted yet), the section says so and lists only what the other end supports in the categories an upgrade most depends on (OS, database, application server, Java).
   - Platform changes stated as sentences ("beginning with 20.4, SQL Server 2014 is no longer available") are also extracted as `discontinued` change rows, so they appear in the removed section with their exact version even when a matrix is "as of" a later update.
6. **Writing the answer (Claude):**
   - The prompt gets the question, the range and coverage line, and the merged items grouped by section and area. Each item is numbered so it can be cited `[n]` like today's passages.
   - Instructions:
     - use only the items given;
     - order: removed → deprecated → platform → new/changed by area;
     - for each area of new features, a one-line summary plus the most significant items;
     - say how many items each area has;
     - end with a line inviting a follow-up on one area ("Ask e.g. 'Smart View changes between 16.2 and 24.4' for the full list").
   - With a topic, only matching items in full.
   - Size: one range of 16.2 → 24.4 is expected to be several hundred items, about 30–60k tokens of input. That's fine for one request: roughly $0.20–0.40 per comparison question on Opus 5.5, less on Sonnet 5.5.
   - The answering model is `LLM_MODEL`.
7. **Sources:** the numbered items become the response's `sources` (number, `source`, `version`, `page`, `excerpt` = the item's quote). `distance` has no meaning here and becomes optional (`null`) in `ChatSource`, and the frontend shows nothing for it. Only items the answer cites are listed, renumbered in order of first citation, reusing `citations.py`'s tidying.
8. **With `LLM_PROVIDER=ollama`:** no model call. The answer is the merged items rendered as a plain grouped list (headings, one line per item with its citation). That's still complete and correct, just not summarised.

### 5. API, question log, frontend

- `POST /chat` is unchanged on the request side. The response gains an optional `comparison` object (`from`, `to`, `versions_covered`, `versions_missing`), so the frontend can show "Compared 16.2 → 24.4 (22 releases)" in the answer's scope line.
- The question log records `comparison` too, plus the number of items given and cited.
- Frontend:
  - the scope line;
  - sources without distance;
  - answers can be long, so the existing answer view must handle headings and lists. The builder checks the current Markdown rendering.
  - No new screen.
- `GET /health` doesn't change. Missing extraction shows as the coverage line, not as a service problem.

**The "Prepare for comparison" button** (decided 2026-11-23):
- **Status (open to everyone):** `GET /comparison/status` returns the release-notes files that need preparing (never prepared, changed since, or prepared with older settings), with an estimated cost, plus the last preparation job's result.
- **Run (admin):** `POST /comparison/prepare`.
  - Needs the header `X-Admin-Key` = `ADMIN_KEY`, exactly as the Tags admin endpoints do: an empty setting gives 403, a wrong or missing key gives 401.
  - It starts a background job for the pending files only and returns 202 with a job id; `GET /comparison/prepare/{job_id}` reports `running`, `succeeded` + per-file report, or `failed` + error.
  - It returns 409 if a preparation job is already running, and 503 if Claude isn't configured (`LLM_PROVIDER`/key).
  - Like ingestion jobs, it lives in memory with one job at a time (one uvicorn worker).
  - It doesn't run alongside an ingestion job: 409 if one is running, so the files don't change mid-read.
- **Documents screen:** when anything is pending, a banner shows e.g. *"1 release note not prepared for comparison (26.5) · Prepare · about $0.50"*.
  - **Prepare** asks for the admin key once per tab, reusing the Tags screen's session-only storage.
  - While the job runs, the banner shows progress (file n of m), then the result: changes found, rows dropped, failures.
  - With nothing pending, no banner.

### 6. Testing and acceptance

- **Unit tests (fakes, no API key):**
  - range selection and master-list order (incl. 16.7 → 20.2, "24.4 vs 16.2", "since");
  - question recognition (positives and negatives: "16.2", "116.2", "16.2.4", one version, same version twice);
  - merging repeats (Tempo Box-style repeated notices; deprecated 24.1 / removed 25.2 inside and outside the range);
  - extraction validation (bad page, quote not on page, unknown area);
  - replace-on-rerun and skip-when-current;
  - platform set difference;
  - coverage line;
  - the Ollama plain rendering;
  - the response shape.
  - All with made-up release-note text.
- **Integration tests:** the new tables against the Docker database, as the tag tables are tested.
- **Acceptance with the real API (once the key arrives):**
  1. Load the 31 release notes into the library.
  2. Run the extraction, and record cost and time.
  3. **Spot-check precision:** 40 random rows (across the three formats) against their pages. Target: no invented changes, ≥ 95 % with correct version, kind and page.
  4. **Spot-check recall:** for 3 releases (16.4, 21.3, 24.4), count the change items by hand and compare. Target ≥ 90 %.
     **Platform check:** for 21.3 → 24.4, compare the "no longer supported / newly supported" database and operating-system lists by hand with the two matrices. Report any naming noise rather than hiding it.
  5. **A set of 10 comparison questions with hand-checked expectations** (e.g. 16.2 → 24.4, 22.4 → 24.4, removals 21.1 → 24.4, Smart View 22.4 → 24.4, "since 25.1", "24.4 vs 23.4", a range including 26.3). Each answer is checked for: right range, coverage line, no item from outside the range, known removals present, citations open the right page.

## Left to the builder

- Module names and placement. Suggestion: `src/rag/comparison/` with `extract.py`, `store.py`, `question.py` and `answer.py`; glue in `service.py`; the script in `scripts/`.
- The exact JSON schema and prompts, the subject normalisation, and how near-duplicates are presented to the model.
- Whether structured output goes through the LangChain wrapper or a separate function in `claude.py` (keeping the SDK inside `claude.py`/`providers.py`).
- Batch API or plain requests for the extraction.
- The page-range size and overlap for extraction, or streaming with a larger output limit instead.
- Adding `cs-release-notes` ("Content Server release notes") to the Document type list: in `tags.SEED_VALUES` for new databases, and through the Tags screen (or a one-off script) for existing ones, since seeding only runs on empty tables.
- Docs: CLAUDE.md, `.env.example` (`EXTRACTION_MODEL`), `docs/under-the-hood.md`, the run guide.

## Calls made without the lead (to confirm with them later)

- "Difference between X and Y" = every change in releases after X up to and including Y. (Agreed with the developer 2026-11-23.)
- The answer is ordered for someone upgrading: removed, deprecated, platform, then new features.
- Release notes only (the platform notes, plus the Content Server notes for 16.0–21.2). Fixed and known issues are excluded.
- The Content Server notes are used for change rows as well as platform rows; their per-update sections are mapped to our versions (EP5 → 16.6).
- Chat only, no separate Compare screen.
- The extraction is started by a person with a cost preview, never automatically on upload. It runs from a "Prepare" button on the Documents screen (admin key) and from a script for bulk runs. The button was approved by the developer on 2026-11-23.
- With Ollama, comparisons return the plain list without a summary.
- Back-referencing notices count toward the version they name; repeated deprecation/removal notices are merged across releases, new/changed items only within one version; stale extractions are still used and flagged; platform support is "useful but rough" with a caveat (all from the builder check).

## Open questions

None left. Platform support before 21.3 was resolved on 2026-11-23 by downloading the 5 Content Server release notes (see "What the documents look like").
