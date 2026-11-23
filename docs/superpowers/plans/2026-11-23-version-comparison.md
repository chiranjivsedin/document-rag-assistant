# Version Comparison Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Chat answers "difference between 16.2 and 24.4" with a complete, cited list of the changes in every release after 16.2 up to and including 24.4. The list is built once from the release notes by Claude, and a "Prepare" button keeps it up to date.

**Architecture:**
- A new package `src/rag/comparison/` holds the change list. Claude extracts it from each release note in page batches into two PostgreSQL tables, `release_changes` and `platform_support`.
- A comparison question is recognised deterministically. Rows in range are selected and merged in Python, and Claude (or, with Ollama, a plain renderer) writes the answer from numbered items.
- Extraction runs from a script or an admin-protected background job behind a banner on the Documents screen.

**Tech Stack:**
- Python 3.14, FastAPI, psycopg 3, LangChain core, and the official `anthropic` SDK through `src/rag/claude.py`;
- React + TypeScript (Vite, Vitest);
- pytest (unit with fakes, integration against Docker PostgreSQL on 127.0.0.1:5433).

**Spec:** `docs/superpowers/specs/2026-11-23-version-comparison-design.md`. Read it first; this plan argues from it.

## Global Constraints

- **Branch:** create `feature/version-comparison` from `feature/claude-provider` (it holds `src/rag/claude.py`, not yet merged into `integration`), then merge `docs/version-comparison-design` into it. Do not merge anything into `integration` or `main`, and do not push. The developer decides that.
- **Project conventions (CLAUDE.md):**
  - plain `def` endpoints; services built on first use; one uvicorn worker;
  - shared glue in `src/rag/service.py`;
  - the Anthropic SDK imported only in `src/rag/claude.py` and `src/rag/providers.py`;
  - backend errors classified via `providers.unavailable_errors()` / `model_errors()`;
  - always `127.0.0.1`, never `localhost`.
- **Range rule:** "between X and Y" means versions `v` with `X < v ≤ Y` in master Version-list order (`rag.dms.tags.version_sort_key`), never string order.
- **Kinds:** `new`, `changed`, `deprecated`, `discontinued`. **Answer order:** removed → deprecated → platform support → new/changed by area.
- **Areas** (exact list, in this order):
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
  - Installation, upgrade & deployment
  - Other
- **Update → version table** (Content Server notes):
  - 16.0.x → 16.0
  - 16.2.0–16.2.3 → 16.2
  - 16.2.4–16.2.5 → 16.4
  - 16.2.6–16.2.9 → 16.6
  - 16.2.10–16.2.11 → 16.7
  - 20.x / 21.x → themselves
- **Content Server notes covering several versions:** folder `16.2` covers 16.2, 16.4, 16.6, 16.7; folder `20.2` covers 20.2, 20.3, 20.4; any other folder covers only itself.
- **New document type:** `cs-release-notes`, label "Content Server release notes".
- **Extraction model:** setting `EXTRACTION_MODEL`, default `claude-opus-5-5`. Prices per million tokens (input/output) for the estimate: `claude-opus-5-5` 4/20, `claude-sonnet-5-5` 2/10. Estimated output = 0.5 × estimated input; input tokens ≈ characters / 4.
- **Validation:** a change row's `quote` is at most 300 characters, and with whitespace collapsed it must appear on its `page`; otherwise the row is dropped and counted. Page batches are 12 pages with 1 page of overlap.
- **Extraction is never triggered by upload or ingestion.** It starts only from `scripts/extract_changes.py --yes` or `POST /comparison/prepare` (header `X-Admin-Key`; empty `ADMIN_KEY` → 403, wrong/missing → 401, prepare already running → 409, ingestion running → 409, Claude not configured → 503).
- **No client document text in the repository:** test fixtures use made-up release-note snippets only.
- **Commits** end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A question naming a version that is not in the master list** ("16.3 vs 24.4") must fall back to normal Chat, not produce an empty comparison. Pinned in Task 5 (`test_unknown_version_is_not_a_comparison`).
2. **A range where no release note is prepared yet** must give the fixed "not prepared yet" reply without calling the model, not "I don't know". Pinned in Task 7 (`test_nothing_prepared_gives_fixed_reply_without_model`).
3. **Claude cutting off one page batch** (`ClaudeIncomplete`) must fail that file only and keep its previous rows; other files still succeed. Pinned in Task 3 (`test_cut_off_batch_fails_file_and_keeps_old_rows`).
4. **Two people clicking Prepare at once**, or Prepare during indexing, must give 409, never two concurrent extractions. Pinned in Task 9 (`test_prepare_twice_gives_409`, `test_prepare_during_ingest_gives_409`).
5. **Existing one-version answers must look the same as today** after the answer view learns headings and lists: no blank lines, citations still clickable. Pinned in Task 10 (`renders a plain one-paragraph answer unchanged`).

---

### Task 1: Comparison model: rules without I/O

