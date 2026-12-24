from contextlib import contextmanager
from dataclasses import replace

import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from rag import service
from rag.config import get_settings
from rag.generation.prompts import NO_ANSWER
from rag.service import Services, ask, build_services, find_passages, run_ingest, sources_to_show

SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag", "VECTOR_TABLE": "chunks"})

PASSAGES = [
    (Document(page_content="Classic Desktop is deprecated.", metadata={"source": "acme/1.0/deprecated.md"}), 0.2),
    (Document(page_content="Use Acme Web instead.", metadata={"source": "acme/1.0/notes.md"}), 0.4),
]


class FakeStore:
    """Answers searches with fixed results and records what ingestion stores."""

    def __init__(self, results=()):
        self.results = list(results)
        self.searches = []
        self.added = []

    def similarity_search_with_score(self, query, k, filter):
        self.searches.append({"query": query, "k": k, "filter": filter})
        return self.results

    def replace(self, source, passages, vectors):
        self.added.extend(passages)

    def delete(self, source):
        pass


def services_with(store, *replies):
    chat_model = FakeListChatModel(responses=list(replies)) if replies else None
    return Services(settings=SETTINGS, store=store, chat_model=chat_model)


def test_build_services_wires_store_and_chat_model(monkeypatch):
    monkeypatch.setattr(service, "get_embeddings", lambda settings: "embeddings")
    monkeypatch.setattr(service, "get_vector_store", lambda settings, embeddings: f"store({embeddings})")
    monkeypatch.setattr(service, "get_chat_model", lambda settings: "chat model")
    monkeypatch.setattr(service, "get_keyword_search", lambda settings: "keyword search")
    built = build_services(SETTINGS)
    # With Ollama, follow-ups are rewritten by the answering model itself: no second model to load.
    assert built == Services(settings=SETTINGS, store="store(embeddings)", chat_model="chat model",
                             keyword_search="keyword search", rewrite_model="chat model", embeddings="embeddings")


def test_build_services_builds_a_rewrite_model_only_when_it_differs_or_with_follow_ups_on(monkeypatch):
    monkeypatch.setattr(service, "get_embeddings", lambda settings: "embeddings")
    monkeypatch.setattr(service, "get_vector_store", lambda settings, embeddings: "store")
    monkeypatch.setattr(service, "get_keyword_search", lambda settings: None)
    monkeypatch.setattr(service, "get_chat_model", lambda settings, **options: "chat model")
    monkeypatch.setattr(service, "get_rewrite_model", lambda settings: f"rewrite {settings.rewrite_model}")
    claude = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag",
                           "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"})
    assert build_services(claude).rewrite_model == "rewrite claude-haiku-5-5"
    assert build_services(replace(SETTINGS, rewrite_model="llama3.2:1b")).rewrite_model == "rewrite llama3.2:1b"
    assert build_services(replace(claude, follow_ups=False)).rewrite_model is None
    assert build_services(claude, with_chat_model=False).rewrite_model is None


def test_build_services_for_ingest_skips_the_chat_model(monkeypatch):
    monkeypatch.setattr(service, "get_embeddings", lambda settings: "embeddings")
    monkeypatch.setattr(service, "get_vector_store", lambda settings, embeddings: "store")

    def no_chat_model(settings):
        raise AssertionError("chat model should not be built")

    monkeypatch.setattr(service, "get_chat_model", no_chat_model)
    assert build_services(SETTINGS, with_chat_model=False).chat_model is None


def test_build_services_for_claude_adds_a_patient_comparison_model(monkeypatch):
    monkeypatch.setattr(service, "get_embeddings", lambda settings: "embeddings")
    monkeypatch.setattr(service, "get_vector_store", lambda settings, embeddings: "store")
    monkeypatch.setattr(service, "get_keyword_search", lambda settings: None)
    built_with = []

    def fake_chat_model(settings, **options):
        built_with.append(options)
        return f"chat model {options}"

    monkeypatch.setattr(service, "get_chat_model", fake_chat_model)
    claude = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag",
                           "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"})
    built = build_services(claude)
    assert built_with == [{}, {"timeout_seconds": 600, "max_retries": 1}]
    assert built.comparison_model == "chat model {'timeout_seconds': 600, 'max_retries': 1}"
    built_with.clear()
    assert build_services(SETTINGS).comparison_model is None  # Ollama: comparisons are listed without a model
    assert build_services(claude, with_chat_model=False).comparison_model is None
    assert built_with == [{}]


