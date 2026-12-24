import hashlib
from pathlib import Path

import pytest

from rag.config import get_settings
from rag.ingestion import pipeline
from rag.ingestion.loaders import DocumentsFolderUnreadable
from rag.ingestion.passages import PassagesRejected
from rag.ingestion.pipeline import (
    CHUNKING_VERSION,
    EARLIER_KEPT,
    NOT_EMBEDDED,
    NOT_STORED,
    UNREADABLE,
    index_fingerprint,
    ingest,
)

SETTINGS = get_settings({"CHUNK_SIZE": "200", "CHUNK_OVERLAP": "20"})
MODEL = SETTINGS.embedding_model
FINGERPRINT = index_fingerprint(SETTINGS)
NOTES = "acme/1.0/release-notes/"


class FakeStore:
    """An in-memory PassageStore. A document whose text contains "unstorable" is refused, as PostgreSQL refuses a
    value; `error` makes every write fail."""

    def __init__(self):
        self.passages: dict[str, list] = {}
        self.deleted = []
        self.error = None

    def replace(self, source, passages, vectors):
        if self.error:
            raise self.error
        if any("unstorable" in p.page_content for p in passages):
            raise PassagesRejected(source)
        assert len(passages) == len(vectors)
        self.passages[source] = list(passages)

    def delete(self, source):
        self.deleted.append(source)
        self.passages.pop(source, None)

    def indexed(self):
        return {s: (p[0].metadata["file_hash"], p[0].metadata["embedding_model"]) for s, p in self.passages.items()}


class FakeEmbeddings:
    """Any model: only LangChain's two methods. Text containing "unembeddable" fails; `down` makes everything fail."""

    def __init__(self):
        self.down = None
        self.calls = 0

    def embed_documents(self, texts):
        self.calls += 1
        if self.down:
            raise self.down
        if any("unembeddable" in t for t in texts):
            raise ValueError("input too long")
        return [[1.0, 0.0]] * len(texts)

    def embed_query(self, text):
        if self.down:
            raise self.down
        return [1.0, 0.0]


def write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def store():
    return FakeStore()


@pytest.fixture
def embeddings():
    return FakeEmbeddings()


@pytest.fixture
def run(tmp_path, store, embeddings):
    """run(): one ingestion run over tmp_path, against what the fake store holds (or `indexed`)."""
    def go(indexed=None, settings=SETTINGS, folder=tmp_path):
        return ingest(folder, store, store.indexed() if indexed is None else indexed, settings, embeddings)

    return go


def test_new_files_are_chunked_and_stored(tmp_path, store, run):
    write(tmp_path, NOTES + "notes.md", "Feature X is deprecated. " * 20)
    report = run()
    stored = store.passages[NOTES + "notes.md"]
    assert report.added == [NOTES + "notes.md"]
    assert report.chunks_stored == len(stored) > 1
    assert all(c.metadata["embedding_model"] == FINGERPRINT and c.metadata["version"] == "1.0" for c in stored)
    assert store.deleted == []


def test_unchanged_files_are_skipped(tmp_path, embeddings, run):
    write(tmp_path, NOTES + "notes.md", "Same text.")
    run()
    report = run()
    assert report.unchanged == [NOTES + "notes.md"]
    assert embeddings.calls == 1


def test_changed_files_replace_their_old_chunks(tmp_path, store, run):
    write(tmp_path, NOTES + "notes.md", "Old text.")
    run()
    write(tmp_path, NOTES + "notes.md", "New text.")
    report = run()
    assert report.updated == [NOTES + "notes.md"]
    assert [c.page_content for c in store.passages[NOTES + "notes.md"]] == ["New text."]


def test_the_fingerprint_names_the_model_and_the_chunking():
    assert FINGERPRINT == f"{MODEL};chunks=v{CHUNKING_VERSION}/200/20"


@pytest.mark.parametrize("stored", [
    "older-model;chunks=v2/200/20",  # another embedding model
    "nomic-embed-text",  # chunks from before the fingerprint (chunking version 1): re-chunked once
    f"{MODEL};chunks=v{CHUNKING_VERSION - 1}/200/20",  # older chunking code
    f"{MODEL};chunks=v{CHUNKING_VERSION}/1000/150",  # other CHUNK_SIZE / CHUNK_OVERLAP
])
def test_a_model_or_chunking_change_reprocesses_the_file(tmp_path, store, run, stored):
    digest = write(tmp_path, "notes.md", "Same text.")
    report = run({"notes.md": (digest, stored)})
    assert report.updated == ["notes.md"]
    assert [c.metadata["embedding_model"] for c in store.passages["notes.md"]] == [FINGERPRINT]