**Files:**
- Create: `src/rag/comparison/__init__.py` (empty), `src/rag/comparison/model.py`
- Test: `tests/unit/test_comparison_model.py`

**Interfaces:**
- Produces (all in `rag.comparison.model`):
  - `KINDS = ("new", "changed", "deprecated", "discontinued")`, `AREAS: tuple[str, ...]` (Global Constraints list), `EXTRACTION_VERSION = 1`
  - `@dataclass(frozen=True) class ChangeRow: source: str; product: str; version: str; kind: str; component: str; area: str; subject: str; summary: str; page: int; quote: str; deprecated_in: str | None; removed_in: str | None`
  - `@dataclass(frozen=True) class PlatformRow: source: str; product: str; version: str; category: str; product_name: str; product_version: str; edition: str; page: int`
  - `def version_for_update(update: str) -> str | None`: Content Server update label → master version (table above); `None` when unknown
  - `def covered_versions(folder_version: str, doc_type: str) -> list[str]`: the versions a file covers (Global Constraints)
  - `def normalise_subject(subject: str) -> str`
  - `def classify(row: ChangeRow, low: str, high: str) -> tuple[str, str | None] | None`: returns `(status, will_be_removed_in)` with status in `"removed" | "deprecated" | "new" | "changed"`, or `None` when the row is not part of the range
  - `def extraction_fingerprint(model: str) -> str` → `f"{model};extract=v{EXTRACTION_VERSION}"`

- [ ] **Step 1: Create the branch**

```bash
git switch feature/claude-provider && git switch -c feature/version-comparison && git merge --no-edit docs/version-comparison-design
```

Expected: the branch contains both `src/rag/claude.py` and the spec.

- [ ] **Step 2: Write the failing tests**

```python
from rag.comparison.model import ChangeRow, classify, covered_versions, normalise_subject, version_for_update

def row(kind, version, deprecated_in=None, removed_in=None, subject="Tempo Box integration"):
    return ChangeRow("p/x.pdf", "content-management", version, kind, "C", "Other", subject, "s", 1, "q",
                     deprecated_in, removed_in)

def test_update_labels_map_to_master_versions():
    assert [version_for_update(u) for u in ("16.0.7", "16.2.0", "16.2.3", "16.2.4", "16.2.5", "16.2.6", "16.2.9",
                                            "16.2.10", "16.2.11", "20.3", "21.2", "16.2.12", "banana")] == \
        ["16.0", "16.2", "16.2", "16.4", "16.4", "16.6", "16.6", "16.7", "16.7", "20.3", "21.2", None, None]

def test_covered_versions():
    assert covered_versions("16.2", "cs-release-notes") == ["16.2", "16.4", "16.6", "16.7"]
    assert covered_versions("20.2", "cs-release-notes") == ["20.2", "20.3", "20.4"]
    assert covered_versions("21.1", "cs-release-notes") == ["21.1"]
    assert covered_versions("16.2", "release-notes") == ["16.2"]

def test_new_rows_count_toward_their_note():
    assert classify(row("new", "24.4"), "16.2", "24.4") == ("new", None)
    assert classify(row("new", "16.2"), "16.2", "24.4") is None  # 16.2's own changes are excluded

def test_back_referencing_notice_counts_toward_the_version_it_names():
    repeated = row("discontinued", "24.4", removed_in="22.4")  # the 24.4 note repeats "ended with 22.4"
    assert classify(repeated, "23.4", "24.4") is None
    assert classify(repeated, "16.2", "24.4") == ("removed", None)
    later_note = row("discontinued", "25.1", removed_in="24.2")
    assert classify(later_note, "16.2", "24.4") == ("removed", None)

def test_deprecated_with_removal_after_the_range_is_a_warning():
    notice = row("deprecated", "24.4", deprecated_in="24.1", removed_in="25.2")
    assert classify(notice, "16.2", "24.4") == ("deprecated", "25.2")
    assert classify(notice, "16.2", "25.2") == ("removed", None)
    announced = row("discontinued", "24.4", removed_in="25.2")  # announced in range, takes effect later
    assert classify(announced, "16.2", "24.4") == ("deprecated", "25.2")

def test_normalise_subject():
    assert normalise_subject("  The Tempo-Box Integration. ") == normalise_subject("tempo box integration")
```

- [ ] **Step 3: Run the tests to make sure they fail**

Run: `.venv/Scripts/python.exe -m pytest tests/unit/test_comparison_model.py -q -p no:warnings`
Expected: FAIL (`ModuleNotFoundError: rag.comparison`)

- [ ] **Step 4: Implement `rag/comparison/model.py`**

`classify` rules (from the spec, section 4.3). Compare versions with `version_sort_key`:
- `new`/`changed`: `(kind, None)` if `low < version ≤ high`.
- Otherwise, set `removal = removed_in or (version if kind == "discontinued" else None)` and `deprecation = deprecated_in or (version if kind == "deprecated" else None)`, then:
  - if `removal` is in range → `("removed", None)`;
  - elif `deprecation` is in range → `("deprecated", removal if removal and removal > high else None)`;
  - elif `removal > high` and `low < version ≤ high` → `("deprecated", removal)`;
  - else `None`.