def test_run_ingest_compares_against_what_is_already_indexed(tmp_path, monkeypatch):
    """Under the lock: a run in another process can't store anything between the lookup and this run's own work."""
    (tmp_path / "acme" / "1.0" / "release-notes").mkdir(parents=True)
    (tmp_path / "acme" / "1.0" / "release-notes" / "notes.md").write_text("Feature X is new.", encoding="utf-8")
    lookups = []

    def fake_indexed_files(database_url, table):
        lookups.append((database_url, table, held[-1]))
        return {"acme/1.0/release-notes/old.md": ("hash", SETTINGS.embedding_model)}

    monkeypatch.setattr(service, "indexed_files", fake_indexed_files)
    store = FakeStore()
    held = []

    @contextmanager
    def fake_open_passages(settings):
        held.append(True)
        yield store
        held.append(False)

    monkeypatch.setattr(service, "open_passages", fake_open_passages)
    embeddings = DeterministicFakeEmbedding(size=3)
    report = run_ingest(replace(services_with(store), embeddings=embeddings), tmp_path)

    assert lookups == [(SETTINGS.database_url, "chunks", True)]
    assert held == [True, False]
    assert report.added == ["acme/1.0/release-notes/notes.md"]
    assert report.removed == ["acme/1.0/release-notes/old.md"]
    assert report.chunks_stored == len(store.added) == 1


def test_ask_answers_from_retrieved_passages():
    store = FakeStore(PASSAGES)
    result = ask(services_with(store, "Classic Desktop is deprecated [1]."), "What is deprecated?",
                 k=3, version="1.0", product="acme")
    assert result.text == "Classic Desktop is deprecated [1]."
    assert [doc.page_content for doc in result.sources] == ["Classic Desktop is deprecated.", "Use Acme Web instead."]
    assert [doc.metadata["distance"] for doc in result.sources] == [0.2, 0.4]
    # the passages asked for: no extra candidates, as PREFERRED_DOC_TYPE is off by default
    assert store.searches == [{"query": "What is deprecated?", "k": 3,
                               "filter": {"version": "1.0", "product": "acme"}}]


def release_notes_case(store_results_count: int = 8):
    """Guide passages closest, then a release-notes passage just behind them (the PostgreSQL question)."""
    guide = [(Document(page_content=f"Upgrade guide passage {i}.", metadata={"doc_type": "upgrade-guide"}),
              0.20 + i / 100) for i in range(store_results_count)]
    notes = (Document(page_content="Documentum provides options to use Postgres 13.x up to Postgres 15.x.",
                      metadata={"doc_type": "release-notes", "page": 5}), 0.29)
    return sorted([*guide, notes], key=lambda pair: pair[1])


def test_find_passages_keeps_places_for_release_notes():
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "PREFERRED_DOC_TYPE": "release-notes"})
    store = FakeStore(release_notes_case())
    docs = find_passages(Services(settings=settings, store=store, chat_model=None),
                         "Which PostgreSQL versions are supported?", k=5)
    assert len(docs) == 5
    assert [d.metadata["doc_type"] for d in docs].count("release-notes") == 1
    assert [d.metadata["distance"] for d in docs] == sorted(d.metadata["distance"] for d in docs)


def test_find_passages_without_a_preferred_type_is_plain_top_k():
    # off by default; duplicate removal (which also fetches more) switched off to see the plain search
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "DEDUPE_VERSIONS": "false"})
    store = FakeStore(release_notes_case())
    docs = find_passages(Services(settings=settings, store=store, chat_model=None), "Q?", k=5)
    assert [d.metadata["doc_type"] for d in docs] == ["upgrade-guide"] * 5
    assert store.searches[0]["k"] == 5


def test_find_passages_drops_cross_version_duplicates_only_without_a_version():
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "HYBRID_SEARCH": "false"})
    store = FakeStore(release_notes_case())
    services = Services(settings=settings, store=store, chat_model=None)
    find_passages(services, "Q?", k=3)
    find_passages(services, "Q?", k=3, version="1.0")
    assert [search["k"] for search in store.searches] == [12, 3]  # extra candidates only when versions can repeat


