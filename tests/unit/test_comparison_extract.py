import re
from pathlib import Path

import pytest
from langchain_core.documents import Document

from rag.claude import ClaudeIncomplete, JsonReply
from rag.comparison import extract
from rag.comparison.extract import (
    SCHEMA,
    SYSTEM_PROMPT,
    PendingFile,
    estimate_cost,
    page_batches,
    parse_batch,
    pending_files,
    prepare,
    stale_sources,
)
from rag.comparison.model import AREAS, ChangeRow, PlatformRow, extraction_fingerprint
from rag.ingestion.loaders import file_metadata

FINGERPRINT = extraction_fingerprint("claude-opus-5-5")
KNOWN = {"16.2", "16.4", "16.6", "16.7", "23.4", "24.4", "25.2"}
PAGE = re.compile(r"=== page (\d+) ===\n(.*?)(?=\n=== page |\Z)", re.DOTALL)


class FakeStore:
    """Stands in for ChangeStore: prepared files and their rows, in memory."""

    def __init__(self):
        self.files: dict[str, tuple[str, str]] = {}
        self.rows: dict[str, tuple[list[ChangeRow], list[PlatformRow]]] = {}
        self.deleted: list[str] = []

    def prepared_files(self):
        return dict(self.files)

    def replace_file(self, source, file_hash, extracted_with, changes, platforms):
        self.files[source] = (file_hash, extracted_with)
        self.rows[source] = (list(changes), list(platforms))

    def delete_file(self, source):
        self.files.pop(source, None)
        self.rows.pop(source, None)
        self.deleted.append(source)


class FakeExtractor:
    """Answers each batch with one 'new' change row per page, quoting the page's whole text. `fail` maps a page
    number to an exception raised for any batch containing it."""

    def __init__(self, fail=None):
        self.calls: list[tuple[str, str, dict]] = []
        self.fail = fail or {}

    def extract(self, system, user, schema):
        self.calls.append((system, user, schema))
        pages = [(int(n), text) for n, text in PAGE.findall(user)]
        for number, _ in pages:
            if number in self.fail and self.fail[number][0] in user:
                raise self.fail[number][1]
        return JsonReply({"changes": [change(page=n, quote=text, subject=f"Feature on page {n}")
                                      for n, text in pages], "platforms": []}, 0, 0)


def change(**overrides):
    row = {"kind": "new", "component": "Smart View", "area": "Smart View & user interface",
           "subject": "Navigation menu", "summary": "The navigation menu supports pinned favourites.", "page": 3,
           "quote": "The navigation menu now supports pinned favourites.", "update": "", "deprecated_in": "",
           "removed_in": ""}
    return {**row, **overrides}


def platform(**overrides):
    row = {"category": "database", "product_name": "PostgreSQL 16", "product_version": "16.4", "edition": "",
           "page": 3}
    return {**row, **overrides}


def pending(version="24.4", doc_type="release-notes", name="notes.pdf"):
    source = f"content-management/{version}/{doc_type}/{name}"
    return PendingFile(source=source, path=Path(source), product="content-management", version=version,
                       doc_type=doc_type, reason="new", chars=0)


PAGES = {3: "Smart View\nThe navigation   menu now\nsupports pinned favourites.\n"
            "Webtop is deprecated as of 24.4 and\nwill be discontinued in 25.2."}


# --- batches and cost ---------------------------------------------------------------------------------------------

def test_page_batches_overlap_one_page():
    pages = [(n, f"text {n}") for n in range(1, 26)]
    batches = page_batches(pages)
    assert [batch[0][0] for batch in batches] == [1, 12, 23]
    assert all(len(batch) <= 12 for batch in batches)
    assert batches[-1][-1][0] == 25
    assert page_batches([]) == []
    assert [len(b) for b in page_batches(pages[:12])] == [12]  # no extra one-page batch of just the overlap


def test_estimate_cost():
    # 28,750 in × $4/M + 14,375 out × $20/M
    assert estimate_cost(115_000, "claude-opus-5-5") == pytest.approx(0.40, abs=0.01)
    assert estimate_cost(115_000, "claude-sonnet-5-5") == pytest.approx(0.20, abs=0.01)


