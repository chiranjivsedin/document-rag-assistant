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
    select_files,
    stale_sources,
    usage_cost,
)
from rag.comparison.model import AREAS, PLATFORM_CATEGORIES, ChangeRow, PlatformRow, extraction_fingerprint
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
    """Answers each batch with one 'new' change row per page, quoting the page's whole text, and reports 1000 input
    and 100 output tokens per page. `fail` maps a page number to (file name, exception) raised for any batch of
    that file containing it; a batch of more than `max_pages` pages is cut off (500 in, 64,000 out tokens)."""

    def __init__(self, fail=None, max_pages=None):
        self.calls: list[tuple[str, str, dict]] = []
        self.fail = fail or {}
        self.max_pages = max_pages

    def extract(self, system, user, schema):
        self.calls.append((system, user, schema))
        pages = [(int(n), text) for n, text in PAGE.findall(user)]
        for number, _ in pages:
            if number in self.fail and self.fail[number][0] in user:
                raise self.fail[number][1]
        if self.max_pages is not None and len(pages) > self.max_pages:
            raise ClaudeIncomplete("Claude's answer was cut off (stop reason: max_tokens).", "max_tokens", 500,
                                   64_000)
        return JsonReply({"changes": [change(page=n, quote=text, subject=f"Feature on page {n}")
                                      for n, text in pages], "platforms": []}, 1000 * len(pages), 100 * len(pages))

    def pages_asked(self):
        return [[int(n) for n, _ in PAGE.findall(user)] for _, user, _ in self.calls]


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


def test_estimate_cost_matches_the_first_real_run():
    # The 24.4 release notes (128,309 characters) cost $0.88 with Claude Opus 5.5 on 2026-12-01: 64,954 input and
    # 30,980 output tokens. The old estimate (input = chars / 4, output = half that) said $0.45.
    assert estimate_cost(128_309, "claude-opus-5-5") == pytest.approx(0.88, rel=0.05)
    assert estimate_cost(128_309, "claude-sonnet-5-5") == pytest.approx(0.44, rel=0.05)  # half the price per token


def test_estimate_cost_errs_high_rather_than_low():
    assert estimate_cost(128_309, "claude-opus-5-5") >= 0.88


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
    assert platform_fields["category"]["enum"] == list(PLATFORM_CATEGORIES)
    assert "Microsoft Office" in PLATFORM_CATEGORIES and "other" in PLATFORM_CATEGORIES


def test_system_prompt_names_the_rules():
    for text in ("=== page N ===", "300", "verbatim", "fixed", "known issues", "Windows Server 2019",
                 "Changes – 16.2.7", *AREAS, *(f'"{category}"' for category in PLATFORM_CATEGORIES)):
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
    cut_off = ClaudeIncomplete("Claude's answer was cut off (stop reason: max_tokens).", "max_tokens")
    extractor = FakeExtractor(fail={14: ("long.pdf", cut_off)})

    results = prepare(docs, store, extractor, FINGERPRINT, KNOWN)

    by_source = {r.source: r for r in results}
    assert by_source[long].error == extract.CUT_OFF
    # pages 12-14 were split until page 14 was asked alone
    assert [pages for pages in extractor.pages_asked() if 14 in pages] == [[12, 13, 14], [13, 14], [14]]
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
    assert result.error == extract.NO_TEXT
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


# --- quote folding ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("page_text", "quote"), [
    ("Smart View shows the \u201cRecent items\u201d widget by default.", 'Smart View shows the "Recent items" widget'),
    ("Smart View shows the \u2018Recent\u2019 widget by default.", "Smart View shows the 'Recent' widget"),
    ("Upgrade from 16.2.4 \u2013 16.2.11 is supported directly.", "Upgrade from 16.2.4 - 16.2.11 is supported"),
    ("Upgrade from 16.2.4 \u2014 16.2.11 is supported directly.", "Upgrade from 16.2.4 - 16.2.11 is supported"),
    ("The non\u2011breaking hyphen is used in the setting name.", "The non-breaking hyphen is used in the setting"),
    ("The \ufb01le \ufb02ow uses o\ufb03ce and e\ufb00ect rules.", "The file flow uses office and effect rules"),
    ("Content\u00a0Server 24.4 adds\u2009a new archive option.", "Content Server 24.4 adds a new archive option"),
    ("The admini\u00adstration pages were redesigned.", "The administration pages were redesigned"),
    ("The admini\u00ad\nstration pages were redesigned.", "The administration pages were redesigned"),
    ("The workflow designer now sup-\nports parallel steps.", "The workflow designer now supports parallel steps"),
    ("Install on a Content-\nServer node first.", "Install on a Content-Server node first"),
    ("THE NAVIGATION MENU NOW SUPPORTS PINNED FAVOURITES.", "The navigation menu now supports pinned favourites"),
])
def test_quote_check_folds_typography(page_text, quote):
    data = {"changes": [change(page=5, quote=quote)], "platforms": []}
    changes, _, dropped = parse_batch(data, pending(), {5: page_text}, KNOWN)
    assert (len(changes), dropped) == (1, 0)
    assert changes[0].quote == " ".join(quote.split())  # stored as given, whitespace collapsed