`normalise_subject`: lowercase, replace non-alphanumerics with spaces, drop a leading "the", collapse spaces.

- [ ] **Step 5: Run the tests to make sure they pass**

Run: `.venv/Scripts/python.exe -m pytest tests/unit/test_comparison_model.py -q -p no:warnings`
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add src/rag/comparison tests/unit/test_comparison_model.py
git commit -m "feat(comparison): change rows, update-to-version table and range classification"
```

---

### Task 2: Change store (PostgreSQL)

**Files:**
- Create: `src/rag/comparison/store.py`
- Test: `tests/integration/test_comparison_store_live.py` (tables prefixed `it_cmp_`, dropped before and after, as in `test_tags_live.py`)

**Interfaces:**
- Consumes: `ChangeRow`, `PlatformRow` (Task 1); `rag.database.connect`.
- Produces: `class ChangeStore(database_url: str, prefix: str = "")` with:
  - `create_tables() -> None`: `{prefix}release_changes` and `{prefix}platform_support`, columns as in the spec section 1 plus `file_hash`, `extracted_with`; indexes on `(product, version)` and `source`; idempotent
  - `prepared_files() -> dict[str, tuple[str, str]]`: source → (file_hash, extracted_with), over both tables
  - `replace_file(source: str, file_hash: str, extracted_with: str, changes: list[ChangeRow], platforms: list[PlatformRow]) -> None`: one transaction: delete the source's rows in both tables, insert the new ones. A file with zero changes and zero platforms still records itself; use a third small table `{prefix}prepared_files(source PK, file_hash, extracted_with, prepared_at)` so `prepared_files()` sees it
  - `delete_file(source: str) -> None`
  - `changes(product: str) -> list[ChangeRow]`: all rows of a product (the range is applied in Python; a few thousand rows at most)
  - `platforms(product: str, version: str) -> list[PlatformRow]`
  - `prepared_versions(product: str) -> set[str]`: versions with at least one change or platform row

- [ ] **Step 1: Write the failing integration tests**: `test_replace_file_swaps_rows_atomically`, `test_prepared_files_includes_files_without_rows`, `test_delete_file_removes_everything`, `test_changes_and_platforms_by_product_and_version`, `test_create_tables_is_idempotent`. Each asserts round-tripped dataclasses equal the inserted ones.
- [ ] **Step 2: Run to make sure they fail.** Run: `.venv/Scripts/python.exe -m pytest -m integration tests/integration/test_comparison_store_live.py -q -p no:warnings` (Docker DB up). Expected: FAIL, module missing.
- [ ] **Step 3: Implement `ChangeStore`** with `psycopg.sql.Identifier` for every table name; check `f"{prefix}release_changes".isidentifier()` in `__init__` as `TagRepository` does.
- [ ] **Step 4: Run to make sure they pass.** Same command. Expected: all pass.
- [ ] **Step 5: Commit**: `feat(comparison): store for extracted changes and platform support`

---

### Task 3: Extraction: Claude JSON calls, batches, validation, runs

**Files:**
- Modify: `src/rag/claude.py` (add `ClaudeJsonExtractor`), `src/rag/providers.py` (add `get_extractor`), `src/rag/config.py` (add `extraction_model`)
- Create: `src/rag/comparison/extract.py`
- Test: `tests/unit/test_comparison_extract.py`, additions to `tests/unit/test_claude.py`, `tests/unit/test_config.py`, `tests/unit/test_providers.py`

**Interfaces:**
- Consumes: Task 1 model, Task 2 `ChangeStore`; `rag.ingestion.loaders.iter_files`, `file_metadata`, `load_file` (pages with `metadata["page"]`).
- Produces:
  - `rag.claude.ClaudeJsonExtractor(client, model: str, effort: str)` with `.extract(system: str, user: str, schema: dict) -> dict`.
    - It sends `output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}}`, `max_tokens=MAX_TOKENS`, and the fallback beta as `ClaudeChatModel` does.
    - It parses the first text block with `json.loads`, and raises `ClaudeIncomplete` on `refusal` / `max_tokens`.
  - `rag.providers.get_extractor(settings) -> Extractor`: raises `ValueError("Preparing comparisons needs LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY")` otherwise.
  - `Settings.extraction_model: str = "claude-opus-5-5"`: env `EXTRACTION_MODEL`, must start with `claude-`.
  - `rag.comparison.extract`:
    - `class Extractor(Protocol): def extract(self, system: str, user: str, schema: dict) -> dict`
    - `SCHEMA: dict`: `{"changes": [{kind, component, area, subject, summary, page, quote, update, deprecated_in, removed_in}], "platforms": [{category, product_name, product_version, edition, page}]}`. All fields are required strings except `page` (integer), use `""` for none, and `additionalProperties: false`.
    - `SYSTEM_PROMPT: str`
    - `@dataclass class PendingFile: source: str; path: Path; product: str; version: str; doc_type: str; reason: str  # "new" | "changed" | "settings"; chars: int`
    - `def pending_files(documents_dir: Path, store: ChangeStore, extracted_with: str) -> list[PendingFile]`: release-notes and cs-release-notes files only
    - `def stale_sources(documents_dir: Path, store: ChangeStore) -> list[str]`: prepared sources no longer on disk
    - `def estimate_cost(chars: int, model: str) -> float`: Global Constraints formula
    - `def page_batches(pages: list[tuple[int, str]], size: int = 12, overlap: int = 1) -> list[list[tuple[int, str]]]`
    - `@dataclass class FileResult: source: str; changes: int; platforms: int; dropped: int; error: str | None`
    - `def parse_batch(data: dict, file: PendingFile, pages: dict[int, str], known_versions: set[str]) -> tuple[list[ChangeRow], list[PlatformRow], int]`: validation per the spec; for `cs-release-notes` the row's version is `version_for_update(update)` (dropped if `None`); platform rows are repeated for each `covered_versions(...)`
    - `def prepare_file(file: PendingFile, documents_dir: Path, store: ChangeStore, extractor: Extractor, extracted_with: str, known_versions: set[str]) -> FileResult`: batches → parse → remove exact duplicates (from the overlap page) → `store.replace_file(...)`. Any exception leaves the old rows and returns `error`.
    - `def prepare(documents_dir: Path, store: ChangeStore, extractor: Extractor, extracted_with: str, known_versions: set[str], progress: Callable[[int, int], None] | None = None) -> list[FileResult]`: pending files in version order, then `store.delete_file` for each stale source