def test_ask_hides_sources_when_the_model_does_not_know():
    result = ask(services_with(FakeStore(PASSAGES), NO_ANSWER), "Unrelated?")
    assert result.text == NO_ANSWER
    assert result.sources == []
    assert len(result.retrieved) == len(PASSAGES)  # still known, for the question log


def test_ask_treats_a_citation_only_reply_as_no_answer():
    result = ask(services_with(FakeStore(PASSAGES), "[1]"), "Which version added a mobile app?")
    assert result.text == NO_ANSWER
    assert result.sources == []


def test_ask_with_nothing_retrieved_says_so_without_the_model():
    result = ask(services_with(FakeStore([]), "should not be used"), "Anything?")
    assert result.text == NO_ANSWER
    assert result.sources == []


def test_ask_needs_a_chat_model():
    with pytest.raises(ValueError, match="chat model"):
        ask(services_with(FakeStore(PASSAGES)), "Q?")


def test_sources_to_show():
    docs = [doc for doc, _ in PASSAGES]
    assert sources_to_show("X is deprecated [1].", docs) == docs
    assert sources_to_show(NO_ANSWER, docs) == []
    assert sources_to_show("Sorry. " + NO_ANSWER, docs) == []
    assert sources_to_show("Anything.", []) == []


# Hybrid search: the keyword search is used when HYBRID_SEARCH is on and the services have one.


class FakeHybridStore(FakeStore):
    """Also answers searches by vector, as PGVectorStore does for hybrid retrieval."""

    class Embeddings:
        def embed_query(self, text):
            return [0.1, 0.2]

    embeddings = Embeddings()

    def similarity_search_with_score_by_vector(self, embedding, k, filter):
        self.searches.append({"embedding": embedding, "k": k, "filter": filter})
        return self.results


def keyword_hits(*docs):
    calls = []

    def search(question, embedding, filters, limit):
        calls.append({"question": question, "embedding": embedding, "filters": filters, "limit": limit})
        return list(docs)

    return search, calls


def test_find_passages_merges_keyword_hits_when_hybrid_search_is_on():
    hit = Document(id="dfs", page_content="DFS is no longer installed with the server.",
                   metadata={"doc_type": "release-notes", "distance": 0.39})
    search, calls = keyword_hits(hit)
    store = FakeHybridStore(release_notes_case())
    services = Services(settings=SETTINGS, store=store, chat_model=None, keyword_search=search)
    docs = find_passages(services, "Is DFS installed?", k=5, version="1.0", product="acme")
    assert hit in docs and hit.metadata["found_by"] == "keyword"
    assert len(docs) == 5
    assert calls == [{"question": "Is DFS installed?", "embedding": [0.1, 0.2],
                      "filters": {"version": "1.0", "product": "acme"}, "limit": 20}]
    assert store.searches == [{"embedding": [0.1, 0.2], "k": 20, "filter": {"version": "1.0", "product": "acme"}}]


def test_find_passages_ignores_the_keyword_search_when_hybrid_search_is_off():
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "HYBRID_SEARCH": "false"})
    search, calls = keyword_hits()
    store = FakeStore(PASSAGES)
    find_passages(Services(settings=settings, store=store, chat_model=None, keyword_search=search), "Q?")
    assert calls == []
    assert store.searches[0]["query"] == "Q?"


def test_find_passages_defaults_to_three_passages():
    from rag.retrieval.search import DEFAULT_K

    assert DEFAULT_K == 3  # chosen from a live test: ~40% faster answers, same or better quality than 5
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "PREFERRED_DOC_TYPE": ""})
    store = FakeStore(release_notes_case())
    docs = find_passages(Services(settings=settings, store=store, chat_model=None), "Q?")
    assert len(docs) == 3
    assert store.searches[0]["k"] == 12  # no version: 4 candidates per passage, to drop cross-version duplicates


def test_ask_with_an_empty_sources_set_answers_i_dont_know_without_the_model():
    store = FakeStore(PASSAGES)
    services = Services(settings=SETTINGS, store=store, chat_model=FakeListChatModel(responses=[]))  # would fail
    result = ask(services, "What is deprecated?", sources=set())
    assert result.text == NO_ANSWER and result.sources == [] and result.retrieved == []
    assert store.searches == []