def test_files_without_text_are_reported_not_stored(tmp_path, store, run):
    write(tmp_path, "blank.txt", "   ")
    report = run()
    assert report.no_text == ["blank.txt"]
    assert store.passages == {}


# Removing what is gone, and only that

def test_a_file_gone_from_a_folder_that_still_has_others_is_removed(tmp_path, store, run):
    write(tmp_path, NOTES + "a.md", "A")
    write(tmp_path, NOTES + "b.md", "B")
    run()
    (tmp_path / NOTES / "b.md").unlink()
    report = run()
    assert report.removed == store.deleted == [NOTES + "b.md"]
    assert report.kept == []


@pytest.fixture
def two_products(tmp_path, run):
    write(tmp_path, NOTES + "a.md", "A")
    write(tmp_path, "other/2.0/guide/b.md", "B")
    run()
    return tmp_path


def test_an_empty_documents_folder_removes_nothing(two_products, store, run, tmp_path_factory):
    report = run(folder=tmp_path_factory.mktemp("not-mounted"))
    assert (report.removed, store.deleted) == ([], [])
    assert report.kept == [NOTES + "a.md", "other/2.0/guide/b.md"]
    assert len(store.passages) == 2


def test_a_missing_documents_folder_stops_the_run(two_products, store, run):
    with pytest.raises(DocumentsFolderUnreadable):
        run(folder=two_products / "nowhere")
    assert store.deleted == [] and len(store.passages) == 2


def test_another_librarys_folder_removes_nothing(two_products, store, run, tmp_path_factory):
    """A wrong DOCUMENTS_DIR: it has documents, but not in the folders this index was built from."""
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    write(elsewhere, "third/3.0/guide/c.md", "C")
    report = run(folder=elsewhere)
    assert report.added == ["third/3.0/guide/c.md"] and report.removed == []
    assert len(store.passages) == 3


@pytest.mark.parametrize("empty_folder_left", [True, False])
def test_a_missing_or_empty_subfolder_removes_nothing(two_products, store, run, empty_folder_left):
    (two_products / "other/2.0/guide/b.md").unlink()
    if not empty_folder_left:
        for folder in ("other/2.0/guide", "other/2.0", "other"):
            (two_products / folder).rmdir()
    report = run()
    assert report.kept == ["other/2.0/guide/b.md"] and report.removed == []
    assert "other/2.0/guide/b.md" in store.passages


def test_an_incomplete_scan_removes_nothing_anywhere(two_products, store, run, monkeypatch):
    write(two_products, NOTES + "gone.md", "Gone")
    run()
    (two_products / NOTES / "gone.md").unlink()
    real = Path.iterdir

    def iterdir(self):
        if self.name == "other":
            raise PermissionError(13, "Access is denied", str(self))
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    report = run()
    assert report.removed == store.deleted == []
    assert report.kept == [NOTES + "gone.md", "other/2.0/guide/b.md"]

    monkeypatch.undo()
    assert run().removed == [NOTES + "gone.md"]  # the next complete scan catches up


def test_a_file_whose_details_cant_be_read_makes_the_scan_incomplete(two_products, store, run, monkeypatch):
    write(two_products, NOTES + "locked.md", "L")
    run()
    real = Path.stat

    def refuse(self, **kwargs):
        if self.name == "locked.md":
            raise PermissionError(13, "Access is denied", str(self))
        return real(self, **kwargs)

    monkeypatch.setattr(Path, "stat", refuse)
    report = run()
    assert report.kept == [NOTES + "locked.md"] and store.deleted == []


# One file's problem stays its own

def test_a_damaged_pdf_doesnt_stop_the_files_after_it(tmp_path, store, run):
    write(tmp_path, NOTES + "a.md", "A")
    write(tmp_path, NOTES + "b.pdf", b"%PDF-1.4 damaged")
    write(tmp_path, NOTES + "c.md", "C")
    report = run()
    assert report.added == [NOTES + "a.md", NOTES + "c.md"]
    assert report.failed == {NOTES + "b.pdf": UNREADABLE}