- [ ] **Step 1: Write the failing tests** (fake extractor returning canned dicts; made-up page texts):
  - `test_claude_json_extractor_sends_schema_and_parses_json` (test_claude.py, FakeClient as existing tests)
  - `test_claude_json_extractor_raises_on_max_tokens`
  - `test_get_extractor_needs_anthropic` (test_providers.py)
  - `test_extraction_model_setting_and_validation` (test_config.py: default `claude-opus-5-5`; `EXTRACTION_MODEL=gemma3:4b` → `ValueError` matching `EXTRACTION_MODEL`)
  - `test_page_batches_overlap_one_page`: 25 pages → batches starting at pages 1, 12, 23, each ≤ 12 pages
  - `test_rows_with_missing_page_or_quote_are_dropped_and_counted`
  - `test_quote_matches_with_whitespace_collapsed`
  - `test_unknown_area_or_kind_is_dropped`
  - `test_unknown_deprecated_in_becomes_none`
  - `test_cs_note_rows_take_their_version_from_the_update`: update "16.2.7" in folder 16.2 → version 16.6; update "" → dropped
  - `test_cs_note_platform_rows_cover_every_version_of_the_line`
  - `test_pending_files_reasons`: new / changed hash / settings fingerprint; guides ignored
  - `test_prepare_replaces_rows_and_skips_current_files`
  - `test_cut_off_batch_fails_file_and_keeps_old_rows` (Review Focus 3)
  - `test_prepare_deletes_rows_of_removed_files`
  - `test_estimate_cost`: `estimate_cost(115_000, "claude-opus-5-5") == pytest.approx(0.40, abs=0.01)  # 28,750 in × $4/M + 14,375 out × $20/M`

  Use a fake in-memory `ChangeStore` stand-in with the Task 2 method names.
- [ ] **Step 2: Run to make sure they fail.** Run: `.venv/Scripts/python.exe -m pytest tests/unit/test_comparison_extract.py tests/unit/test_claude.py tests/unit/test_config.py tests/unit/test_providers.py -q -p no:warnings`. Expected: new tests FAIL.
- [ ] **Step 3: Implement.** The system prompt must say:
  - extract only what the notes state: new features, changed behaviour, deprecations and discontinuations from any section, plus every support-matrix entry; no fixed or known issues;
  - `page` is the number from the nearest preceding `=== page N ===` marker;
  - `quote` is verbatim, ≤ 300 characters;
  - `area` comes from the list (inline `AREAS`);
  - platform `product_name` is canonical ("Windows Server 2019", "SQL Server 2022", "Oracle Database 19c", "PostgreSQL 16", "Tomcat 10.1"), with editions in `edition`;
  - for Content Server notes, `update` is the update the section names ("Changes – 16.2.7" → "16.2.7").

  The user message is the file's version, doc type and the batch's pages, each prefixed `=== page N ===`.
- [ ] **Step 4: Run to make sure they pass.** Same command. Expected: all pass.
- [ ] **Step 5: Commit**: `feat(comparison): extract changes and platform support from release notes with Claude`

---

### Task 4: Extraction script and the new document type