def test_ask_passes_doc_type_and_sources_to_retrieval():
    store = FakeStore(PASSAGES)
    ask(services_with(store, "Classic Desktop is deprecated [1]."), "Q?", doc_type="release-notes",
        sources={"acme/1.0/deprecated.md"})
    assert store.searches[0]["filter"] == {"doc_type": "release-notes",
                                           "source": {"$in": ["acme/1.0/deprecated.md"]}}


class FakeTagLists:
    def __init__(self, sources):
        self.sources = sources
        self.calls = []

    def sources_with_tags(self, selected):
        self.calls.append(selected)
        return self.sources


def test_tag_sources_resolves_only_chosen_values():
    from rag.service import tag_sources

    tags = FakeTagLists({"a.md"})
    assert tag_sources(tags, None) is None
    assert tag_sources(tags, {"module": []}) is None  # nothing chosen: no filter
    assert tag_sources(tags, {"module": [""]}) is None
    assert tags.calls == []
    assert tag_sources(tags, {"module": ["workflow"], "audience": []}) == {"a.md"}
    assert tags.calls == [{"module": ["workflow"]}]


def test_known_versions_in_master_order():
    from types import SimpleNamespace as NS

    from rag.service import known_versions

    class Tags(FakeTagLists):
        def categories(self):
            return [NS(key="product", values=[NS(code="x")]),
                    NS(key="version", values=[NS(code="16.10"), NS(code="16.9"), NS(code="20.2")])]

    assert known_versions(Tags(set())) == ["16.9", "16.10", "20.2"]


def test_prepare_changes_uses_documents_dir_and_fingerprint(monkeypatch, tmp_path):
    from rag.comparison.model import extraction_fingerprint

    settings = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag",
                             "DOCUMENTS_DIR": str(tmp_path), "EXTRACTION_MODEL": "claude-test"})
    seen = {}

    def fake_prepare(documents_dir, store, extractor, extracted_with, known, progress=None, sources=None):
        seen.update(dir=documents_dir, store=store, extractor=extractor, with_=extracted_with, known=known,
                    progress=progress, sources=sources)
        return ["result"]

    monkeypatch.setattr(service, "prepare", fake_prepare)
    store, extractor, progress = object(), object(), print
    assert service.prepare_changes(settings, store, extractor, ["16.9", "16.10"], progress) == ["result"]
    assert seen == {"dir": tmp_path, "store": store, "extractor": extractor,
                    "with_": extraction_fingerprint("claude-test"), "known": {"16.9", "16.10"},
                    "progress": progress, "sources": None}
    service.prepare_changes(settings, store, extractor, [], sources=["a.pdf"])
    assert seen["sources"] == {"a.pdf"}


def test_build_change_store_creates_tables(monkeypatch):
    created = []

    class FakeChangeStore:
        def __init__(self, url):
            self.url = url

        def create_tables(self):
            created.append(self.url)

    monkeypatch.setattr(service, "ChangeStore", FakeChangeStore)
    assert service.build_change_store(SETTINGS).url == SETTINGS.database_url
    assert created == [SETTINGS.database_url]


def _comparison_store():
    from rag.comparison.model import ChangeRow, PlatformRow

    def change(kind, version, subject, removed_in=None):
        return ChangeRow(f"content-management/{version}/release-notes/n.pdf", "content-management", version, kind,
                         "C", "Search", subject, f"{subject}.", 2, "quote", None, removed_in)

    class FakeChangeStore:
        def __init__(self):
            self.asked = []

        def prepared_versions(self, product):
            self.asked.append(("prepared", product))
            return {"22.4", "24.4"}

        def changes(self, product):
            self.asked.append(("changes", product))
            return [change("new", "22.4", "Facets"), change("discontinued", "24.4", "Old search", "24.4"),
                    change("new", "16.2", "Before the range")]

        def platforms(self, product, version):
            self.asked.append(("platforms", product, version))
            return [PlatformRow(f"content-management/{version}/release-notes/n.pdf", product, version, "database",
                                "SQL Server", "2016" if version == "16.2" else "2022", "", 9)]

    return FakeChangeStore()