def test_schema_requires_every_field_and_allows_no_others():
    def objects(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                yield node
            for value in node.values():
                yield from objects(value)

    found = list(objects(SCHEMA))
    assert len(found) == 3  # the answer, a change, a platform entry
    for node in found:
        assert node["additionalProperties"] is False
        assert sorted(node["required"]) == sorted(node["properties"])
    change_fields = SCHEMA["properties"]["changes"]["items"]["properties"]
    assert set(change_fields) == {"kind", "component", "area", "subject", "summary", "page", "quote", "update",
                                  "deprecated_in", "removed_in"}
    assert change_fields["page"]["type"] == "integer"
    platform_fields = SCHEMA["properties"]["platforms"]["items"]["properties"]
    assert set(platform_fields) == {"category", "product_name", "product_version", "edition", "page"}


def test_system_prompt_names_the_rules():
    for text in ("=== page N ===", "300", "verbatim", "fixed", "known issues", "Windows Server 2019",
                 "Changes – 16.2.7", *AREAS):
        assert text in SYSTEM_PROMPT


# --- validation ---------------------------------------------------------------------------------------------------

def test_rows_with_missing_page_or_quote_are_dropped_and_counted():
    long_text = "Long paragraph " * 30  # 450 characters, all on the page
    pages = {**PAGES, 4: long_text}
    data = {"changes": [change(),
                        change(page=99),  # no such page in the batch
                        change(quote=""),
                        change(quote="The navigation menu was removed."),  # not on the page
                        change(page=4, quote=long_text.strip()),  # on the page, but over 300 characters
                        change(page="3")],  # not an integer
            "platforms": [platform(), platform(page=99)]}
    changes, platforms, dropped = parse_batch(data, pending(), pages, KNOWN)
    assert [c.quote for c in changes] == ["The navigation menu now supports pinned favourites."]
    assert len(platforms) == 1
    assert dropped == 6


def test_quote_matches_with_whitespace_collapsed():
    data = {"changes": [change(quote="  The navigation menu now supports pinned\nfavourites. "),
                        change(quote="Webtop is   deprecated as of 24.4 and will be discontinued in 25.2.")],
            "platforms": []}
    changes, _, dropped = parse_batch(data, pending(), PAGES, KNOWN)
    assert dropped == 0
    assert changes[0] == ChangeRow(
        source="content-management/24.4/release-notes/notes.pdf", product="content-management", version="24.4",
        kind="new", component="Smart View", area="Smart View & user interface", subject="Navigation menu",
        summary="The navigation menu supports pinned favourites.", page=3,
        quote="The navigation menu now supports pinned favourites.",  # stored with whitespace collapsed
        deprecated_in=None, removed_in=None)


def test_unknown_area_or_kind_is_dropped():
    data = {"changes": [change(kind="fixed"), change(area="Billing"), change(kind="changed", area="Other")],
            "platforms": []}
    changes, _, dropped = parse_batch(data, pending(), PAGES, KNOWN)
    assert [(c.kind, c.area) for c in changes] == [("changed", "Other")]
    assert dropped == 2


def test_unknown_deprecated_in_becomes_none():
    data = {"changes": [change(kind="deprecated", subject="Webtop", deprecated_in="24.4", removed_in="25.3",
                               quote="Webtop is deprecated as of 24.4")],
            "platforms": []}
    (row,), _, dropped = parse_batch(data, pending(), PAGES, KNOWN)
    assert (row.deprecated_in, row.removed_in, dropped) == ("24.4", None, 0)


def test_cs_note_rows_take_their_version_from_the_update():
    data = {"changes": [change(update="16.2.7"), change(update="")], "platforms": []}
    changes, _, dropped = parse_batch(data, pending("16.2", "cs-release-notes"), PAGES, KNOWN)
    assert [c.version for c in changes] == ["16.6"]
    assert dropped == 1


def test_platform_rows_take_the_file_version_outside_content_server_notes():
    data = {"changes": [change(update="16.2.7")], "platforms": [platform(edition="Enterprise")]}
    changes, platforms, _ = parse_batch(data, pending(), PAGES, KNOWN)
    assert changes[0].version == "24.4"  # the update is only read from Content Server notes
    assert platforms == [PlatformRow(source="content-management/24.4/release-notes/notes.pdf",
                                     product="content-management", version="24.4", category="database",
                                     product_name="PostgreSQL 16", product_version="16.4", edition="Enterprise",
                                     page=3)]


def test_cs_note_platform_rows_cover_every_version_of_the_line():
    data = {"changes": [], "platforms": [platform()]}
    _, platforms, dropped = parse_batch(data, pending("16.2", "cs-release-notes"), PAGES, KNOWN)
    assert [p.version for p in platforms] == ["16.2", "16.4", "16.6", "16.7"]
    assert {(p.product_name, p.page) for p in platforms} == {("PostgreSQL 16", 3)}
    assert dropped == 0


# --- files and runs -----------------------------------------------------------------------------------------------

FILE_PAGES: dict[str, list[str]] = {}  # file name -> its page texts (page n = item n-1), read by the fake loader


@pytest.fixture
def docs(tmp_path, monkeypatch):
    """A documents folder whose files are read through a fake loader returning FILE_PAGES."""
    FILE_PAGES.clear()

    def fake_load(path, documents_dir):
        meta = file_metadata(path, documents_dir)
        return [Document(page_content=text, metadata={**meta, "page": number})
                for number, text in enumerate(FILE_PAGES[path.name], start=1)]

    monkeypatch.setattr(extract, "load_file", fake_load)
    return tmp_path


def add_file(docs: Path, version: str, doc_type: str, name: str, page_count: int = 2, content: str = "v1") -> str:
    folder = docs / "content-management" / version / doc_type
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(content, encoding="utf-8")
    FILE_PAGES[name] = [f"In {version} feature {n} of {name} was added." for n in range(1, page_count + 1)]
    return f"content-management/{version}/{doc_type}/{name}"


def current_hash(docs: Path, source: str) -> str:
    return file_metadata(docs / source, docs)["file_hash"]


def test_pending_files_reasons(docs):
    store = FakeStore()
    current = add_file(docs, "23.4", "release-notes", "current.pdf")
    changed = add_file(docs, "24.4", "release-notes", "changed.pdf")
    settings = add_file(docs, "24.4", "cs-release-notes", "settings.pdf")
    new = add_file(docs, "16.2", "cs-release-notes", "new.pdf", page_count=3)
    add_file(docs, "24.4", "admin-guide", "guide.pdf")
    store.files = {current: (current_hash(docs, current), FINGERPRINT),
                   changed: ("old-hash", FINGERPRINT),
                   settings: (current_hash(docs, settings), extraction_fingerprint("claude-sonnet-5-5"))}
    files = pending_files(docs, store, FINGERPRINT)
    assert [(f.source, f.reason) for f in files] == [(new, "new"), (settings, "settings"), (changed, "changed")]
    assert files[0].chars == sum(len(text) for text in FILE_PAGES["new.pdf"])
    assert (files[0].product, files[0].version, files[0].doc_type) == ("content-management", "16.2",
                                                                      "cs-release-notes")
    assert files[0].path == docs / new


def test_prepare_replaces_rows_and_skips_current_files(docs):
    store = FakeStore()
    current = add_file(docs, "23.4", "release-notes", "current.pdf")
    changed = add_file(docs, "24.4", "release-notes", "changed.pdf", content="v2")
    store.replace_file(current, current_hash(docs, current), FINGERPRINT, ["kept"], [])
    store.replace_file(changed, "old-hash", FINGERPRINT, ["old row"], [])
    extractor, progress = FakeExtractor(), []

    results = prepare(docs, store, extractor, FINGERPRINT, KNOWN,
                      progress=lambda done, total: progress.append((done, total)))

    assert [(r.source, r.changes, r.platforms, r.dropped, r.error) for r in results] == [(changed, 2, 0, 0, None)]
    assert store.rows[current] == (["kept"], [])
    changes, platforms = store.rows[changed]
    assert [(c.page, c.version, c.source) for c in changes] == [(1, "24.4", changed), (2, "24.4", changed)]
    assert store.files[changed] == (current_hash(docs, changed), FINGERPRINT)
    assert progress == [(0, 1), (1, 1)]
    ((system, user, schema),) = extractor.calls
    assert (system, schema) == (SYSTEM_PROMPT, SCHEMA)
    assert "24.4" in user and "release-notes" in user
    assert "=== page 1 ===\nIn 24.4 feature 1 of changed.pdf was added." in user


def test_overlap_page_rows_are_stored_once(docs):
    store = FakeStore()
    source = add_file(docs, "24.4", "release-notes", "long.pdf", page_count=14)
    extractor = FakeExtractor()
    (result,) = prepare(docs, store, extractor, FINGERPRINT, KNOWN)
    assert len(extractor.calls) == 2  # pages 1-12 and 12-14
    assert [c.page for c in store.rows[source][0]] == list(range(1, 15))
    assert result.changes == 14


def test_cut_off_batch_fails_file_and_keeps_old_rows(docs):
    store = FakeStore()
    long = add_file(docs, "23.4", "release-notes", "long.pdf", page_count=14)
    other = add_file(docs, "24.4", "release-notes", "other.pdf")
    store.replace_file(long, "old-hash", FINGERPRINT, ["previous row"], ["previous platform"])
    cut_off = ClaudeIncomplete("Claude's answer was cut off (stop reason: max_tokens).")
    extractor = FakeExtractor(fail={14: ("long.pdf", cut_off)})

    results = prepare(docs, store, extractor, FINGERPRINT, KNOWN)

    by_source = {r.source: r for r in results}
    assert "cut off" in by_source[long].error
    assert (by_source[long].changes, by_source[long].platforms) == (0, 0)
    assert store.rows[long] == (["previous row"], ["previous platform"])
    assert store.files[long] == ("old-hash", FINGERPRINT)
    assert by_source[other].error is None and by_source[other].changes == 2
    assert len(store.rows[other][0]) == 2


def test_a_file_without_text_fails_without_calling_claude(docs):
    store = FakeStore()
    source = add_file(docs, "24.4", "release-notes", "scan.pdf", page_count=0)
    extractor = FakeExtractor()
    (result,) = prepare(docs, store, extractor, FINGERPRINT, KNOWN)
    assert result.error and "text" in result.error
    assert extractor.calls == [] and source not in store.files


def test_prepare_deletes_rows_of_removed_files(docs):
    store = FakeStore()
    kept = add_file(docs, "24.4", "release-notes", "kept.pdf")
    store.replace_file(kept, current_hash(docs, kept), FINGERPRINT, [], [])
    gone = "content-management/23.4/release-notes/gone.pdf"
    store.replace_file(gone, "hash", FINGERPRINT, ["old"], [])
    assert stale_sources(docs, store) == [gone]
    assert prepare(docs, store, FakeExtractor(), FINGERPRINT, KNOWN) == []
    assert store.deleted == [gone]
    assert kept in store.files and gone not in store.files