**Files:**
- Create: `scripts/extract_changes.py`
- Modify: `src/rag/dms/tags.py` (`SEED_VALUES["doc_type"]` gains `("cs-release-notes", "Content Server release notes")`), `src/rag/service.py` (add `build_change_store`, `prepare_changes`), `tests/unit/test_tags.py`, `tests/unit/test_tags_api.py`, `tests/integration/test_tags_live.py` (doc-type counts 4 → 5)
- Test: `tests/unit/test_service.py` (additions)

**Interfaces:**
- Consumes: Task 3 `prepare`, `pending_files`, `estimate_cost`, `get_extractor`; Task 2 `ChangeStore`.
- Produces in `rag.service`:
  - `def build_change_store(settings: Settings) -> ChangeStore`: `ChangeStore(settings.database_url)` + `create_tables()`
  - `def known_versions(tags: TagLists) -> list[str]`: the version category's codes in sort order (extend the `TagLists` Protocol with `categories()`)
  - `def prepare_changes(settings: Settings, store: ChangeStore, extractor: Extractor, versions: list[str], progress=None) -> list[FileResult]`

- [ ] **Step 1: Write the failing tests**:
  - `test_known_versions_in_master_order` (fake tags with 16.10 and 16.9 → `["16.9", "16.10"]`)
  - `test_prepare_changes_uses_documents_dir_and_fingerprint`
  - seed-count updates in the tag tests (`cs-release-notes` present, 5 doc types)
