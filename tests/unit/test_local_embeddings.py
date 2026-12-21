"""Open-source embeddings inside the app (EMBEDDING_PROVIDER=fastembed) and the chunk context header (CHUNK_CONTEXT).

No model is downloaded: a fake stands in for fastembed's model."""

import numpy as np
import pytest
from langchain_core.documents import Document

from rag import health, providers
from rag.config import get_settings
from rag.ingestion.chunking import document_line, split_documents
from rag.ingestion.pipeline import CHUNKING_VERSION, index_fingerprint
from rag.local_embeddings import LocalEmbeddings, prefixes
from rag.retrieval.search import _words


class FakeModel:
    def __init__(self):
        self.seen = []

    def embed(self, texts, batch_size=None):
        self.seen.append(list(texts))
        return (np.array([float(len(text)), 1.0], dtype=np.float32) for text in texts)


def loaded(model="BAAI/bge-small-en-v1.5"):
    embeddings = LocalEmbeddings(model)
    embeddings._model = FakeModel()
    return embeddings


def test_bge_questions_get_the_retrieval_instruction_and_passages_none():
    embeddings = loaded()
    embeddings.embed_query("What is DQL?")
    embeddings.embed_documents(["DQL is the query language."])
    assert embeddings._model.seen == [["Represent this sentence for searching relevant passages: What is DQL?"],
                                      ["DQL is the query language."]]


def test_nomic_prefixes_both_sides_and_unknown_models_get_none():
    assert prefixes("nomic-ai/nomic-embed-text-v1.5") == ("search_query: ", "search_document: ")
    assert prefixes("thenlper/gte-base") == ("", "")


def test_vectors_come_back_as_plain_float_lists():
    embeddings = loaded()
    assert embeddings.embed_documents(["ab", "abcd"]) == [[2.0, 1.0], [4.0, 1.0]]
    vector = embeddings.embed_query("x")
    assert isinstance(vector, list) and all(type(x) is float for x in vector)
    assert embeddings.embed_documents([]) == []


def test_the_model_is_not_loaded_until_first_used():
    embeddings = providers.get_embeddings(get_settings({"EMBEDDING_PROVIDER": "fastembed",
                                                        "EMBEDDING_CACHE_DIR": "C:/models", "EMBEDDING_THREADS": "2"}))
    assert isinstance(embeddings, LocalEmbeddings)
    assert (embeddings.model, embeddings.cache_dir, embeddings.threads) == ("BAAI/bge-base-en-v1.5", "C:/models", 2)
    assert embeddings._model is None


def test_settings_defaults_leave_everything_as_before():
    settings = get_settings({})
    assert (settings.chunk_context, settings.embedding_cache_dir, settings.embedding_threads) == (False, None, None)
    with pytest.raises(ValueError, match="EMBEDDING_THREADS"):
        get_settings({"EMBEDDING_THREADS": "-1"})


def test_the_fingerprint_changes_only_when_context_is_on():
    plain = get_settings({"EMBEDDING_PROVIDER": "voyage", "EMBEDDING_MODEL": "voyage-4"})
    assert index_fingerprint(plain) == f"voyage-4;chunks=v{CHUNKING_VERSION}/1000/150"  # existing indexes stay valid
    with_context = get_settings({"EMBEDDING_PROVIDER": "voyage", "EMBEDDING_MODEL": "voyage-4", "CHUNK_CONTEXT": "true"})
    assert index_fingerprint(with_context) == f"voyage-4;chunks=v{CHUNKING_VERSION}/1000/150/context"


PAGE = {"source": "documentum/26.4/developer-guide/DQL Reference Guide.pdf", "product": "documentum",
        "version": "26.4", "doc_type": "developer-guide", "page": 1}


def test_the_document_line_names_the_file_product_version_and_type():
    assert document_line(PAGE) == ("Document: DQL Reference Guide | Product: documentum | Version: 26.4 | "
                                   "Type: developer-guide")
    assert document_line({"source": "notes.md"}) == "Document: notes"


def test_chunks_start_with_the_document_line_only_with_context():
    pages = [Document(page_content="DQL selects objects from the repository. " * 30, metadata=PAGE)]
    plain = split_documents(pages, 500, 50)
    with_context = split_documents(pages, 500, 50, context=True)
    assert len(plain) == len(with_context) > 1
    assert not plain[0].page_content.startswith("Document:")
    for bare, labelled in zip(plain, with_context):
        assert labelled.page_content == f"{document_line(PAGE)}\n{bare.page_content}"


def test_duplicates_across_versions_ignore_the_document_line():
    body = "Section: 4 Upgrading\nStop the server before you upgrade it."
    old = f"Document: Guide 24.4 | Version: 24.4\n{body}"
    new = f"Document: Guide 26.4 | Version: 26.4\n{body}"
    assert _words(old) == _words(new) == _words(body)


def test_health_reports_fastembed_missing(monkeypatch):
    settings = get_settings({"EMBEDDING_PROVIDER": "fastembed", "VECTOR_STORE": "pgvector"})
    monkeypatch.setattr(health, "find_spec", lambda name: None if name == "fastembed" else object())
    monkeypatch.setattr(health, "_database_problems", lambda url: [])
    monkeypatch.setattr(health, "_ollama_problems", lambda url, models: [])
    problems = health.check_services(settings, need_chat_model=False)
    assert problems == ['The fastembed package is not installed. Run: pip install -e ".[local]"']