@pytest.mark.parametrize(("page_text", "quote"), [
    ('Smart View shows the "Recent items" widget by default.', "Smart View shows the \u201cRecent items\u201d widget"),
    ("Upgrade from 16.2.4 - 16.2.11 is supported directly.", "Upgrade from 16.2.4 \u2013 16.2.11 is supported"),
    ("The file flow uses office rules.", "The \ufb01le \ufb02ow uses o\ufb03ce rules"),
    ("Content Server 24.4 adds a new archive option.", "Content\u00a0Server 24.4 adds a new archive"),
])
def test_quote_check_folds_the_quote_too(page_text, quote):
    data = {"changes": [change(page=5, quote=quote)], "platforms": []}
    assert parse_batch(data, pending(), {5: page_text}, KNOWN)[2] == 0


def test_fold_text():
    assert extract.fold_text("  A\u00a0\u201cB\u201d \u2013\n\nC  ") == 'a "b" - c'
    assert extract.fold_text("sup-\nports") == "supports"
    assert extract.fold_text("sup-\nports", join_hyphenation=False) == "sup-ports"
    assert extract.fold_text("Content-\nServer") == "content- server"  # capital after the hyphen: not joined


def test_short_quotes_are_dropped():
    page = {5: "Webtop is removed. Smart View is the only client now."}
    data = {"changes": [change(page=5, quote="Webtop is removed."),  # 18 characters
                        change(page=5, quote="Smart View is the only client")],  # 29 characters
            "platforms": []}
    changes, _, dropped = parse_batch(data, pending(), page, KNOWN)
    assert [c.quote for c in changes] == ["Smart View is the only client"]
    assert dropped == 1 and extract.MIN_QUOTE_CHARS == 20


# --- platform categories and Content Server versions --------------------------------------------------------------

def test_platform_rows_with_an_unknown_category_are_dropped():
    data = {"changes": [], "platforms": [platform(), platform(category="Database"), platform(category="Java"),
                                         platform(category="cloud"), platform(category="")]}
    _, platforms, dropped = parse_batch(data, pending(), PAGES, KNOWN)
    assert [p.category for p in platforms] == ["database", "Java"]
    assert dropped == 3


@pytest.mark.parametrize(("update", "version"), [
    ("Changes \u2013 16.2.7", "16.6"), ("16.2.7 (EP5)", "16.6"), ("16.2", "16.2"), ("16.2.11", "16.7"),
    ("16.0.3", None), ("20.3", None), ("16.2.12", None), ("", None)])
def test_cs_note_covering_several_versions_keeps_only_rows_of_those_versions(update, version):
    data = {"changes": [change(update=update)], "platforms": []}
    changes, _, dropped = parse_batch(data, pending("16.2", "cs-release-notes"), PAGES, KNOWN)
    assert [c.version for c in changes] == ([version] if version else [])
    assert dropped == (0 if version else 1)


def test_cs_note_of_the_20_line_maps_updates_with_a_patch():
    data = {"changes": [change(update="Changes \u2013 20.3"), change(update="20.4.1"), change(update="20.5"),
                        change(update="21.1")], "platforms": []}
    changes, _, dropped = parse_batch(data, pending("20.2", "cs-release-notes"), PAGES, KNOWN)
    assert [c.version for c in changes] == ["20.3", "20.4"]
    assert dropped == 2


@pytest.mark.parametrize("folder", ["16.0", "21.1", "21.2"])
def test_cs_note_covering_one_version_gives_every_row_that_version(folder):
    data = {"changes": [change(update=""), change(update="Changes \u2013 16.0.3"), change(update="21.1.0"),
                        change(update="20.5"), change(update="EP5")], "platforms": []}
    changes, _, dropped = parse_batch(data, pending(folder, "cs-release-notes"), PAGES, KNOWN)
    assert [c.version for c in changes] == [folder] * 5
    assert dropped == 0


# --- product, selection, usage ------------------------------------------------------------------------------------