- [ ] **Step 2: Run to make sure they fail.** Run: `.venv/Scripts/python.exe -m pytest tests/unit -q -p no:warnings`. Expected: the new and changed tests FAIL.
- [ ] **Step 3: Implement the service functions and the seed value.** The script (no test; it's thin glue like `scripts/ingest.py`):
  - runs `check_services(settings, need_chat_model=False)`;
  - prints one line per pending file: `source · reason · ~$cost`, plus the total;
  - without `--yes`, stops there;
  - with `--yes`, it runs `prepare_changes` and prints, per file: changes, platforms, dropped, error.
- [ ] **Step 4: Run the whole unit suite.** Run: `.venv/Scripts/python.exe -m pytest -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit**: `feat(comparison): extract_changes script with cost preview; Content Server release notes document type`

---

### Task 5: Recognising a comparison question

**Files:**
- Create: `src/rag/comparison/question.py`
- Test: `tests/unit/test_comparison_question.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class ComparisonQuery: low: str; high: str; topic: str; only: str | None  # "removed" | "new" | None`
  - `def parse_comparison(question: str, versions: list[str]) -> ComparisonQuery | None`. `versions` are the master codes in order. `topic` is the question with the version phrase removed (for the prompt). `only` is set by words like "removed / discontinued / dropped" → `"removed"` and "new features / what's new" → `"new"`.

- [ ] **Step 1: Write the failing tests** with `VERSIONS = ["16.0", "16.2", "16.4", "20.2", "23.1", "24.4", "25.1", "26.4"]`:
  - positives:
    - `"difference between 16.2 and 24.4"` → ("16.2", "24.4")
    - `"what changed from 16.2 to 24.4?"` → ("16.2", "24.4")
    - `"24.4 vs 16.2"` → ("16.2", "24.4")
    - `"upgrade from 16.2 to 24.4"` → ("16.2", "24.4")
    - `"what's new since 23.1"` → ("23.1", "26.4")
    - `"Smart View changes between 23.1 and 24.4"` → topic contains "Smart View"
    - `"what was removed between 16.2 and 24.4"` → `only == "removed"`
  - negatives returning `None`:
    - `"what is new in 24.4"`
    - `"16.2"`
    - `"compare 116.2 and 24.4"`
    - `"difference between 16.2.4 and 24.4"`
    - `"difference between 24.4 and 24.4"`
    - `test_unknown_version_is_not_a_comparison`: `"16.3 vs 24.4"` (Review Focus 1)
- [ ] **Step 2: Run to make sure they fail.** Run: `.venv/Scripts/python.exe -m pytest tests/unit/test_comparison_question.py -q -p no:warnings`. Expected: FAIL.
- [ ] **Step 3: Implement.** Versions match as whole tokens: `(?<![\d.])16\.2(?![\d.]|\.\d)`. A trailing sentence period such as "24.4." still matches.
- [ ] **Step 4: Run to make sure they pass.**
- [ ] **Step 5: Commit**: `feat(comparison): recognise version comparison questions`

---

### Task 6: Selecting and merging items; platform difference

**Files:**
- Create: `src/rag/comparison/merge.py`
- Test: `tests/unit/test_comparison_merge.py`

**Interfaces:**
- Consumes: `ChangeRow`, `PlatformRow`, `classify`, `normalise_subject` (Task 1).
- Produces:
  - `@dataclass class Item: status: str; area: str; subject: str; summary: str; versions: list[str]; will_be_removed_in: str | None; citations: list[ChangeRow]`
  - `def select_items(rows: list[ChangeRow], low: str, high: str) -> list[Item]`: classify, then merge:
    - removed/deprecated notices across releases by normalised subject (a group with any removed member is "removed");
    - new/changed only within the same version and subject;
    - ordered by status (removed, deprecated, new, changed), then `AREAS` order, then version.
  - `@dataclass class PlatformDiff: dropped: dict[str, list[str]]; added: dict[str, list[str]]; low_available: bool; high_available: bool; as_of_note: str | None`
  - `def platform_diff(low_rows: list[PlatformRow], high_rows: list[PlatformRow]) -> PlatformDiff`: compares `(category, product_name, product_version)` sets, ignoring `edition`. `as_of_note` names a multi-version Content Server source, e.g. "16.2 platform list as of update 16.2.11".

- [ ] **Step 1: Write the failing tests**:
  - `test_repeated_notice_is_one_item_with_all_citations`
  - `test_deprecated_then_removed_in_range_is_one_removed_item`
  - `test_same_feature_in_two_releases_stays_two_items`
  - `test_same_subject_same_version_from_two_documents_merges`
  - `test_items_are_ordered_removed_deprecated_new_by_area`
  - `test_platform_diff_ignores_edition`
  - `test_platform_diff_when_one_end_missing`
- [ ] **Step 2: Run to make sure they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run to make sure they pass.**
- [ ] **Step 5: Commit**: `feat(comparison): select, merge and diff changes for a version range`

---

### Task 7: Writing the comparison answer

**Files:**
- Create: `src/rag/comparison/answer.py`
- Modify: `src/rag/service.py` (add `compare`), `src/rag/generation/citations.py` (add `renumber_citations`)
- Test: `tests/unit/test_comparison_answer.py`, `tests/unit/test_citations.py` (additions), `tests/unit/test_service.py` (additions)

**Interfaces:**
- Consumes: Tasks 5–6; `tidy_citations`; `Answer` (`rag.generation.llm`).
- Produces:
  - `rag.generation.citations.renumber_citations(text: str) -> tuple[str, list[int]]`: renumbers `[n]` in order of first appearance; returns the new text and the old numbers in new order
  - `@dataclass class Coverage: versions: list[str]; prepared: list[str]; missing_notes: list[str]; not_prepared: list[str]; pending: list[str]`
  - `NOTHING_PREPARED = "None of the release notes in this range have been prepared for comparison yet. An administrator can prepare them on the Documents screen."`
  - `def coverage_line(c: Coverage, low: str, high: str) -> str`, e.g. "Covers 22 releases after 16.2 up to 24.4; no release notes: 26.3; not prepared yet: 20.3"
  - `def item_documents(items: list[Item]) -> list[Document]`: one `Document` per item: `page_content` = first citation's quote; metadata `source`, `product`, `version`, `doc_type` (the third folder of `source`, e.g. `content-management/24.4/release-notes/x.pdf` → `release-notes`), `page` of the first citation
  - `def write_answer(query: ComparisonQuery, items: list[Item], platforms: PlatformDiff, coverage: Coverage, chat_model: BaseChatModel | None) -> Answer`:
    - with a model, a prompt as in the spec, section 4.6 (sections, a one-line summary per area plus the most significant items, a count per area, a follow-up hint, use only the given items, cite `[n]`), then tidy, then renumber; `Answer.sources` = the cited item documents in new order;
    - with `None` (Ollama), a plain rendering: `## Removed`, `## Deprecated`, `## Platform support`, `## New and changed: <area>` headings and `- <subject>: <summary> (<version>) [n]` lines, every item cited.
  - `rag.service.compare(services: Services, store: ChangeStore, query: ComparisonQuery, product: str, versions: list[str], present_notes: set[str], pending_versions: set[str]) -> tuple[Answer, Coverage]`.
    - `present_notes` are the versions with a release-notes or cs-release-notes file in the library.
    - `pending_versions` are versions whose files are prepared but stale (changed, or older settings); their rows are still used and listed in `Coverage.pending` ("re-extraction pending: 24.4").
    - A model call happens only if `settings.llm_provider == "anthropic"`.

- [ ] **Step 1: Write the failing tests**:
  - `test_renumber_citations`: `"a [7] b [3] c [7]"` → `("a [1] b [2] c [1]", [7, 3])`
  - `test_coverage_line_lists_missing_and_unprepared`
  - `test_nothing_prepared_gives_fixed_reply_without_model` (Review Focus 2): a fake chat model that raises if called
  - `test_plain_rendering_without_model_cites_every_item`
  - `test_model_answer_sources_are_cited_items_renumbered` (`FakeListChatModel` replying "Removed: X [5]. New: Y [2].")
  - `test_prompt_contains_items_coverage_and_only_filter`
  - `test_compare_skips_model_for_ollama`
- [ ] **Step 2: Run to make sure they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run to make sure they pass, plus the whole unit suite.**
- [ ] **Step 5: Commit**: `feat(comparison): write cited comparison answers (Claude, or a plain list with Ollama)`

---

### Task 8: Comparisons in /chat

**Files:**
- Modify: `src/rag/api/app.py` (chat), `src/rag/api/schemas.py`, `src/rag/question_log.py`
- Test: `tests/unit/test_api.py`, `tests/unit/test_question_log.py` (additions)

**Interfaces:**
- Consumes: `parse_comparison`, `service.compare`, `known_versions`, `build_change_store`.
- Produces:
  - `ChatSource.distance: float | None`
  - `class ComparisonInfo(BaseModel): from_version: str = Field(alias="from"); to: str; versions_covered: list[str]; versions_missing: list[str]`, serialised by alias
  - `ChatResponse.comparison: ComparisonInfo | None = None`
  - `log_entry(..., comparison: dict | None = None)`, written as `"comparison"`
  - `create_app(..., change_store: ChangeStore | None = None)`, built on first use like `tags`

- [ ] **Step 1: Write the failing tests** (fakes as in the existing API tests):
  - `test_chat_comparison_returns_comparison_and_cited_sources`: `distance` is null
  - `test_chat_comparison_ignores_version_filter`
  - `test_chat_single_version_question_unchanged` (`comparison` absent/null)
  - `test_question_log_records_comparison`
- [ ] **Step 2: Run to make sure they fail.**
- [ ] **Step 3: Implement.** In `chat()`, after the service check:
  - `query = parse_comparison(request.question, known_versions(get_tags()))`;
  - if set, call `compare(...)` with `product = request.product or "content-management"`, and record the log with `comparison`;
  - otherwise the existing path, unchanged.

  `present_notes` comes from the library's document list (doc types `release-notes`/`cs-release-notes`). `pending_versions` comes from `pending_files(...)` entries with reason `"changed"` or `"settings"`, mapped through `covered_versions`. Also add `test_chat_comparison_mentions_pending_reextraction` to Step 1.
- [ ] **Step 4: Run to make sure they pass, plus the whole unit suite.**
- [ ] **Step 5: Commit**: `feat(api): answer version comparisons in /chat`

---

### Task 9: Prepare endpoints

**Files:**
- Create: `src/rag/api/comparison.py`
- Modify: `src/rag/api/jobs.py` (add `PrepareJobs`), `src/rag/api/app.py` (include the router), `src/rag/api/schemas.py`
- Test: `tests/unit/test_comparison_api.py`, `tests/unit/test_jobs.py` (additions)

**Interfaces:**
- Consumes: `require_admin` (`rag.api.tags`); `pending_files`, `estimate_cost`, `prepare_changes`, `get_extractor`; `IngestJobs.running()`.
- Produces:
  - `PrepareJobs` with the same method names as `IngestJobs` (`start`, `succeed(job_id, results)`, `fail`, `get`, `running`) plus `progress(job_id, done: int, total: int)`
  - `comparison_routes(settings, get_store, get_tags, ingest_jobs, prepare_jobs) -> APIRouter`:
    - `GET /comparison/status` → `{"pending": [{"source", "version", "reason", "estimated_cost"}], "total_estimated_cost", "last_job": job | null}`
    - `POST /comparison/prepare` (admin) → 202 `{"job_id"}`
    - `GET /comparison/prepare/{job_id}` → `{"status": "running" | "succeeded" | "failed", "done", "total", "results": [{"source", "changes", "platforms", "dropped", "error"}], "error"}`, or 404

- [ ] **Step 1: Write the failing tests**:
  - `test_status_lists_pending_with_cost`
  - `test_prepare_needs_admin_key` (403 when `ADMIN_KEY` empty, 401 when wrong)
  - `test_prepare_starts_job_and_reports_results` (fake extractor)
  - `test_prepare_twice_gives_409` (Review Focus 4)
  - `test_prepare_during_ingest_gives_409` (Review Focus 4)
  - `test_prepare_without_claude_gives_503`
  - `test_prepare_job_404_for_unknown_id`
- [ ] **Step 2: Run to make sure they fail.**
- [ ] **Step 3: Implement.** The job runs in a `threading.Thread` like `run_job` in `app.py`. Its failure message goes through `failure_message()`.
- [ ] **Step 4: Run to make sure they pass, plus the whole unit suite.**
- [ ] **Step 5: Commit**: `feat(api): comparison status and admin Prepare job`

---

### Task 10: Frontend: comparison answers in Chat

**Files:**
- Modify: `frontend/src/api/types.ts`, `frontend/src/features/chat/ChatTurn.tsx`, `frontend/src/features/chat/SourceList.tsx`
- Create: `frontend/src/features/chat/answerBlocks.ts`
- Test: `frontend/src/features/chat/answerBlocks.test.ts`, `frontend/src/features/chat/ChatPage.test.tsx` (additions)

**Interfaces:**
- Produces:
  - `ChatSource.distance: number | null`
  - `ChatResponse.comparison?: { from: string; to: string; versions_covered: string[]; versions_missing: string[] } | null`
  - `type Block = { kind: "heading" | "item" | "paragraph"; text: string }`
  - `export function answerBlocks(answer: string): Block[]`: lines starting `## ` → heading, `- ` → item, other non-empty runs → paragraph
  - The answer view renders blocks as `<h4>`, `<ul><li>`, `<p>`, each through the existing `splitCitations`. No `dangerouslySetInnerHTML`.

- [ ] **Step 1: Write the failing tests**:
  - `answerBlocks` cases: headings, items, a paragraph, blank lines ignored
  - `renders a plain one-paragraph answer unchanged` (Review Focus 5: same DOM text and citation buttons as before)
  - `shows "Compared 16.2 → 24.4 (22 releases)" in the scope line`
  - `hides distance when it is null`
- [ ] **Step 2: Run to make sure they fail.** Run: `cd frontend && npm test`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd frontend && npm run typecheck && npm test && npm run build`. Expected: all pass.
- [ ] **Step 5: Commit**: `feat(frontend): show comparison answers with headings, lists and scope`

---

### Task 11: Frontend: Prepare banner on the Documents screen

**Files:**
- Create: `frontend/src/features/tags/adminKey.ts` (move `storedKey`/`storeKey`/`KEY_STORAGE` out of `TagsPage.tsx`), `frontend/src/features/library/PrepareBanner.tsx`
- Modify: `frontend/src/features/tags/TagsPage.tsx`, `frontend/src/features/library/DocumentsPage.tsx`, `frontend/src/api/client.ts`, `frontend/src/api/types.ts`
- Test: `frontend/src/features/library/PrepareBanner.test.tsx`, `frontend/src/features/tags/TagsPage.test.tsx` (still passes)

**Interfaces:**
- Consumes: Task 9 endpoints.
- Produces:
  - `getComparisonStatus(): Promise<ComparisonStatus>`
  - `startPrepare(adminKey: string): Promise<{ job_id: string }>` (via `adminSend`)
  - `getPrepareJob(id: string): Promise<PrepareJob>`
  - `<PrepareBanner />` shows nothing when `pending` is empty. Otherwise it shows `"{n} release note(s) not prepared for comparison ({versions}) · Prepare · about ${cost}"`; while a job runs, `"Preparing {done} of {total}…"`; then the result. It asks for the admin key when none is stored, and shows the server's 401/403/409/503 detail.

- [ ] **Step 1: Write the failing tests**:
  - `no banner when nothing is pending`
  - `shows pending versions and cost`
  - `asks for the admin key once and reuses it`
  - `polls the job and shows results`
  - `shows the 409 message`
- [ ] **Step 2: Run to make sure they fail.**
- [ ] **Step 3: Implement.** Poll every 2 s while running, matching the Ingestion screen.
- [ ] **Step 4: Run** `cd frontend && npm run typecheck && npm test && npm run build`. Expected: all pass.
- [ ] **Step 5: Commit**: `feat(frontend): Prepare-for-comparison banner on the Documents screen`

---

### Task 12: Docs, live store check, and final verification

**Files:**
- Modify:
  - `CLAUDE.md`: Status; layout (`src/rag/comparison/`, extraction never automatic, tables); API endpoints; `scripts/extract_changes.py` in "Running"
  - `.env.example`: `EXTRACTION_MODEL=claude-opus-5-5` with a one-line comment
  - `docs/under-the-hood.md`: a short "Version comparison" section

- [ ] **Step 1: Update the docs** as listed.
- [ ] **Step 2: Run everything.**
  - `.venv/Scripts/python.exe -m pytest -q -p no:warnings`
  - `.venv/Scripts/python.exe -m pytest -m integration -q -p no:warnings` (Docker and Ollama up)
  - `cd frontend && npm run typecheck && npm test && npm run build`

  Expected: all pass. Report the counts.
- [ ] **Step 3: Check the diff for secrets and client text.** Run `git diff integration --stat`, then grep the diff for `ADMIN_KEY=`, `sk-ant`, VM host names, and any sentence copied from a release note. Expected: none.
- [ ] **Step 4: Commit**: `docs: version comparison (extraction, Prepare button, chat)`

---

### Task 13 (after the API key arrives; manual, with the developer): acceptance

Not run by an agent without the developer present: it spends money and loads client documents.

- [ ] **Step 1:** Copy the 31 release notes to `documents/content-management/<v>/release-notes/` and the 5 Content Server notes to `documents/content-management/<16.0|16.2|20.2|21.1|21.2>/cs-release-notes/`. Add `cs-release-notes` on the Tags screen (the existing DB has no new seed), then run the ingestion.
- [ ] **Step 2:** `scripts/extract_changes.py` (preview). The developer approves the cost, then `--yes`. Record the time, the cost (Console), and rows / dropped per file.
- [ ] **Step 3:** Spot-check precision on 40 random rows (target: none invented, ≥ 95 % correct version, kind and page), recall on 16.4, 21.3 and 24.4 (target ≥ 90 %), and the platform lists for 21.3 → 24.4. Use the spec's 10 comparison questions.
- [ ] **Step 4:** Record the results in the spec (an "Acceptance results" section) and report to the developer.
