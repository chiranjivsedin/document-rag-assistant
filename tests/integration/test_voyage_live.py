"""Live check: Voyage AI embeddings through the real pipeline, against the local Docker pgvector database.

Needs `docker compose up -d` and a VOYAGE_API_KEY (in .env); skipped without the key. Uses a few made-up passages
(a few hundred tokens of the free allowance per run) in its own table. Run with: pytest -m integration
"""

import os

import psycopg
import pytest
from langchain_core.documents import Document

from rag.config import get_settings
from rag.providers import get_embeddings, get_vector_store
from rag.retrieval.search import retrieve

pytestmark = pytest.mark.integration

LOCAL_DB = "postgresql://rag:rag_local_dev@127.0.0.1:5433/rag"
TABLE = "it_voyage_chunks"
VOYAGE_KEY = get_settings().voyage_api_key  # from .env or the environment

TIMEOUT = "The session ends 30 minutes after the user's last request; a warning appears 3 minutes before."


def _chunk(text, version, name="guide.md"):
    return Document(page_content=text, metadata={"source": f"acme/{version}/admin-guide/{name}", "product": "acme",
                                                 "version": version, "doc_type": "admin-guide",
                                                 "embedding_model": "voyage-4"})


@pytest.fixture(scope="module")
def store():
    if not VOYAGE_KEY:
        pytest.skip("VOYAGE_API_KEY is not set")
    db_url = os.environ.get("DATABASE_URL", LOCAL_DB)

    def drop():
        with psycopg.connect(db_url, autocommit=True) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {TABLE}")

    drop()
    settings = get_settings({"DATABASE_URL": db_url, "VECTOR_TABLE": TABLE, "EMBEDDING_PROVIDER": "voyage",
                             "VOYAGE_API_KEY": VOYAGE_KEY, "HYBRID_SEARCH": "false"})
    store = get_vector_store(settings, get_embeddings(settings))
    store.add_documents([
        _chunk(TIMEOUT, "22.4"),
        _chunk(TIMEOUT, "24.4"),
        _chunk(TIMEOUT, "26.4"),
        _chunk("Deleted items stay in the recycle bin until an administrator purges them.", "24.4", "bin.md"),
        _chunk("Workflow maps route a document through review and approval steps.", "24.4", "workflow.md"),
        _chunk("The search index is rebuilt every night at 02:00.", "26.4", "search.md"),
    ])
    yield store
    drop()


def test_voyage_vectors_have_1024_dimensions(store):
    assert len(store.embeddings.embed_query("dimension check")) == 1024


def test_the_answering_passage_comes_first(store):
    docs = retrieve(store, "How long until an idle session times out?", k=3)
    assert docs[0].page_content == TIMEOUT
    assert docs[0].metadata["distance"] <= docs[-1].metadata["distance"]


def test_a_paraphrased_question_still_finds_its_passage(store):
    docs = retrieve(store, "Where do things I delete go?", k=1, version="24.4")
    assert "recycle bin" in docs[0].page_content


def test_without_a_version_a_repeated_passage_counts_once_as_the_newest(store):
    docs = retrieve(store, "How long until an idle session times out?", k=3, dedupe_versions=True)
    copies = [d for d in docs if d.page_content == TIMEOUT]
    assert [d.metadata["version"] for d in copies] == ["26.4"]
    assert len({d.page_content for d in docs}) == len(docs) == 3  # three different passages


def test_a_version_filter_keeps_that_versions_copy(store):
    docs = retrieve(store, "How long until an idle session times out?", k=2, version="22.4", dedupe_versions=True)
    assert docs[0].page_content == TIMEOUT and docs[0].metadata["version"] == "22.4"