def test_only_the_comparison_products_release_notes_are_pending(docs):
    store = FakeStore()
    mine = add_file(docs, "24.4", "release-notes", "mine.pdf")
    folder = docs / "documentum" / "16.2" / "release-notes"
    folder.mkdir(parents=True)
    (folder / "other.pdf").write_text("x", encoding="utf-8")
    FILE_PAGES["other.pdf"] = ["Documentum 16.2 adds a feature to its clients."]
    other = "documentum/16.2/release-notes/other.pdf"
    store.replace_file(other, "hash", FINGERPRINT, [], [])  # prepared before the product filter: now stale
    assert [f.source for f in pending_files(docs, store, FINGERPRINT)] == [mine]
    assert stale_sources(docs, store) == [other]


def test_select_files_by_source_part_and_limit():
    files = [pending("16.2", "cs-release-notes", "cs.pdf"), pending("23.4"), pending("24.4", name="a.pdf"),
             pending("24.4", name="b.pdf")]

    def sources(chosen):
        return [f.source for f in chosen]

    assert sources(select_files(files)) == sources(files)
    assert sources(select_files(files, only=["24.4/"])) == sources(files[2:])
    assert sources(select_files(files, only=["content-management\\23.4\\release-notes\\notes.pdf", "cs.pdf"])) == \
        sources(files[:2])
    assert sources(select_files(files, limit=1)) == sources(files[:1])
    assert sources(select_files(files, only=["24.4"], limit=1)) == sources(files[2:3])
    assert select_files(files, only=["nothing"]) == []


def test_usage_cost():
    assert usage_cost(1_000_000, 100_000, "claude-opus-5-5") == pytest.approx(4.0 + 2.0)
    assert usage_cost(1_000_000, 0, "unknown-model") == pytest.approx(4.0)


def test_prepare_runs_only_the_chosen_sources(docs):
    store = FakeStore()
    first = add_file(docs, "23.4", "release-notes", "first.pdf")
    second = add_file(docs, "24.4", "release-notes", "second.pdf")
    results = prepare(docs, store, FakeExtractor(), FINGERPRINT, KNOWN, sources={second})
    assert [r.source for r in results] == [second]
    assert first not in store.files and second in store.files


def test_results_report_token_usage(docs):
    store = FakeStore()
    source = add_file(docs, "24.4", "release-notes", "long.pdf", page_count=14)
    (result,) = prepare(docs, store, FakeExtractor(), FINGERPRINT, KNOWN)
    # pages 1-12 and 12-14: 15 pages read
    assert (result.input_tokens, result.output_tokens) == (15_000, 1_500)
    assert result.source == source and result.error is None


def test_a_cut_off_batch_is_split_until_it_fits(docs):
    store = FakeStore()
    source = add_file(docs, "24.4", "release-notes", "dense.pdf", page_count=12)
    extractor = FakeExtractor(max_pages=4)
    (result,) = prepare(docs, store, extractor, FINGERPRINT, KNOWN)
    assert result.error is None and result.changes == 12
    assert [c.page for c in store.rows[source][0]] == list(range(1, 13))
    assert extractor.pages_asked() == [list(range(1, 13)), list(range(1, 7)), [1, 2, 3], [4, 5, 6],
                                       list(range(7, 13)), [7, 8, 9], [10, 11, 12]]
    # the three cut-off answers are paid too
    assert (result.input_tokens, result.output_tokens) == (3 * 500 + 12_000, 3 * 64_000 + 1_200)


def test_a_single_page_cut_off_fails_the_file_with_its_usage(docs):
    store = FakeStore()
    source = add_file(docs, "24.4", "release-notes", "dense.pdf", page_count=2)
    extractor = FakeExtractor(max_pages=0)
    (result,) = prepare(docs, store, extractor, FINGERPRINT, KNOWN)
    assert result.error == extract.CUT_OFF
    assert extractor.pages_asked() == [[1, 2], [1]]  # page 1 alone is cut off: the file fails there
    assert (result.input_tokens, result.output_tokens) == (2 * 500, 2 * 64_000)
    assert source not in store.files


# --- errors -------------------------------------------------------------------------------------------------------

SECRET = "password=hunter2 at C:\\Users\\admin\\secret.pdf via 10.1.2.3:5432"
API_URL = "https://api.anthropic.com/v1/messages"


def anthropic_error(name, status):
    import anthropic
    import httpx2

    request = httpx2.Request("POST", API_URL)
    return getattr(anthropic, name)(SECRET, response=httpx2.Response(status, request=request),
                                    body={"error": SECRET})


def anthropic_connection_error():
    import anthropic
    import httpx2

    return anthropic.APIConnectionError(message=SECRET, request=httpx2.Request("POST", API_URL))