class _RaisingModel(FakeListChatModel):
    def _call(self, *args, **kwargs):
        raise AssertionError("the model should not be called")


def test_compare_skips_model_for_ollama():
    from rag.comparison.question import ComparisonQuery

    store = _comparison_store()
    services = Services(settings=SETTINGS, store=FakeStore(), chat_model=_RaisingModel(responses=["x"]))
    query = ComparisonQuery(low="16.2", high="24.4", topic="", only=None)
    result, coverage = service.compare(services, store, query, "content-management",
                                       ["24.4", "16.2", "20.2", "22.4", "23.4"], present_notes={"22.4", "23.4", "24.4"},
                                       pending_versions={"24.4"})
    assert coverage.versions == ["20.2", "22.4", "23.4", "24.4"]
    assert coverage.prepared == ["22.4", "24.4"]
    assert coverage.missing_notes == ["20.2"] and coverage.not_prepared == ["23.4"] and coverage.pending == ["24.4"]
    assert result.text.startswith("Product: content-management. Covers 4 releases after 16.2 up to 24.4; no release notes: 20.2; "
                                  "not prepared yet: 23.4; re-extraction pending: 24.4")
    assert "## Removed" in result.text and "- Old search: Old search. (24.4) [1]" in result.text
    assert "Before the range" not in result.text
    assert [d.metadata["version"] for d in result.sources] == ["24.4", "22.4"]
    assert ("platforms", "content-management", "16.2") in store.asked
    assert ("platforms", "content-management", "24.4") in store.asked


def test_compare_writes_with_the_model_for_anthropic():
    from rag.comparison.question import ComparisonQuery

    settings = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag",
                             "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"})
    services = Services(settings=settings, store=FakeStore(), chat_model=_RaisingModel(responses=["x"]),
                        comparison_model=FakeListChatModel(responses=["Facets were added [2]."]))
    query = ComparisonQuery(low="16.2", high="24.4", topic="", only=None)
    result, _ = service.compare(services, _comparison_store(), query, "content-management",
                                ["16.2", "22.4", "24.4"], present_notes={"22.4", "24.4"}, pending_versions=set())
    assert result.text.endswith("Facets were added [1].")
    assert [d.metadata["version"] for d in result.sources] == ["22.4"]
    assert len(result.retrieved) == 2


def test_compare_with_nothing_prepared_reads_no_changes():
    from rag.comparison.answer import NOTHING_PREPARED
    from rag.comparison.question import ComparisonQuery

    store = _comparison_store()
    services = Services(settings=SETTINGS, store=FakeStore(), chat_model=_RaisingModel(responses=["x"]))
    query = ComparisonQuery(low="16.2", high="20.2", topic="", only=None)
    result, coverage = service.compare(services, store, query, "content-management", ["16.2", "20.2"],
                                       present_notes={"20.2"}, pending_versions=set())
    assert result.text == NOTHING_PREPARED.format(product="content-management ") and coverage.not_prepared == ["20.2"]
    assert [a[0] for a in store.asked] == ["prepared"]


def test_release_note_versions_from_the_library_records():
    from types import SimpleNamespace as Doc

    def doc(version, doc_type="release-notes", product="content-management", file_hash="h"):
        return Doc(source=f"{product}/{version}/{doc_type}/n.pdf", product=product, version=version,
                   doc_type=doc_type, file_hash=file_hash)

    documents = [doc("23.4"), doc("24.4", file_hash="new"), doc("16.2", "cs-release-notes"), doc("25.1"),
                 doc("24.1", "admin-guide"), doc("26.1", product="other")]
    prepared = {"content-management/23.4/release-notes/n.pdf": ("h", "now"),
                "content-management/24.4/release-notes/n.pdf": ("old", "now"),  # file changed
                "content-management/16.2/cs-release-notes/n.pdf": ("h", "before"),  # older settings
                "content-management/22.1/release-notes/n.pdf": ("h", "before")}  # no longer in the library
    present, pending = service.release_note_versions(documents, prepared, "now", "content-management")
    assert present == {"23.4", "24.4", "16.2", "16.4", "16.6", "16.7", "25.1"}
    assert pending == {"24.4", "16.2", "16.4", "16.6", "16.7"}
