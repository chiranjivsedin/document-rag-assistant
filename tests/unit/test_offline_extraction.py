import json

import pytest

from rag.comparison import offline
from rag.comparison.extract import SCHEMA, SYSTEM_PROMPT, PendingFile, page_batches, prepare_file
from rag.comparison.offline import MissingReply, ReplayExtractor, batch_name, check_folder, export_file, folder_name


class FakeStore:
    def __init__(self):
        self.files = {}

    def replace_file(self, source, file_hash, extracted_with, changes, platforms):
        self.files[source] = (file_hash, extracted_with, changes, platforms)


PAGES = [(n, f"Page {n}. The search now supports facets in folder views for every user.") for n in range(1, 15)]


@pytest.fixture
def note(tmp_path, monkeypatch):
    path = tmp_path / "docs" / "content-management" / "24.4" / "release-notes" / "notes.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"%PDF")
    monkeypatch.setattr(offline, "_pages", lambda path, documents_dir: PAGES)
    monkeypatch.setattr("rag.comparison.extract._pages", lambda path, documents_dir: PAGES)
    monkeypatch.setattr("rag.comparison.extract.file_metadata", lambda path, documents_dir: {"file_hash": "h1"})
    return PendingFile(source="content-management/24.4/release-notes/notes.pdf", path=path,
                       product="content-management", version="24.4", doc_type="release-notes", reason="new",
                       chars=1000)


def test_batch_and_folder_names_are_stable_and_safe(note):
    assert batch_name([(1, "a"), (12, "b")]) == "pages-0001-0012"
    assert folder_name(note).startswith("24.4-release-notes-notes-") and folder_name(note) == folder_name(note)


def test_similar_names_get_different_folders(note):
    from dataclasses import replace

    names = {folder_name(replace(note, source=f"content-management/24.4/release-notes/{name}"))
             for name in ("Release Notes.pdf", "Release_Notes.pdf", "Release Notes.md", "x" * 90 + "a.pdf",
                          "x" * 90 + "b.pdf")}
    assert len(names) == 5 and all(len(name) <= 80 for name in names)


def test_export_writes_the_api_prompt_schema_and_one_task_per_batch(note, tmp_path):
    out = tmp_path / "out"
    written = export_file(note, tmp_path / "docs", out)
    folder = out / folder_name(note)
    assert (out / "SYSTEM_PROMPT.md").read_text(encoding="utf-8") == SYSTEM_PROMPT
    assert json.loads((out / "schema.json").read_text(encoding="utf-8")) == SCHEMA
    assert [p.name for p in written] == ["pages-0001-0012.txt", "pages-0012-0014.txt"]  # 12 pages, 1 overlap
    task = (folder / "pages-0012-0014.txt").read_text(encoding="utf-8")
    assert task.startswith("Version: 24.4\nDocument type: release-notes") and "=== page 13 ===" in task
    assert json.loads((folder / "file.json").read_text(encoding="utf-8")) == {
        "source": note.source, "version": "24.4", "doc_type": "release-notes", "file_hash": "h1"}


def test_import_refuses_a_folder_exported_from_another_file_or_another_version_of_it(note, tmp_path, monkeypatch):
    out = tmp_path / "out"
    export_file(note, tmp_path / "docs", out)
    folder = out / folder_name(note)
    assert check_folder(folder, note, tmp_path / "docs") is None

    monkeypatch.setattr("rag.comparison.extract.file_metadata", lambda path, documents_dir: {"file_hash": "h2"})
    assert "changed since" in check_folder(folder, note, tmp_path / "docs")  # the PDF was replaced after export

    from dataclasses import replace
    other = replace(note, source="content-management/24.4/release-notes/other.pdf")
    assert "another file" in check_folder(folder, other, tmp_path / "docs")
    assert "export" in check_folder(tmp_path / "nowhere", note, tmp_path / "docs")


def test_import_runs_the_unchanged_checks_and_stores_with_the_given_stamp(note, tmp_path):
    out = tmp_path / "out"
    export_file(note, tmp_path / "docs", out)
    folder = out / folder_name(note)
    good = {"kind": "new", "component": "", "area": "Other", "subject": "Facets", "summary": "Facets in folders.",
            "page": 2, "quote": "The search now supports facets in folder views", "update": "",
            "deprecated_in": "", "removed_in": ""}
    invented = {**good, "quote": "This sentence is not on the page at all."}
    (folder / "pages-0001-0012.json").write_text(json.dumps({"changes": [good, invented], "platforms": []}))
    (folder / "pages-0012-0014.json").write_text(json.dumps({"changes": [], "platforms": []}))
    store = FakeStore()
    result = prepare_file(note, tmp_path / "docs", store, ReplayExtractor(folder), "claude-opus-5-5;extract=v2",
                          known_versions={"24.4"})
    assert result.error is None and result.changes == 1 and result.dropped == 1
    assert result.input_tokens == result.output_tokens == 0
    file_hash, stamp, changes, _ = store.files[note.source]
    assert (file_hash, stamp, changes[0].page) == ("h1", "claude-opus-5-5;extract=v2", 2)


def test_a_missing_answer_fails_that_file_and_keeps_its_old_rows(note, tmp_path):
    out = tmp_path / "out"
    export_file(note, tmp_path / "docs", out)
    folder = out / folder_name(note)
    (folder / "pages-0001-0012.json").write_text(json.dumps({"changes": [], "platforms": []}))
    store = FakeStore()
    result = prepare_file(note, tmp_path / "docs", store, ReplayExtractor(folder), "stamp", known_versions=set())
    assert result.error is not None and store.files == {}


def test_replay_reads_the_batch_named_by_the_page_markers(tmp_path):
    (tmp_path / "pages-0003-0004.json").write_text('{"changes": [], "platforms": [{"x": 1}]}')
    reply = ReplayExtractor(tmp_path).extract("system", "Version: 1\n\n=== page 3 ===\na\n\n=== page 4 ===\nb\n", {})
    assert reply.data == {"changes": [], "platforms": [{"x": 1}]}
    with pytest.raises(MissingReply):
        ReplayExtractor(tmp_path).extract("system", "=== page 5 ===\nc", {})
    (tmp_path / "pages-0005-0005.json").write_text("[1, 2]")
    with pytest.raises(MissingReply):
        ReplayExtractor(tmp_path).extract("system", "=== page 5 ===\nc", {})


@pytest.mark.parametrize("answer", ['{}', '{"change": [], "platforms": []}', '{"changes": {}, "platforms": []}',
                                    '{"changes": [], "platforms": null}'])
def test_an_answer_without_the_schema_lists_is_refused_not_imported_as_empty(tmp_path, answer):
    (tmp_path / "pages-0001-0001.json").write_text(answer)
    with pytest.raises(MissingReply):
        ReplayExtractor(tmp_path).extract("system", "=== page 1 ===\na", SCHEMA)


def test_page_batches_match_what_export_numbers():
    assert [batch_name(b) for b in page_batches(PAGES)] == ["pages-0001-0012", "pages-0012-0014"]