@pytest.mark.parametrize(("error", "message"), [
    (RuntimeError(SECRET), extract.FAILED),
    (ValueError(SECRET), extract.FAILED),
    (KeyError(SECRET), extract.FAILED),
    (ClaudeIncomplete(SECRET, "refusal"), extract.DECLINED),
    (ClaudeIncomplete(SECRET, "no_text"), extract.MODEL_FAILED),
])
def test_a_files_error_is_a_fixed_sentence_never_the_exceptions_text(docs, error, message):
    store = FakeStore()
    add_file(docs, "24.4", "release-notes", "notes.pdf")
    (result,) = prepare(docs, store, FakeExtractor(fail={1: ("notes.pdf", error)}), FINGERPRINT, KNOWN)
    assert result.error == message
    assert "hunter2" not in repr(result) and "10.1.2.3" not in repr(result)


def test_model_service_errors_and_timeouts_fail_only_that_file(docs):
    import anthropic
    import httpx2

    store = FakeStore()
    add_file(docs, "23.4", "release-notes", "a.pdf")
    add_file(docs, "24.1", "release-notes", "b.pdf")
    add_file(docs, "24.4", "release-notes", "c.pdf")
    timeout = anthropic.APITimeoutError(request=httpx2.Request("POST", API_URL))
    extractor = FakeExtractor(fail={1: ("a.pdf", anthropic_error("RateLimitError", 429)), 2: ("b.pdf", timeout)})
    results = prepare(docs, store, extractor, FINGERPRINT, KNOWN)
    assert [r.error for r in results] == [extract.MODEL_FAILED, extract.TOO_SLOW, None]
    assert "hunter2" not in repr(results)


def test_an_unreadable_file_fails_only_that_file(docs, monkeypatch):
    store = FakeStore()
    bad = add_file(docs, "23.4", "release-notes", "bad.pdf")
    good = add_file(docs, "24.4", "release-notes", "good.pdf")
    real_pages = extract._pages

    def pages(path, documents_dir):
        if path.name == "bad.pdf":
            raise PermissionError(SECRET)  # an OSError, but not a service outage
        return real_pages(path, documents_dir)

    monkeypatch.setattr(extract, "_pages", pages)
    results = prepare(docs, store, FakeExtractor(), FINGERPRINT, KNOWN)
    assert [(r.source, r.error) for r in results] == [(bad, extract.UNREADABLE), (good, None)]


@pytest.mark.parametrize(("make_error", "message"), [
    (lambda: anthropic_error("AuthenticationError", 401), extract.KEY_REJECTED),
    (lambda: anthropic_error("PermissionDeniedError", 403), extract.KEY_REJECTED),
    (anthropic_connection_error, extract.UNAVAILABLE),
])
def test_errors_that_repeat_for_every_file_stop_the_run(docs, make_error, message):
    store = FakeStore()
    first = add_file(docs, "23.4", "release-notes", "a.pdf")
    second = add_file(docs, "24.1", "release-notes", "b.pdf")
    third = add_file(docs, "24.4", "release-notes", "c.pdf")
    gone = "content-management/22.4/release-notes/gone.pdf"
    store.replace_file(gone, "hash", FINGERPRINT, [], [])
    extractor, progress = FakeExtractor(fail={1: ("a.pdf", make_error())}), []
    results = prepare(docs, store, extractor, FINGERPRINT, KNOWN,
                      progress=lambda done, total: progress.append((done, total)))
    assert [r.source for r in results] == [first, second, third]
    assert results[0].error == message
    stopped = f"Not attempted: the run stopped after {first} failed ({message.rstrip('.')})."
    assert [r.error for r in results[1:]] == [stopped, stopped]
    assert len(extractor.calls) == 1  # no further paid calls
    assert progress == [(0, 3), (1, 3), (2, 3), (3, 3)]
    assert gone in store.files  # nothing is deleted after a stopped run
    assert "hunter2" not in repr(results)


def test_the_database_failing_while_storing_stops_the_run(docs):
    import psycopg

    class DownStore(FakeStore):
        def replace_file(self, *args):
            raise psycopg.OperationalError(SECRET)

    store = DownStore()
    add_file(docs, "23.4", "release-notes", "a.pdf")
    second = add_file(docs, "24.4", "release-notes", "b.pdf")
    extractor = FakeExtractor()
    results = prepare(docs, store, extractor, FINGERPRINT, KNOWN)
    assert results[0].error == extract.UNAVAILABLE
    assert results[1].source == second and results[1].error.startswith("Not attempted: the run stopped after")
    assert len(extractor.calls) == 1
    assert "hunter2" not in repr(results)
