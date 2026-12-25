"""Live check of how ingestion writes: all or nothing per document, one run at a time, in the local Docker database.

Uses its own temporary table and made-up vectors: no embedding model or key. Run with: pytest -m integration
"""

import os
import subprocess
import sys

import psycopg
import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding

from rag.config import get_settings
from rag.database import indexed_files
from rag.ingestion.passages import IngestionRunning, PassagesRejected
from rag.providers import get_vector_store, open_passages
from rag.service import Services, run_ingest

pytestmark = pytest.mark.integration

LOCAL_DB = "postgresql://rag:rag_local_dev@127.0.0.1:5433/rag"
TABLE = "it_passages"
SOURCE = "acme/1.0/notes/a.md"


@pytest.fixture(params=[3, 7], ids=["model-a", "model-b"])  # any model, any vector size
def services(request):
    url = os.environ.get("DATABASE_URL", LOCAL_DB)

    def drop():
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {TABLE}")

    drop()
    settings = get_settings({"DATABASE_URL": url, "VECTOR_TABLE": TABLE, "HYBRID_SEARCH": "true"})
    embeddings = DeterministicFakeEmbedding(size=request.param)
    yield Services(settings=settings, store=get_vector_store(settings, embeddings), chat_model=None,
                   embeddings=embeddings)
    drop()


def contents(services):
    with psycopg.connect(services.settings.database_url) as conn:
        return [row[0] for row in conn.execute(f"SELECT content FROM {TABLE} ORDER BY content")]


def passages(*texts):
    return [Document(page_content=t, metadata={"source": SOURCE, "file_hash": "h", "page": None, "chunk": i})
            for i, t in enumerate(texts)]


def replace(services, *texts, vectors=None):
    docs = passages(*texts)
    with open_passages(services.settings) as store:
        store.replace(SOURCE, docs, vectors or services.embeddings.embed_documents([d.page_content for d in docs]))


def test_what_is_written_is_found_by_the_vector_store(services):
    replace(services, "Webtop is deprecated", "Use Smart View")
    [(found, distance)] = services.store.similarity_search_with_score("Use Smart View", k=1, filter={"source": SOURCE})
    assert found.page_content == "Use Smart View" and distance == pytest.approx(0, abs=1e-5)
    assert found.metadata["chunk"] == 1 and found.metadata["file_hash"] == "h"  # both kinds of metadata


def test_a_document_that_fails_half_way_keeps_its_earlier_passages(services):
    replace(services, "old 1", "old 2")
    size = len(services.embeddings.embed_query("x"))
    good, wrong_size = [0.5] * size, [0.5] * (size + 1)
    with pytest.raises(PassagesRejected):  # the first new passage was already sent
        replace(services, "new 1", "new 2", vectors=[good, wrong_size])
    with pytest.raises(PassagesRejected):
        replace(services, "new 1", "new \x00 2", vectors=[good, good])
    assert contents(services) == ["old 1", "old 2"]


def test_a_connection_lost_while_storing_leaves_the_earlier_passages(services):
    replace(services, "old 1", "old 2")
    with pytest.raises(psycopg.OperationalError):
        with open_passages(services.settings) as store:
            with psycopg.connect(services.settings.database_url, autocommit=True) as other:
                other.execute("SELECT pg_terminate_backend(%s)", (store._conn.info.backend_pid,))
            store.replace(SOURCE, passages("new"), services.embeddings.embed_documents(["new"]))
    assert contents(services) == ["old 1", "old 2"]
    with open_passages(services.settings):  # and the lock went with the connection
        pass


def test_a_second_run_is_refused_until_the_first_ends(services, tmp_path):
    (tmp_path / "a.md").write_text("Text", encoding="utf-8")
    with open_passages(services.settings):
        with pytest.raises(IngestionRunning):
            run_ingest(services, tmp_path)
        assert contents(services) == []
    assert run_ingest(services, tmp_path).added == ["a.md"]
    assert run_ingest(services, tmp_path).unchanged == ["a.md"]
    assert contents(services) == ["Text"]


def test_the_command_line_script_is_refused_too(services, tmp_path):
    """scripts/ingest.py in its own process, while this one (as the API would) is indexing."""
    (tmp_path / "a.md").write_text("Text", encoding="utf-8")
    code = ("import runpy, sys; from langchain_core.embeddings import DeterministicFakeEmbedding; import rag.service, rag.health;"
            f"rag.service.get_embeddings = lambda s: DeterministicFakeEmbedding(size={len(services.embeddings.embed_query('x'))});"
            "rag.health.check_services = lambda *a, **k: [];"
            "sys.argv = ['ingest.py']; runpy.run_path('scripts/ingest.py', run_name='__main__')")
    env = {**os.environ, "DATABASE_URL": services.settings.database_url, "VECTOR_TABLE": TABLE,
           "DOCUMENTS_DIR": str(tmp_path), "CHUNK_CONTEXT": "false"}  # whatever .env says

    def script():
        return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=90)

    with open_passages(services.settings):
        refused = script()
    assert refused.returncode == 1 and "Another indexing run is already in progress" in refused.stderr
    assert contents(services) == []
    done = script()
    assert done.returncode == 0, done.stderr
    assert contents(services) == ["Text"]


def test_a_run_over_a_folder_with_a_bad_file(services, tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 damaged")
    (tmp_path / "b.md").write_text("Good text", encoding="utf-8")
    report = run_ingest(services, tmp_path)
    assert list(report.failed) == ["a.pdf"] and report.added == ["b.md"]
    assert list(indexed_files(services.settings.database_url, TABLE)) == ["b.md"]