@pytest.mark.parametrize("text, reason", [("unembeddable", NOT_EMBEDDED), ("unstorable", NOT_STORED)])
def test_a_file_that_cant_be_embedded_or_stored_doesnt_stop_the_others(tmp_path, run, text, reason):
    write(tmp_path, NOTES + "a.md", text)
    write(tmp_path, NOTES + "b.md", "B")
    report = run()
    assert report.failed == {NOTES + "a.md": reason}
    assert report.added == [NOTES + "b.md"]


def test_a_file_that_cant_be_opened_doesnt_stop_the_others(tmp_path, run, monkeypatch):
    write(tmp_path, NOTES + "a.md", "A")
    write(tmp_path, NOTES + "b.md", "B")
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: real(self) if self.name != "a.md"
                        else (_ for _ in ()).throw(PermissionError("open elsewhere")))
    report = run()
    assert report.failed == {NOTES + "a.md": UNREADABLE} and report.added == [NOTES + "b.md"]


def test_an_outage_of_the_model_stops_the_run_at_once(tmp_path, embeddings, run):
    """Every file would fail the same way (and with a paid model, slowly): the run fails with the outage."""
    for name in "abc":
        write(tmp_path, f"{NOTES}{name}.md", name)
    embeddings.down = ConnectionError("model service stopped")
    with pytest.raises(ConnectionError):
        run()
    assert embeddings.calls == 1


def test_a_database_outage_stops_the_run(tmp_path, store, run):
    write(tmp_path, NOTES + "a.md", "A")
    store.error = ConnectionError("database stopped")
    with pytest.raises(ConnectionError):
        run()


# Earlier passages survive a failed update

@pytest.mark.parametrize("new, reason", [("unembeddable", NOT_EMBEDDED), ("unstorable", NOT_STORED)])
def test_a_failed_update_keeps_the_earlier_passages(tmp_path, store, run, new, reason):
    write(tmp_path, NOTES + "a.md", "Old text.")
    run()
    write(tmp_path, NOTES + "a.md", new)
    report = run()
    assert report.failed == {NOTES + "a.md": reason + EARLIER_KEPT}
    assert [c.page_content for c in store.passages[NOTES + "a.md"]] == ["Old text."]
    assert store.deleted == []

    write(tmp_path, NOTES + "a.md", "New text.")  # corrected: the next run picks it up
    assert run().updated == [NOTES + "a.md"]


def test_an_outage_or_a_file_without_text_keeps_the_earlier_passages(tmp_path, store, embeddings, run):
    write(tmp_path, NOTES + "a.md", "Old text.")
    run()
    write(tmp_path, NOTES + "a.md", "New text.")
    embeddings.down = ConnectionError("stopped")
    with pytest.raises(ConnectionError):
        run()
    embeddings.down = None
    write(tmp_path, NOTES + "a.md", " ")
    assert run().no_text == [NOTES + "a.md"]
    assert [c.page_content for c in store.passages[NOTES + "a.md"]] == ["Old text."]


def test_a_file_deleted_while_it_is_embedded_isnt_brought_back(tmp_path, store, embeddings, run, monkeypatch):
    write(tmp_path, NOTES + "a.md", "A")
    real = embeddings.embed_documents

    def delete_then_embed(texts):
        (tmp_path / NOTES / "a.md").unlink()
        return real(texts)

    monkeypatch.setattr(embeddings, "embed_documents", delete_then_embed)
    assert list(run().failed) == [NOTES + "a.md"]
    assert store.passages == {}


def test_the_pipeline_names_no_provider_or_model():
    source = Path(pipeline.__file__).read_text(encoding="utf-8").lower()
    assert [name for name in ("ollama", "voyage", "fastembed", "bge", "anthropic") if name in source] == []


@pytest.mark.parametrize("bad", ["\x00", "\ud835"])
def test_characters_postgresql_cant_store_are_dropped_from_pdf_text(tmp_path, store, run, monkeypatch, bad):
    class Page:
        def extract_text(self):
            return f"Hello{bad} world"

    monkeypatch.setattr("rag.ingestion.loaders.PdfReader", lambda path: type("Pdf", (), {"pages": [Page()]})())
    write(tmp_path, NOTES + "a.pdf", b"%PDF-1.4")
    run()
    assert [c.page_content for c in store.passages[NOTES + "a.pdf"]] == ["Hello world"]
