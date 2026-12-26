import dataclasses
import json
import threading
import time
from pathlib import Path

import httpx
import ollama
import psycopg
import pytest
import sqlalchemy.exc
from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from rag.api import app as api
from rag.config import get_settings
from rag.generation.conversation import ConversationTurn
from rag.generation.llm import Answer
from rag.generation.prompts import NO_ANSWER
from rag.ingestion.loaders import DocumentsFolderUnreadable
from rag.ingestion.passages import IngestionRunning
from rag.ingestion.pipeline import IngestReport
from rag.service import Services

SETTINGS = get_settings({
    "DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag",
    "API_CORS_ORIGINS": "http://localhost:5173",
})
OLLAMA_DOWN = "Can't reach Ollama at http://127.0.0.1:11434. Is it running? Start Ollama, or check OLLAMA_BASE_URL."

PASSAGES = [
    (Document(page_content="Classic Desktop is deprecated in 1.0.",
              metadata={"source": "acme/1.0/deprecated-features/list.pdf", "product": "acme", "version": "1.0",
                        "doc_type": "deprecated-features", "page": 3, "chunk": 0}), 0.2134),
    (Document(page_content="Use Acme Web instead.",
              metadata={"source": "acme/1.0/release-notes/notes.md", "product": "acme", "version": "1.0",
                        "doc_type": "release-notes", "page": None, "chunk": 2}), 0.4),
]


class FakeChecks:
    """Stand-in for rag.health.check_services that records its calls."""

    def __init__(self):
        self.problems = []
        self.calls = []

    def __call__(self, settings, need_chat_model):
        self.calls.append((settings, need_chat_model))
        return list(self.problems)


class FakeStore:
    def __init__(self, results):
        self.results = results
        self.searches = []

    def similarity_search_with_score(self, query, k, filter):
        self.searches.append({"query": query, "k": k, "filter": filter})
        return self.results[:k]


@pytest.fixture(autouse=True)
def no_document_library(monkeypatch):
    """These tests cover the API without the document library (test_documents_api covers it). Ingestion then
    runs exactly as it did before the library existed, without updating document statuses."""
    def unavailable(settings):
        raise RuntimeError("no document library in these tests")

    monkeypatch.setattr(api, "build_library", unavailable)


@pytest.fixture(autouse=True)
def seeded_tag_lists(monkeypatch, fake_tags):
    """Every question reads the product list (which product it names): the seeded one, unless a test passes its own."""
    monkeypatch.setattr(api, "build_tags", lambda settings: fake_tags)


@pytest.fixture
def checks(monkeypatch):
    fake = FakeChecks()
    monkeypatch.setattr(api, "check_services", fake)
    return fake


def make_client(results=PASSAGES, reply="Classic Desktop is deprecated [1]."):
    store = FakeStore(list(results))
    services = Services(settings=SETTINGS, store=store, chat_model=FakeListChatModel(responses=[reply]))
    return TestClient(api.create_app(SETTINGS, services=services), raise_server_exceptions=False), store


@pytest.fixture
def client(checks):
    return make_client()[0]


def failing_ask(error):
    def ask(*args, **kwargs):
        raise error
    return ask


# --- /health ---------------------------------------------------------------------------------

def test_health_ok(client, checks):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok", "llm_model": "gemma3:4b", "embedding_model": "nomic-embed-text",
        "passages_per_question": 3, "problems": [],
    }
    assert checks.calls == [(SETTINGS, True)]  # both models are checked, as for ask.py


def test_health_reports_problems_with_503(client, checks):
    checks.problems = [OLLAMA_DOWN]
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["problems"] == [OLLAMA_DOWN]


# --- app skeleton ------------------------------------------------------------------------------

def test_exposed_endpoints(client):
    assert set(client.get("/openapi.json").json()["paths"]) == {
        "/health", "/chat", "/documents/ingest", "/documents/ingest/{job_id}",
        "/documents", "/documents/{document_id}", "/documents/{document_id}/file",
        "/documents/{document_id}/tags",
        "/tags", "/tags/categories", "/tags/categories/{key}/values", "/tags/values/{value_id}",
        "/comparison/status", "/comparison/prepare", "/comparison/prepare/{job_id}",
        "/architecture", "/auth/login", "/auth/logout", "/auth/me", "/auth/password",
        "/users", "/users/{user_id}", "/users/{user_id}/temporary-password",
    }
    assert client.get("/docs").status_code == 200


def test_unknown_path_is_a_json_404(client):
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_cors_allows_the_configured_origin_only(client):
    preflight = {"Access-Control-Request-Method": "POST"}
    allowed = client.options("/chat", headers={"Origin": "http://localhost:5173", **preflight})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    other = client.options("/chat", headers={"Origin": "http://evil.example", **preflight})
    assert "access-control-allow-origin" not in other.headers


def test_unexpected_errors_return_a_generic_500(checks):
    app = api.create_app(SETTINGS)

    @app.get("/boom")
    def boom():
        raise RuntimeError("could not connect with password secret")

    response = TestClient(app, raise_server_exceptions=False).get("/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}
    assert "secret" not in response.text


def test_create_app_reads_settings_when_none_given(monkeypatch):
    monkeypatch.setattr(api, "get_settings", lambda: SETTINGS)
    assert api.create_app().state.settings is SETTINGS


# --- POST /chat: success -----------------------------------------------------------------------

def test_chat_returns_answer_and_numbered_sources(checks):
    client, store = make_client()
    response = client.post("/chat", json={"question": "What is deprecated?"})
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "Classic Desktop is deprecated [1]."
    assert body["no_answer"] is False
    assert body["model"] == "gemma3:4b"
    assert body["model_used"] is True
    assert isinstance(body["elapsed_ms"], int) and body["elapsed_ms"] >= 0
    assert body["sources"] == [
        {"number": 1, "source": "acme/1.0/deprecated-features/list.pdf", "product": "acme", "version": "1.0",
         "doc_type": "deprecated-features", "page": 3, "distance": 0.2134,
         "excerpt": "Classic Desktop is deprecated in 1.0."},
        {"number": 2, "source": "acme/1.0/release-notes/notes.md", "product": "acme", "version": "1.0",
         "doc_type": "release-notes", "page": None, "distance": 0.4, "excerpt": "Use Acme Web instead."},
    ]
    # no k sent: 3 passages with Ollama; no version, so 4 candidates each, to drop cross-version duplicates
    assert store.searches == [{"query": "What is deprecated?", "k": 12, "filter": None}]
    assert checks.calls == [(SETTINGS, True)]


def test_chat_passes_filters_and_k(checks):
    client, store = make_client()
    response = client.post("/chat", json={"question": "  What is deprecated?  ", "product": " acme ",
                                          "version": "1.0", "k": 1})
    assert response.status_code == 200
    assert store.searches == [{"query": "What is deprecated?", "k": 1, "filter": {"version": "1.0", "product": "acme"}}]
    assert len(response.json()["sources"]) == 1  # k is still the number of sources


def test_chat_empty_filters_mean_no_filter(checks):
    client, store = make_client()
    client.post("/chat", json={"question": "Q?", "product": "", "version": "  "})
    assert store.searches[0]["filter"] is None


def test_chat_excerpt_is_the_whole_passage(checks):
    # Previews used to stop after 300 characters, mid-sentence, so the evidence couldn't be checked.
    passage = "Basic authentication for the REST API is deprecated in 1.0. " * 16 + "Use token authentication instead."
    client, _ = make_client(results=[(Document(page_content=passage, metadata={"source": "a.md"}), 0.1)])
    source = client.post("/chat", json={"question": "Q?"}).json()["sources"][0]
    assert source["excerpt"] == passage
    assert source["product"] is None and source["page"] is None


def test_chat_citation_only_reply_is_no_answer(checks):
    client, _ = make_client(reply="[1]")
    body = client.post("/chat", json={"question": "Which version added a mobile app?"}).json()
    assert body["answer"] == NO_ANSWER
    assert body["no_answer"] is True
    assert body["sources"] == []


def test_chat_not_stated_reply_is_no_answer(checks):
    # On-topic passages without the fact: the model said so in its own words instead of the exact reply.
    client, _ = make_client(reply="The release date of 2.0 is not stated in the passages [1].")
    body = client.post("/chat", json={"question": "What is the release date of 2.0?", "version": "2.0"}).json()
    assert body["answer"] == NO_ANSWER
    assert body["no_answer"] is True
    assert body["sources"] == []


def test_chat_repeated_citations_are_collapsed(checks):
    client, _ = make_client(reply="Classic Desktop is deprecated [1][1].")
    body = client.post("/chat", json={"question": "What is deprecated?"}).json()
    assert body["answer"] == "Classic Desktop is deprecated [1]."
    assert [source["number"] for source in body["sources"]] == [1, 2]


def test_chat_with_nothing_retrieved(checks):
    client, _ = make_client(results=[], reply="the model should not be called")
    body = client.post("/chat", json={"question": "Anything?", "version": "9.9"}).json()
    assert body["answer"] == NO_ANSWER
    assert body["no_answer"] is True
    assert body["sources"] == []


def test_chat_when_the_model_does_not_know(checks):
    client, _ = make_client(reply=NO_ANSWER)
    body = client.post("/chat", json={"question": "Unrelated?"}).json()
    assert body["answer"] == NO_ANSWER
    assert body["no_answer"] is True
    assert body["sources"] == []


# --- POST /chat: validation (422) --------------------------------------------------------------

@pytest.mark.parametrize("payload", [
    {},
    {"question": ""},
    {"question": "   "},
    {"question": "x" * 2001},
    {"question": 42},
    {"question": "Q?", "k": 0},
    {"question": "Q?", "k": 21},
    {"question": "Q?", "k": "five"},
    {"question": "Q?", "version": "v" * 101},
    {"question": "Q?", "versoin": "1.0"},
])
def test_chat_rejects_invalid_input(client, checks, payload):
    response = client.post("/chat", json=payload)
    assert response.status_code == 422
    assert checks.calls == []  # rejected before any service is touched


def test_chat_accepts_the_limits(checks):
    client, _ = make_client()
    assert client.post("/chat", json={"question": "x" * 2000, "k": 20}).status_code == 200
    assert client.post("/chat", json={"question": "Q?", "k": 1}).status_code == 200


# --- POST /chat: conversation history (follow-up questions) -------------------------------------

TURN = {"question": "What is deprecated in 24.4?", "answer": "Classic Desktop is deprecated [1]."}


@pytest.mark.parametrize("history", [
    [TURN] * 5,                                           # more than the last 4 turns
    [{"question": "", "answer": "A."}],                    # empty question
    [{"question": "Q?", "answer": "   "}],                # empty answer
    [{"question": "x" * 2001, "answer": "A."}],            # question over the question limit
    [{"question": "Q?", "answer": "x" * 4001}],            # answer over 4,000 characters
    [{"question": "Q?"}],                                 # answer missing
    [{**TURN, "sources": []}],                            # a field we don't take
    "What is deprecated?",                                # not a list of turns
])
def test_chat_rejects_invalid_history(client, checks, history):
    response = client.post("/chat", json={"question": "And in 23.4?", "history": history})
    assert response.status_code == 422
    assert checks.calls == []


def test_chat_accepts_history_at_its_limits(checks):
    client, _ = make_client()
    turn = {"question": "x" * 2000, "answer": "y" * 4000}
    assert client.post("/chat", json={"question": "And in 23.4?", "history": [turn] * 4}).status_code == 200
    assert client.post("/chat", json={"question": "Q?", "history": []}).status_code == 200
    assert client.post("/chat", json={"question": "Q?", "history": None}).status_code == 200


def test_chat_passes_the_history_on(checks, monkeypatch):
    seen = {}

    def fake_ask(services, question, **kwargs):
        seen.update(kwargs, question=question)
        return Answer(text="Classic Desktop is deprecated [1].", sources=[PASSAGES[0][0]], retrieved=[PASSAGES[0][0]])

    monkeypatch.setattr(api, "ask", fake_ask)
    client, _ = make_client()
    assert client.post("/chat", json={"question": "And in 23.4?", "history": [TURN]}).status_code == 200
    assert seen["question"] == "And in 23.4?"
    assert seen["history"] == [ConversationTurn(question=TURN["question"], answer=TURN["answer"])]
    assert client.post("/chat", json={"question": "Q?"}).status_code == 200
    assert seen["history"] == []  # no history: as before


# --- POST /chat: follow-up questions are rewritten into complete ones ----------------------------

class RewriteModel(FakeListChatModel):
    """The rewrite model: answers with its responses in turn and records each prompt; `error` makes it fail."""

    prompts: list = []
    error: Exception | None = None

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        self.prompts.append(messages)
        if self.error is not None:
            raise self.error
        return super()._call(messages, stop, run_manager, **kwargs)


def rewriter(*replies, error=None):
    return RewriteModel(responses=list(replies) or ["unused"], prompts=[], error=error)


def follow_up_client(rewrite, fake_tags=None, settings=SETTINGS, reply="Classic Desktop is deprecated [1]."):
    store = FakeStore(list(PASSAGES))
    services = Services(settings=settings, store=store, chat_model=FakeListChatModel(responses=[reply]),
                        rewrite_model=rewrite)
    app = api.create_app(settings, services=services, tags=fake_tags)
    return TestClient(app, raise_server_exceptions=False), store


DEPRECATED_244 = {"question": "What is deprecated in Content Management 24.4?",
                  "answer": "Classic Desktop is deprecated in 24.4 [1]."}


def test_a_follow_up_is_searched_as_the_complete_question(checks, fake_tags):
    rewrite = rewriter("What is deprecated in Content Management 23.4?")
    client, store = follow_up_client(rewrite, fake_tags)
    response = client.post("/chat", json={"question": "And in 23.4?", "history": [DEPRECATED_244]})
    assert response.status_code == 200
    assert response.json()["standalone_question"] == "What is deprecated in Content Management 23.4?"
    assert [search["query"] for search in store.searches] == ["What is deprecated in Content Management 23.4?"]
    assert len(rewrite.prompts) == 1


def test_a_first_question_is_not_rewritten(checks, fake_tags):
    rewrite = rewriter("should not be used")
    client, store = follow_up_client(rewrite, fake_tags)
    response = client.post("/chat", json={"question": "What is deprecated?"})
    assert response.json()["standalone_question"] is None
    assert store.searches[0]["query"] == "What is deprecated?"
    assert rewrite.prompts == []


def test_a_failed_rewrite_still_answers_the_question_as_asked(checks, fake_tags):
    client, store = follow_up_client(rewriter(error=TimeoutError("slow")), fake_tags)
    response = client.post("/chat", json={"question": "And in 23.4?", "history": [DEPRECATED_244]})
    assert response.status_code == 200
    assert response.json()["standalone_question"] is None
    assert store.searches[0]["query"] == "And in 23.4?"


def test_a_follow_up_the_model_answered_is_searched_with_the_question_it_is_about(checks, two_products):
    # gemma3:4b repeated the earlier answer instead of rewriting the question.
    history = [{"question": "How do I install Content Management 24.4?", "answer": "Stop all services [1].",
                "products": ["content-management"]}]
    body, store = ask_about(two_products, "What are the prerequisites?",
                            rewriter("To install Content Management 24.4, you must stop all services."), history=history)
    searched = "What are the prerequisites? (about: How do I install Content Management 24.4?)"
    assert store.searches[0]["query"] == body["standalone_question"] == searched
    assert store.searches[0]["filter"] == {"product": "content-management", "version": "24.4"}


def test_the_question_a_follow_up_is_about_never_makes_it_a_comparison(checks, two_products):
    history = [{"question": "What changed in Content Management between 23.4 and 24.4?", "answer": "Search [1]."}]
    body, store = ask_about(two_products, "What are the prerequisites?", rewriter("Search was changed."),
                            history=history)
    assert body["comparison"] is None and body["standalone_question"] is None
    assert store.searches[0]["query"] == "What are the prerequisites?"


def test_the_filters_chosen_still_apply_to_a_rewritten_question(checks, fake_tags):
    client, store = follow_up_client(rewriter("What is deprecated in Content Management 23.4?"), fake_tags)
    client.post("/chat", json={"question": "And in 23.4?", "history": [DEPRECATED_244], "version": "24.4",
                               "product": "content-management"})
    assert store.searches[0]["filter"] == {"version": "24.4", "product": "content-management"}


def test_a_product_from_the_master_list_that_appears_from_nowhere_is_refused(checks, fake_tags):
    # Documentum is in the master Product list, but in neither the question nor the conversation.
    fake_tags.add_value("product", "documentum", "Documentum")
    client, store = follow_up_client(rewriter("What is deprecated in Documentum 23.4?"), fake_tags)
    response = client.post("/chat", json={"question": "And in 23.4?", "history": [DEPRECATED_244]})
    assert response.json()["standalone_question"] is None
    assert store.searches[0]["query"] == "And in 23.4?"


def test_a_question_fails_rather_than_searching_every_product_when_the_lists_cant_be_read(checks, fake_tags):
    fake_tags.fail_on["categories"] = psycopg.OperationalError("connection refused")
    client, store = follow_up_client(rewriter("What is deprecated in Content Management 23.4?"), fake_tags)
    for body in ({"question": "What is deprecated in Documentum?"},
                 {"question": "And in 23.4?", "history": [DEPRECATED_244]}):
        response = client.post("/chat", json=body)
        assert response.status_code == 503 and "refused" not in response.text
    assert store.searches == []


def test_follow_ups_off_means_no_rewrite(checks, fake_tags):
    from dataclasses import replace

    rewrite = rewriter("What is deprecated in Content Management 23.4?")
    client, store = follow_up_client(rewrite, fake_tags, settings=replace(SETTINGS, follow_ups=False))
    response = client.post("/chat", json={"question": "And in 23.4?", "history": [DEPRECATED_244]})
    assert response.json()["standalone_question"] is None
    assert rewrite.prompts == []


def test_the_question_log_keeps_the_question_as_asked_and_its_rewrite(tmp_path, checks, fake_tags):
    from dataclasses import replace

    log = tmp_path / "questions.jsonl"
    settings = replace(SETTINGS, question_log=str(log))
    client, _ = follow_up_client(rewriter("What is deprecated in Content Management 23.4?"), fake_tags,
                                 settings=settings)
    client.post("/chat", json={"question": "And in 23.4?", "history": [DEPRECATED_244]})
    client.post("/chat", json={"question": "What is new?"})
    follow_up, first = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert (follow_up["question"], follow_up["standalone_question"], follow_up["history_turns"]) == (
        "And in 23.4?", "What is deprecated in Content Management 23.4?", 1)
    assert (first["standalone_question"], first["history_turns"]) == (None, 0)


# --- POST /chat: errors ------------------------------------------------------------------------

def test_chat_503_when_services_are_down(client, checks, monkeypatch):
    checks.problems = [OLLAMA_DOWN]
    monkeypatch.setattr(api, "ask", failing_ask(AssertionError("ask should not run")))
    response = client.post("/chat", json={"question": "Q?"})
    assert response.status_code == 503
    assert response.json() == {"detail": OLLAMA_DOWN}


@pytest.mark.parametrize("error", [
    ConnectionError("Failed to connect to Ollama."),
    ConnectionRefusedError("Connect call failed ('127.0.0.1', 5433)"),
    psycopg.OperationalError("connection to 127.0.0.1 failed: password secret"),
    sqlalchemy.exc.OperationalError("SELECT 1", {}, Exception("server closed the connection")),
])
def test_chat_503_when_a_backend_drops_mid_request(client, checks, monkeypatch, error):
    monkeypatch.setattr(api, "ask", failing_ask(error))
    response = client.post("/chat", json={"question": "Q?"})
    assert response.status_code == 503
    assert response.json() == {"detail": "A model service or the database stopped responding. Check GET /health."}


def test_chat_502_passes_on_ollamas_reason(client, checks, monkeypatch):
    error = ollama.ResponseError('{"error":"model requires more system memory (4.0 GiB) than is available (3.4 GiB)"}', 500)
    monkeypatch.setattr(api, "ask", failing_ask(error))
    response = client.post("/chat", json={"question": "Q?"})
    assert response.status_code == 502
    assert response.json() == {
        "detail": "The model service failed: model requires more system memory (4.0 GiB) than is available (3.4 GiB)"
    }


def test_chat_502_on_a_broken_model_connection(client, checks, monkeypatch):
    monkeypatch.setattr(api, "ask", failing_ask(httpx.ReadTimeout("timed out reading from 127.0.0.1:11434")))
    response = client.post("/chat", json={"question": "Q?"})
    assert response.status_code == 502
    assert response.json() == {"detail": "The model service failed: ReadTimeout"}


def test_chat_500_hides_unexpected_errors(client, checks, monkeypatch):
    monkeypatch.setattr(api, "ask", failing_ask(RuntimeError("bug near postgresql://rag:secret@db")))
    response = client.post("/chat", json={"question": "Q?"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}
    assert "secret" not in response.text


# --- POST /chat: question log (QUESTION_LOG) -----------------------------------------------------

def logged_client(tmp_path, reply="Classic Desktop is deprecated [1]."):
    path = tmp_path / "questions.jsonl"
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "QUESTION_LOG": str(path)})
    services = Services(settings=settings, store=FakeStore(list(PASSAGES)),
                        chat_model=FakeListChatModel(responses=[reply]))
    return TestClient(api.create_app(settings, services=services), raise_server_exceptions=False), path


def logged(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_chat_logs_an_answer_with_its_passages(tmp_path, checks):
    client, path = logged_client(tmp_path)
    body = client.post("/chat", json={"question": " What is deprecated? ", "version": "1.0", "k": 2}).json()
    [entry] = logged(path)
    assert {key: entry[key] for key in ("question", "product", "version", "k", "outcome", "status", "answer",
                                         "error", "model")} == {
        "question": "What is deprecated?", "product": None, "version": "1.0", "k": 2, "outcome": "answered",
        "status": 200, "answer": "Classic Desktop is deprecated [1].", "error": None, "model": "gemma3:4b"}
    assert entry["elapsed_ms"] == body["elapsed_ms"]
    assert [(p["n"], p["source"], p["cited"]) for p in entry["passages"]] == [
        (1, "acme/1.0/deprecated-features/list.pdf", True), (2, "acme/1.0/release-notes/notes.md", False)]


def test_chat_logs_the_passages_of_an_i_dont_know_reply(tmp_path, checks):
    client, path = logged_client(tmp_path, reply=NO_ANSWER)
    assert client.post("/chat", json={"question": "Unrelated?"}).json()["sources"] == []  # hidden from users
    [entry] = logged(path)
    assert entry["outcome"] == "no_answer"
    assert len(entry["passages"]) == 2  # but kept in the log, to see why it found nothing


def test_chat_logs_unavailable_services(tmp_path, checks):
    client, path = logged_client(tmp_path)
    checks.problems = [OLLAMA_DOWN]
    assert client.post("/chat", json={"question": "Q?"}).status_code == 503
    [entry] = logged(path)
    assert (entry["outcome"], entry["status"], entry["error"], entry["answer"]) == ("unavailable", 503, OLLAMA_DOWN, None)


def test_chat_logs_a_model_failure(tmp_path, checks, monkeypatch):
    client, path = logged_client(tmp_path)
    monkeypatch.setattr(api, "ask", failing_ask(httpx.ReadTimeout("timed out")))
    assert client.post("/chat", json={"question": "Q?"}).status_code == 502
    [entry] = logged(path)
    assert (entry["outcome"], entry["status"], entry["error"]) == ("error", 502, "The model service failed: ReadTimeout")


def test_chat_logs_only_the_type_of_an_unexpected_error(tmp_path, checks, monkeypatch):
    client, path = logged_client(tmp_path)
    monkeypatch.setattr(api, "ask", failing_ask(RuntimeError("bug near postgresql://rag:secret@db")))
    assert client.post("/chat", json={"question": "Q?"}).status_code == 500
    [entry] = logged(path)
    assert (entry["outcome"], entry["status"], entry["error"]) == ("error", 500, "RuntimeError")
    assert "secret" not in path.read_text(encoding="utf-8")


def test_chat_writes_no_log_by_default(tmp_path, checks, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client, _ = make_client()  # SETTINGS has no QUESTION_LOG
    assert client.post("/chat", json={"question": "Q?"}).status_code == 200
    assert list(tmp_path.iterdir()) == []


# --- POST /chat: services built lazily ---------------------------------------------------------

def test_services_are_built_once_on_first_use(checks, monkeypatch):
    builds = []

    def build(settings):
        builds.append(settings)
        return Services(settings=settings, store=FakeStore(PASSAGES), chat_model=FakeListChatModel(responses=["A [1]."]))

    monkeypatch.setattr(api, "build_services", build)
    client = TestClient(api.create_app(SETTINGS))
    assert builds == []  # nothing is built at startup
    client.get("/health")
    assert builds == []
    assert client.post("/chat", json={"question": "Q?"}).status_code == 200
    assert client.post("/chat", json={"question": "Q?"}).status_code == 200
    assert builds == [SETTINGS]


def test_a_failed_build_is_retried_on_the_next_request(checks, monkeypatch):
    attempts = []

    def build(settings):
        attempts.append(1)
        if len(attempts) == 1:
            raise psycopg.OperationalError("connection timeout expired")
        return Services(settings=settings, store=FakeStore(PASSAGES), chat_model=FakeListChatModel(responses=["A [1]."]))

    monkeypatch.setattr(api, "build_services", build)
    client = TestClient(api.create_app(SETTINGS), raise_server_exceptions=False)
    assert client.post("/chat", json={"question": "Q?"}).status_code == 503
    assert client.post("/chat", json={"question": "Q?"}).status_code == 200
    assert len(attempts) == 2


# --- POST /documents/ingest and GET /documents/ingest/{job_id} ---------------------------------

REPORT = IngestReport(added=["acme/2.0/release-notes/notes.md"], updated=["acme/1.0/release-notes/notes.md"],
                      unchanged=["acme/1.0/deprecated-features/list.md"], removed=["acme/0.9/old.md"],
                      no_text=["acme/2.0/scan.pdf"], failed={"acme/2.0/bad.pdf": "Damaged."},
                      kept=["other/1.0/notes/away.md"], chunks_stored=4)
EMBEDDING_MODEL_MISSING = ollama.ResponseError('{"error": "model nomic-embed-text not found"}', 404)


class FakeIngest:
    """Stand-in for rag.service.run_ingest; can hold a job 'running' until released."""

    def __init__(self, result=REPORT, hold=False):
        self.result = result
        self.calls = []
        self.release = threading.Event()
        if not hold:
            self.release.set()

    def __call__(self, services, documents_dir):
        self.calls.append((services, documents_dir))
        self.release.wait(timeout=5)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def docs_settings(tmp_path):
    return get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag", "DOCUMENTS_DIR": str(tmp_path)})


def ingest_client(settings, monkeypatch, fake):
    monkeypatch.setattr(api, "run_ingest", fake)
    services = Services(settings=settings, store=FakeStore([]), chat_model=None)
    return TestClient(api.create_app(settings, services=services), raise_server_exceptions=False), services


def wait_until_finished(client, job_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    while True:
        body = client.get(f"/documents/ingest/{job_id}").json()
        if body["status"] != "running" or time.monotonic() > deadline:
            return body
        time.sleep(0.01)


def test_ingest_starts_a_job_and_reports_success(checks, docs_settings, monkeypatch):
    fake = FakeIngest()
    client, services = ingest_client(docs_settings, monkeypatch, fake)
    response = client.post("/documents/ingest")
    assert response.status_code == 202
    started = response.json()
    assert started["status"] == "running"
    assert response.headers["location"] == f"/documents/ingest/{started['job_id']}"

    body = wait_until_finished(client, started["job_id"])
    assert body["status"] == "succeeded"
    assert body["error"] is None
    assert body["finished_at"] >= body["started_at"]
    assert body["report"] == {
        "added": ["acme/2.0/release-notes/notes.md"], "updated": ["acme/1.0/release-notes/notes.md"],
        "unchanged": ["acme/1.0/deprecated-features/list.md"], "removed": ["acme/0.9/old.md"],
        "no_text": ["acme/2.0/scan.pdf"], "failed": [{"source": "acme/2.0/bad.pdf", "reason": "Damaged."}],
        "kept": ["other/1.0/notes/away.md"], "chunks_stored": 4,
    }
    assert fake.calls == [(services, Path(docs_settings.documents_dir))]
    assert checks.calls == [(docs_settings, False)]  # ingest needs only the embedding model, as for ingest.py


def test_polling_shows_running_until_the_job_finishes(checks, docs_settings, monkeypatch):
    fake = FakeIngest(hold=True)
    client, _ = ingest_client(docs_settings, monkeypatch, fake)
    job_id = client.post("/documents/ingest").json()["job_id"]
    running = client.get(f"/documents/ingest/{job_id}").json()
    assert running["status"] == "running"
    assert running["finished_at"] is None and running["report"] is None and running["error"] is None
    fake.release.set()
    assert wait_until_finished(client, job_id)["status"] == "succeeded"


def test_second_ingest_while_one_runs_is_409(checks, docs_settings, monkeypatch):
    fake = FakeIngest(hold=True)
    client, _ = ingest_client(docs_settings, monkeypatch, fake)
    first = client.post("/documents/ingest").json()["job_id"]
    conflict = client.post("/documents/ingest")
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "An ingestion job is already running.", "job_id": first}

    fake.release.set()
    wait_until_finished(client, first)
    again = client.post("/documents/ingest")
    assert again.status_code == 202
    assert again.json()["job_id"] != first
    assert len(fake.calls) == 2


def test_concurrent_ingest_requests_start_one_job(checks, docs_settings, monkeypatch):
    fake = FakeIngest(hold=True)
    client, _ = ingest_client(docs_settings, monkeypatch, fake)
    barrier = threading.Barrier(8)
    statuses = []

    def post():
        barrier.wait()  # all requests arrive at the same moment
        statuses.append(client.post("/documents/ingest").status_code)

    threads = [threading.Thread(target=post) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    fake.release.set()
    assert sorted(statuses) == [202] + [409] * 7
    assert len(fake.calls) == 1


UNAVAILABLE = "A model service or the database stopped responding. Check GET /health."


@pytest.mark.parametrize("error, message", [
    (ConnectionError("Failed to connect to Ollama."), UNAVAILABLE),
    (psycopg.OperationalError("password secret rejected"), UNAVAILABLE),
    (EMBEDDING_MODEL_MISSING, "The model service failed: model nomic-embed-text not found"),
    (IngestionRunning(), "Another indexing run is already in progress (for example scripts/ingest.py). "
                         "Try again when it has finished."),
    (RuntimeError("bug near postgresql://rag:secret@db"), "Ingestion failed unexpectedly; see the server log."),
    # The documents folder can't be listed: not reported as Ollama or the database being down
    (DocumentsFolderUnreadable("The documents folder C:\\secret\\docs can't be read: Access is denied"),
     "Ingestion failed unexpectedly; see the server log."),
])
def test_failed_job_reports_a_safe_message(checks, docs_settings, monkeypatch, error, message):
    client, _ = ingest_client(docs_settings, monkeypatch, FakeIngest(result=error))
    job_id = client.post("/documents/ingest").json()["job_id"]
    body = wait_until_finished(client, job_id)
    assert body["status"] == "failed"
    assert body["error"] == message
    assert body["report"] is None and body["finished_at"] is not None
    assert "secret" not in client.get(f"/documents/ingest/{job_id}").text
    assert client.post("/documents/ingest").status_code == 202  # a failed job doesn't block the next one


def test_ingest_503_when_services_are_down(checks, docs_settings, monkeypatch):
    checks.problems = [OLLAMA_DOWN]
    fake = FakeIngest()
    client, _ = ingest_client(docs_settings, monkeypatch, fake)
    response = client.post("/documents/ingest")
    assert response.status_code == 503
    assert response.json() == {"detail": OLLAMA_DOWN}
    assert fake.calls == []
    checks.problems = []
    assert client.post("/documents/ingest").status_code == 202  # no job was left behind


def test_ingest_500_when_documents_folder_is_missing(checks, tmp_path, monkeypatch):
    settings = get_settings({"DOCUMENTS_DIR": str(tmp_path / "missing")})
    fake = FakeIngest()
    client, _ = ingest_client(settings, monkeypatch, fake)
    response = client.post("/documents/ingest")
    assert response.status_code == 500
    assert response.json() == {"detail": "The documents folder (DOCUMENTS_DIR) doesn't exist on the server."}
    assert fake.calls == []


def test_ingest_only_uses_the_configured_folder(checks, docs_settings, monkeypatch):
    fake = FakeIngest()
    client, _ = ingest_client(docs_settings, monkeypatch, fake)
    response = client.post("/documents/ingest?documents_dir=C:/Windows", json={"documents_dir": "C:/Windows"})
    wait_until_finished(client, response.json()["job_id"])
    assert [documents_dir for _, documents_dir in fake.calls] == [Path(docs_settings.documents_dir)]


def test_unknown_job_is_404(client):
    response = client.get("/documents/ingest/no-such-job")
    assert response.status_code == 404
    assert response.json()["detail"].startswith("Unknown ingestion job.")


def test_ingest_builds_services_lazily(checks, docs_settings, monkeypatch):
    builds = []

    def build(settings):
        builds.append(settings)
        return Services(settings=settings, store=FakeStore([]), chat_model=None)

    monkeypatch.setattr(api, "build_services", build)
    monkeypatch.setattr(api, "run_ingest", FakeIngest())
    client = TestClient(api.create_app(docs_settings))
    assert builds == []
    wait_until_finished(client, client.post("/documents/ingest").json()["job_id"])
    assert builds == [docs_settings]


# --- tag filters ----------------------------------------------------------------------------------

def tag_client(fake_tags, results=PASSAGES, reply="Classic Desktop is deprecated [1].", **options):
    store = FakeStore(list(results))
    services = Services(settings=SETTINGS, store=store, chat_model=FakeListChatModel(responses=[reply]))
    app = api.create_app(SETTINGS, services=services, tags=fake_tags, **options)
    return TestClient(app, raise_server_exceptions=False), store


@pytest.fixture
def module_tags(fake_tags, fake_repository):
    """Documents a.md (module workflow) and b.md (module search) in the fake library; module is an extra category."""
    from rag.dms.repository import NewDocument

    fake_tags.add_category("module", "Module", multiple=False)
    workflow = fake_tags.add_value("module", "workflow", "Workflow")
    search = fake_tags.add_value("module", "search", "Search")
    for name, value in (("a.md", workflow), ("b.md", search)):
        record = fake_repository.add(NewDocument(
            source=f"acme/1.0/release-notes/{name}", filename=name, content_type="text/markdown", size_bytes=1,
            file_hash="a" * 64, product="acme", version="1.0", doc_type="release-notes"))
        fake_tags.set_document_tags(record.id, [value.id])
    return fake_tags


def test_chat_passes_doc_type_and_tags(checks, module_tags):
    client, store = tag_client(module_tags)
    response = client.post("/chat", json={"question": "Q?", "doc_type": " release-notes ",
                                          "tags": {"module": ["workflow"]}})
    assert response.status_code == 200
    assert store.searches[0]["filter"] == {"doc_type": "release-notes",
                                           "source": {"$in": ["acme/1.0/release-notes/a.md"]}}


def test_chat_with_empty_tags_is_not_filtered_by_them(checks):
    client, store = make_client()
    for tags in ({}, {"module": []}, {"module": ["  "]}):
        assert client.post("/chat", json={"question": "Q?", "tags": tags}).status_code == 200
    assert [search["filter"] for search in store.searches] == [None] * 3


def test_tag_filter_with_no_matching_document_answers_without_the_model(checks, module_tags, tmp_path):
    log = tmp_path / "questions.jsonl"
    store = FakeStore(list(PASSAGES))
    services = Services(settings=SETTINGS, store=store, chat_model=FakeListChatModel(responses=[]))  # would fail
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "QUESTION_LOG": str(log)})
    client = TestClient(api.create_app(settings, services=services, tags=module_tags), raise_server_exceptions=False)

    response = client.post("/chat", json={"question": "Q?", "tags": {"module": ["nothing-has-this"]}})
    assert response.status_code == 200
    assert response.json()["answer"] == NO_ANSWER and response.json()["no_answer"] is True
    assert response.json()["sources"] == []
    assert store.searches == []
    [logged] = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert logged["outcome"] == "no_answer" and logged["tags"] == {"module": ["nothing-has-this"]}


def test_retired_value_still_filters(checks, module_tags):
    module_tags.update_value(module_tags.value("module", "search").id, active=False)
    client, store = tag_client(module_tags)
    response = client.post("/chat", json={"question": "Q?", "tags": {"module": ["search"]}})
    assert response.status_code == 200
    assert store.searches[0]["filter"] == {"source": {"$in": ["acme/1.0/release-notes/b.md"]}}


@pytest.mark.parametrize("tags", [{"nope": ["x"]}, {"version": ["1.0"]}])
def test_chat_rejects_unknown_tag_category(checks, module_tags, tags):
    client, store = tag_client(module_tags)
    response = client.post("/chat", json={"question": "Q?", "tags": tags})
    assert response.status_code == 422
    assert store.searches == []


@pytest.mark.parametrize("tags", [["module"], {"module": "workflow"}, {"module": [1]}, {"module": ["x" * 101]}])
def test_chat_rejects_malformed_tags(checks, module_tags, tags):
    client, _ = tag_client(module_tags)
    assert client.post("/chat", json={"question": "Q?", "tags": tags}).status_code == 422


def test_chat_tag_lookup_outage_is_503(checks, module_tags):
    module_tags.fail_on["sources_with_tags"] = psycopg.OperationalError("down")
    client, store = tag_client(module_tags)
    response = client.post("/chat", json={"question": "Q?", "tags": {"module": ["workflow"]}})
    assert response.status_code == 503
    assert store.searches == []


def test_question_log_records_doc_type_and_tags_from_chat(checks, module_tags, tmp_path):
    log = tmp_path / "questions.jsonl"
    store = FakeStore(list(PASSAGES))
    services = Services(settings=SETTINGS, store=store,
                        chat_model=FakeListChatModel(responses=["Classic Desktop is deprecated [1]."]))
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "QUESTION_LOG": str(log)})
    client = TestClient(api.create_app(settings, services=services, tags=module_tags), raise_server_exceptions=False)
    client.post("/chat", json={"question": "Q?", "doc_type": "release-notes", "tags": {"module": ["workflow"]}})
    [logged] = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert logged["doc_type"] == "release-notes" and logged["tags"] == {"module": ["workflow"]}


# --- POST /chat: version comparisons ------------------------------------------------------------

CM = "content-management"
COMPARE = "What changed between 22.4 and 24.4?"
# Every release after 22.4 up to 24.4 in the seeded master list.
RANGE = ["23.1", "23.2", "23.3", "23.4", "24.1", "24.2", "24.3", "24.4"]


def note_source(version, product=CM):
    return f"{product}/{version}/release-notes/notes.pdf"


def change_row(kind, version, subject, quote, page=4, removed_in=None):
    from rag.comparison.model import ChangeRow

    return ChangeRow(note_source(version), CM, version, kind, "Core", "Search", subject, f"{subject} summary.", page,
                     quote, None, removed_in)


ROWS = [change_row("new", "23.4", "Facets", "Search results can be narrowed with facets."),
        change_row("discontinued", "24.4", "Old search", "The old search is removed.", page=9, removed_in="24.4")]


class FakeChangeStore:
    """The read side of rag.comparison.store.ChangeStore, in memory. `files` = prepared_files() (source ->
    (file_hash, extracted_with)); `asked` records each call; `fail_on` makes a method raise."""

    def __init__(self, rows=(), files=None):
        self.rows = list(rows)
        self.files = dict(files or {})
        self.asked = []
        self.fail_on = {}

    def _call(self, name, *args):
        self.asked.append((name, *args))
        if name in self.fail_on:
            raise self.fail_on[name]

    def prepared_versions(self, product):
        self._call("prepared_versions", product)
        return {r.version for r in self.rows if r.product == product}

    def changes(self, product):
        self._call("changes", product)
        return [r for r in self.rows if r.product == product]

    def platforms(self, product, version):
        self._call("platforms", product, version)
        return []

    def prepared_files(self):
        self._call("prepared_files")
        return dict(self.files)


class NoModel(FakeListChatModel):
    def _call(self, *args, **kwargs):
        raise AssertionError("with LLM_PROVIDER=ollama a comparison never calls the model")


def comparison_client(tmp_path, fake_tags, fake_repository, fake_index, change_store, notes=("23.4", "24.1", "24.4"),
                      hashes=None, settings=SETTINGS, reply=None, rewrite=None):
    """Release notes for `notes` in the library, with file hash "a" * 64 unless `hashes` (version -> hash) says
    otherwise. The chat model fails if called, unless a `reply` is given."""
    from rag.dms.library import DocumentLibrary
    from rag.dms.repository import NewDocument
    from rag.dms.storage import DocumentStorage

    for version in notes:
        fake_repository.add(NewDocument(
            source=note_source(version), filename="notes.pdf", content_type="application/pdf", size_bytes=1,
            file_hash=(hashes or {}).get(version, "a" * 64), product=CM, version=version, doc_type="release-notes"))
    library = DocumentLibrary(DocumentStorage(tmp_path, max_bytes=1024), fake_repository, fake_index.access())
    store = FakeStore(list(PASSAGES))
    model = FakeListChatModel(responses=[reply]) if reply else NoModel(responses=["x"])
    services = Services(settings=settings, store=store, chat_model=model, rewrite_model=rewrite)
    app = api.create_app(settings, services=services, library=library, tags=fake_tags, change_store=change_store)
    return TestClient(app, raise_server_exceptions=False), store


def test_chat_comparison_returns_comparison_and_cited_sources(checks, tmp_path, fake_tags, fake_repository,
                                                              fake_index):
    changes = FakeChangeStore(ROWS)
    client, store = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    response = client.post("/chat", json={"question": "What changed between 24.4 and 22.4?"})
    assert response.status_code == 200
    body = response.json()
    assert body["comparison"] == {"from": "22.4", "to": "24.4", "versions_covered": ["23.4", "24.4"],
                                  "versions_missing": ["23.1", "23.2", "23.3", "24.1", "24.2", "24.3"]}
    assert body["answer"].startswith("Product: Content Management. Covers 8 releases after 22.4 up to 24.4; no release notes: 23.1, 23.2, 23.3, "
                                     "24.2, 24.3; not prepared yet: 24.1\n")
    assert body["no_answer"] is False
    assert body["sources"] == [  # removed first, then new: numbered as the answer cites them
        {"number": 1, "source": note_source("24.4"), "product": CM, "version": "24.4", "doc_type": "release-notes",
         "page": 9, "distance": None, "excerpt": "The old search is removed."},
        {"number": 2, "source": note_source("23.4"), "product": CM, "version": "23.4", "doc_type": "release-notes",
         "page": 4, "distance": None, "excerpt": "Search results can be narrowed with facets."},
    ]
    assert "[1]" in body["answer"] and "[2]" in body["answer"]
    assert body["model_used"] is False  # with Ollama the changes are listed, not written by the model
    assert store.searches == []  # no passage search
    assert ("changes", CM) in changes.asked  # product filter not given: content-management


def test_a_follow_up_to_a_comparison_can_be_a_comparison(checks, tmp_path, fake_tags, fake_repository, fake_index):
    client, store = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, FakeChangeStore(ROWS),
                                      rewrite=rewriter("What changed between 22.4 and 24.4?"))
    history = [{"question": "What changed between 23.4 and 24.4?", "answer": "Covers 3 releases ..."}]
    response = client.post("/chat", json={"question": "And since 22.4?", "history": history})
    body = response.json()
    assert body["standalone_question"] == "What changed between 22.4 and 24.4?"
    assert (body["comparison"]["from"], body["comparison"]["to"]) == ("22.4", "24.4")
    assert store.searches == []


def test_chat_comparison_ignores_version_filter(checks, tmp_path, fake_tags, fake_repository, fake_index):
    client, store = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, FakeChangeStore(ROWS))
    plain = client.post("/chat", json={"question": COMPARE}).json()
    filtered = client.post("/chat", json={"question": COMPARE, "version": "16.2", "doc_type": "admin-guide",
                                          "tags": {"module": ["workflow"]}})
    assert filtered.status_code == 200
    assert filtered.json()["comparison"] == plain["comparison"]
    assert filtered.json()["sources"] == plain["sources"]
    assert store.searches == []


def test_chat_comparison_honours_the_product_filter(checks, tmp_path, fake_tags, fake_repository, fake_index):
    changes = FakeChangeStore(ROWS)
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    body = client.post("/chat", json={"question": COMPARE, "product": " acme "}).json()
    assert ("prepared_versions", "acme") in changes.asked
    assert body["comparison"] == {"from": "22.4", "to": "24.4", "versions_covered": [], "versions_missing": RANGE}
    assert body["sources"] == []
    assert body["model_used"] is False  # the fixed "nothing prepared" reply


def dctm_row():
    row = change_row("new", "24.1", "Webtop", "Webtop gains a new viewer.")
    return dataclasses.replace(row, product="documentum", source=note_source("24.1", "documentum"))


def read_products(changes):
    """The products whose changes, coverage or platforms were read."""
    return {call[1] for call in changes.asked if len(call) > 1}


def test_chat_comparison_uses_the_product_named_in_the_question(checks, tmp_path, fake_tags, fake_repository,
                                                                 fake_index):
    fake_tags.add_value("product", "documentum", "Documentum")
    changes = FakeChangeStore([*ROWS, dctm_row()])
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    body = client.post("/chat", json={"question": "What changed in Documentum between 22.4 and 24.4?"}).json()
    assert body["answer"].startswith("Product: Documentum. Covers ")
    assert {source["product"] for source in body["sources"]} == {"documentum"}
    assert read_products(changes) == {"documentum"}


def test_chat_comparison_without_notes_for_the_named_product_says_so(checks, tmp_path, fake_tags, fake_repository,
                                                                      fake_index):
    fake_tags.add_value("product", "documentum", "Documentum")
    changes = FakeChangeStore(ROWS)
    client, store = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    body = client.post("/chat", json={"question": "What changed in Documentum between 22.4 and 24.4?"}).json()
    assert body["answer"] == ("There are no Documentum release notes in the library for the releases after 22.4 up "
                              "to 24.4.")
    assert (body["sources"], body["model_used"]) == ([], False)
    assert read_products(changes) == {"documentum"} and store.searches == []


def test_chat_comparison_filter_beats_the_product_in_the_question(checks, tmp_path, fake_tags, fake_repository,
                                                                   fake_index):
    fake_tags.add_value("product", "documentum", "Documentum")
    changes = FakeChangeStore([*ROWS, dctm_row()])
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    body = client.post("/chat", json={"question": "What changed in Documentum between 22.4 and 24.4?",
                                      "product": CM}).json()
    assert body["answer"].startswith("Product: Content Management, as set in the Product filter. Your question also "
                                     "mentions Documentum: ")
    assert read_products(changes) == {CM}


@pytest.mark.parametrize("question, several_listed, says", [
    (COMPARE, True, "Which product do you want to compare?"),
    ("What changed in Content Management and Documentum between 22.4 and 24.4?", True, "more than one product"),
    ("What changed in InfoArchive between 22.4 and 24.4?", True, "InfoArchive"),
    ("What changed in InfoArchive between 22.4 and 24.4?", False, "InfoArchive"),
    ("What changed in Foobar between 22.4 and 24.4?", False, "Foobar"),
])
def test_chat_comparison_asks_when_the_product_is_unclear(checks, tmp_path, fake_tags, fake_repository, fake_index,
                                                          question, several_listed, says):
    if several_listed:
        fake_tags.add_value("product", "documentum", "Documentum")
    log = tmp_path / "questions.jsonl"
    client, store = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, FakeChangeStore(ROWS),
                                      settings=dataclasses.replace(SETTINGS, question_log=str(log)))
    body = client.post("/chat", json={"question": question}).json()
    assert says in body["answer"] and "Content Management" in body["answer"]
    assert (body["sources"], body["comparison"], body["model_used"], body["no_answer"]) == ([], None, False, False)
    assert store.searches == []
    entry = json.loads(log.read_text(encoding="utf-8"))
    assert entry["outcome"] == "clarification" and entry["comparison"]["clarification"]


GARBLED = "What changed in Document Generation between 23.1 and 24.4?"  # what a small model made of a clear question


def test_chat_complete_comparison_is_never_rewritten(checks, tmp_path, fake_tags, fake_repository, fake_index):
    fake_tags.add_value("product", "documentum", "Documentum")
    changes = FakeChangeStore([*ROWS, dctm_row()])
    model = rewriter(GARBLED)
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes, rewrite=model)
    history = [{"question": "What changed in Content Management between 23.1 and 24.4?", "answer": "Facets."}]
    body = client.post("/chat", json={"question": "What changed in Documentum between 22.4 and 24.4?",
                                      "history": history}).json()
    assert model.prompts == [] and body["standalone_question"] is None
    assert (body["comparison"]["from"], body["comparison"]["to"]) == ("22.4", "24.4")
    assert read_products(changes) == {"documentum"}


def test_chat_comparison_without_a_product_follows_the_conversation(checks, tmp_path, fake_tags, fake_repository,
                                                                     fake_index):
    fake_tags.add_value("product", "documentum", "Documentum")
    changes = FakeChangeStore([*ROWS, dctm_row()])
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    history = [{"question": "What changed in Documentum between 23.4 and 24.4?", "answer": "Webtop."}]
    body = client.post("/chat", json={"question": COMPARE, "history": history}).json()
    assert body["answer"].startswith("Product: Documentum. ")
    assert read_products(changes) == {"documentum"}


def test_chat_rewrite_that_changes_the_stated_versions_is_refused(checks, tmp_path, fake_tags, fake_repository,
                                                                  fake_index):
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, FakeChangeStore(ROWS),
                                  rewrite=rewriter("What changed in search between 23.4 and 24.4?"))
    history = [{"question": "What is new in search in 23.4?", "answer": "Facets."}]
    body = client.post("/chat", json={"question": "What changed in it between 22.4 and 24.4?",
                                      "history": history}).json()
    assert (body["comparison"]["from"], body["comparison"]["to"]) == ("22.4", "24.4")
    assert body["standalone_question"] is None


def test_chat_comparison_unlisted_product_beats_a_rewrite(checks, tmp_path, fake_tags, fake_repository, fake_index):
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, FakeChangeStore(ROWS),
                                  rewrite=rewriter("What changed in Content Management between 22.4 and 24.4?"))
    history = [{"question": "What changed in Content Management between 22.4 and 24.4?", "answer": "Facets."}]
    body = client.post("/chat", json={"question": "And between those for InfoArchive?", "history": history}).json()
    assert "InfoArchive" in body["answer"] and body["sources"] == []
    assert body["standalone_question"] is None


@pytest.mark.parametrize("follow_ups", [True, False])
def test_chat_comparison_continues_after_naming_the_product(checks, tmp_path, fake_tags, fake_repository, fake_index,
                                                            follow_ups):
    fake_tags.add_value("product", "documentum", "Documentum")
    changes = FakeChangeStore([*ROWS, dctm_row()])
    model = rewriter("What changed between Documentum and 24.4?")  # what a small model made of "Documentum"
    client, store = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes, rewrite=model,
                                      settings=dataclasses.replace(SETTINGS, follow_ups=follow_ups))
    history = []
    for question in (COMPARE, "InfoArchive"):  # asked back twice: no product, then one that isn't listed
        answer = client.post("/chat", json={"question": question, "history": history}).json()["answer"]
        assert answer.endswith("To compare 22.4 with 24.4, reply with a product's name or choose it in the Product "
                               "filter.")
        history.append({"question": question, "answer": answer})
    body = client.post("/chat", json={"question": "Documentum", "history": history}).json()
    assert body["answer"].startswith("Product: Documentum. ")
    assert body["standalone_question"] == "Documentum: What changed between 22.4 and 24.4?"
    assert {source["product"] for source in body["sources"]} == {"documentum"}
    assert read_products(changes) == {"documentum"} and store.searches == [] and model.prompts == []


def test_chat_filter_beats_the_product_in_a_reply(checks, tmp_path, fake_tags, fake_repository, fake_index):
    fake_tags.add_value("product", "documentum", "Documentum")
    changes = FakeChangeStore([*ROWS, dctm_row()])
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    asked = client.post("/chat", json={"question": COMPARE}).json()["answer"]
    body = client.post("/chat", json={"question": "Documentum", "product": CM,
                                      "history": [{"question": COMPARE, "answer": asked}]}).json()
    assert body["answer"].startswith("Product: Content Management, as set in the Product filter.")
    assert read_products(changes) == {CM}


def test_chat_comparison_mentions_pending_reextraction(checks, tmp_path, fake_tags, fake_repository, fake_index):
    from rag.comparison.model import extraction_fingerprint

    current = extraction_fingerprint(SETTINGS.extraction_model)
    changes = FakeChangeStore(ROWS, files={
        note_source("23.4"): ("a" * 64, "older-model;extract=v0"),  # prepared with older settings
        note_source("24.4"): ("a" * 64, current),  # its file has changed since (the library has "b" * 64)
    })
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes, hashes={"24.4": "b" * 64})
    body = client.post("/chat", json={"question": COMPARE}).json()
    assert body["answer"].split("\n")[0].endswith("; re-extraction pending: 23.4, 24.4")
    assert body["comparison"]["versions_covered"] == ["23.4", "24.4"]  # stale rows are still used
    assert len(body["sources"]) == 2


def test_chat_comparison_with_up_to_date_notes_has_nothing_pending(checks, tmp_path, fake_tags, fake_repository,
                                                                   fake_index):
    from rag.comparison.model import extraction_fingerprint

    current = extraction_fingerprint(SETTINGS.extraction_model)
    changes = FakeChangeStore(ROWS, files={note_source(v): ("a" * 64, current) for v in ("23.4", "24.4")})
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    assert "re-extraction pending" not in client.post("/chat", json={"question": COMPARE}).json()["answer"]


def test_chat_single_version_question_unchanged(checks, monkeypatch):
    def unavailable(settings):
        raise AssertionError("not needed for an ordinary question")

    monkeypatch.setattr(api, "build_change_store", unavailable)
    client, store = make_client()
    for question in ("What is new in 24.4?", "What is deprecated?"):
        response = client.post("/chat", json={"question": question, "version": "24.4"})
        assert response.status_code == 200
        assert response.json()["comparison"] is None
        assert response.json()["sources"][0]["distance"] == 0.2134
    assert len(store.searches) == 2


def test_chat_comparison_with_an_unknown_version_is_an_ordinary_question(checks, tmp_path, fake_tags,
                                                                         fake_repository, fake_index):
    changes = FakeChangeStore(ROWS)
    client, store = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes,
                                      reply="Classic Desktop is deprecated [1].")
    response = client.post("/chat", json={"question": "What changed between 16.3 and 24.4?"})
    assert response.status_code == 200
    assert response.json()["comparison"] is None
    assert changes.asked == []
    assert len(store.searches) == 1


def test_chat_change_store_is_built_once_on_first_use(checks, tmp_path, fake_tags, fake_repository, fake_index,
                                                      monkeypatch):
    builds = []
    changes = FakeChangeStore(ROWS)
    monkeypatch.setattr(api, "build_change_store", lambda settings: builds.append(settings) or changes)
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, None)
    assert builds == []
    for _ in range(2):
        assert client.post("/chat", json={"question": COMPARE}).status_code == 200
    assert builds == [SETTINGS]


def test_chat_comparison_store_outage_is_503(checks, tmp_path, fake_tags, fake_repository, fake_index):
    changes = FakeChangeStore(ROWS)
    changes.fail_on["changes"] = psycopg.OperationalError("down")
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, changes)
    assert client.post("/chat", json={"question": COMPARE}).status_code == 503


def test_question_log_records_comparison_from_chat(checks, tmp_path, fake_tags, fake_repository, fake_index):
    log = tmp_path / "questions.jsonl"
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "QUESTION_LOG": str(log)})
    client, _ = comparison_client(tmp_path, fake_tags, fake_repository, fake_index, FakeChangeStore(ROWS),
                                  settings=settings)
    body = client.post("/chat", json={"question": COMPARE, "version": "16.2"}).json()
    [entry] = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert entry["comparison"] == {**body["comparison"], "product": CM, "pending": [], "items_given": 2,
                                   "items_cited": 2}
    assert (entry["outcome"], entry["status"], entry["version"], entry["answer"]) == (
        "answered", 200, "16.2", body["answer"])
    assert [(p["n"], p["source"], p["distance"], p["cited"]) for p in entry["passages"]] == [
        (1, note_source("24.4"), None, True), (2, note_source("23.4"), None, True)]


# --- POST /chat: an ordinary question is searched in the product it names -------------------------

DATABASES = "Which databases does Documentum Server 26.4 support?"


@pytest.fixture
def two_products(fake_tags):
    fake_tags.add_value("product", "documentum", "Documentum")
    return fake_tags


def ask_about(two_products, question, rewrite=None, reply="PostgreSQL [1].", settings=SETTINGS, **body):
    client, store = follow_up_client(rewrite, two_products, reply=reply, settings=settings)
    response = client.post("/chat", json={"question": question, **body})
    assert response.status_code == 200, response.text
    return response.json(), store


def test_chat_searches_only_the_product_named(checks, two_products):
    body, store = ask_about(two_products, DATABASES)
    assert [search["filter"] for search in store.searches] == [{"product": "documentum", "version": "26.4"}]
    assert body["product_scope"] == {"products": [{"code": "documentum", "label": "Documentum"}],
                                     "chosen_by": "question", "overruled": [], "unrecognised": []}


class TwoProductStore(FakeStore):
    """Holds passages of both products, Content Management's all closer to any question."""

    class embeddings:
        embed_query = staticmethod(lambda text: [0.5])

    def similarity_search_with_score_by_vector(self, embedding, k, filter):
        self.searches.append({"k": k, "filter": filter})
        return [found for found in self.results if found[0].metadata["product"] == filter["product"]][:k]


def test_chat_answers_from_every_product_named(checks, two_products):
    passages = [(Document(page_content=f"{code} supports PostgreSQL {n}.", metadata={
        "source": f"{code}/26.4/guide/{n}.pdf", "product": code, "version": "26.4"}), distance + n / 100)
        for code, distance in ((CM, 0.1), ("documentum", 0.5)) for n in range(4)]
    store = TwoProductStore(passages)
    services = Services(settings=SETTINGS, store=store, chat_model=FakeListChatModel(responses=["Both do [1][2]."]))
    client = TestClient(api.create_app(SETTINGS, services=services, tags=two_products), raise_server_exceptions=False)
    body = client.post("/chat", json={"question": "Do Documentum and Content Management support PostgreSQL?"}).json()
    assert [source["product"] for source in body["sources"]] == [CM, "documentum", CM]
    assert [search["filter"] for search in store.searches] == [{"product": "documentum"}, {"product": CM}]
    assert len(body["product_scope"]["products"]) == 2


def test_chat_searches_everything_when_no_product_is_named(checks, two_products):
    body, store = ask_about(two_products, "Which databases are supported?")
    assert store.searches[0]["filter"] is None and body["product_scope"] is None


def test_chat_product_filter_beats_the_product_named(checks, two_products):
    body, store = ask_about(two_products, DATABASES, product=CM)
    assert store.searches[0]["filter"] == {"product": CM, "version": "26.4"}
    assert body["product_scope"]["chosen_by"] == "filter" and body["product_scope"]["overruled"] == ["Documentum"]


def test_chat_with_nothing_found_in_the_product_searches_nowhere_else(checks, two_products):
    body, store = ask_about(two_products, DATABASES, reply=NO_ANSWER)
    assert body["no_answer"] is True and body["answer"] == NO_ANSWER and body["sources"] == []
    assert [search["filter"] for search in store.searches] == [{"product": "documentum", "version": "26.4"}]
    assert body["product_scope"]["products"][0]["label"] == "Documentum"


def test_chat_follow_up_is_searched_in_the_conversations_product(checks, two_products):
    body, store = ask_about(two_products, "And in 23.4?", rewriter("What is deprecated in Content Management 23.4?"),
                            history=[DEPRECATED_244])
    assert store.searches[0]["filter"] == {"product": CM, "version": "23.4"}
    assert body["product_scope"]["chosen_by"] == "conversation"


BACKUP = "What should I back up before I do it?"
DCTM_TURN = {"question": "What are the backup requirements for Documentum?", "answer": "A full backup [1]."}


@pytest.mark.parametrize("rewritten", [
    BACKUP,  # the model changed nothing
    "What should I back up before I upgrade Documentum?",
    "What should I back up before I upgrade Content Management?",  # the wrong product: named earlier in the chat
])
def test_chat_follow_up_stays_with_the_conversations_product(checks, two_products, rewritten):
    history = [{"question": "How do I upgrade Content Management?", "answer": "Run the installer."}, DCTM_TURN]
    body, store = ask_about(two_products, BACKUP, rewriter(rewritten), history=history)
    assert [search["filter"] for search in store.searches] == [{"product": "documentum"}]
    assert "Content Management" not in store.searches[0]["query"]
    assert body["product_scope"]["chosen_by"] == "conversation"
    assert body["standalone_question"] == (rewritten if "Documentum" in rewritten else None)


def test_chat_rewrite_that_loses_the_product_typed_is_not_searched(checks, two_products):
    question = "How do I back up Content Management?"
    body, store = ask_about(two_products, question, rewriter("Wait before backing up the full-text index."),
                            history=[DCTM_TURN])
    assert store.searches[0]["query"] == question and body["standalone_question"] is None
    assert store.searches[0]["filter"] == {"product": CM}


def test_chat_follow_up_uses_the_product_an_earlier_answer_was_searched_in(checks, two_products):
    history = [{"question": "And on Linux?", "answer": "The same.", "products": ["documentum"]}]
    body, store = ask_about(two_products, BACKUP, rewriter(BACKUP), history=history)
    assert store.searches[0]["filter"] == {"product": "documentum"}


def test_chat_follow_up_with_a_filter_or_another_product_leaves_the_conversations(checks, two_products):
    _, store = ask_about(two_products, BACKUP, rewriter(BACKUP), history=[DCTM_TURN], product=CM)
    assert store.searches[0]["filter"] == {"product": CM}
    question = "How do I back up Content Management?"
    body, store = ask_about(two_products, question, rewriter(question), history=[DCTM_TURN])
    assert store.searches[0]["filter"] == {"product": CM} and body["product_scope"]["chosen_by"] == "question"


def test_chat_asks_back_about_an_unlisted_product_and_continues_with_the_reply(checks, two_products, tmp_path):
    log = tmp_path / "questions.jsonl"
    settings = dataclasses.replace(SETTINGS, question_log=str(log))
    question = "How do I install InfoArchive?"
    body, store = ask_about(two_products, question, settings=settings)
    assert store.searches == [] and body["sources"] == [] and body["model_used"] is False
    assert body["no_answer"] is False and body["product_scope"] is None
    assert body["answer"].startswith("I don't recognise \u201cInfoArchive\u201d as a product in this library")
    model = rewriter("How do I install Documentum Content Server?")
    history = [{"question": question, "answer": body["answer"]}]
    body, store = ask_about(two_products, "Documentum", model, settings=settings, history=history)
    assert model.prompts == []  # read by rule, not rewritten
    assert store.searches[0]["query"] == body["standalone_question"] == "How do I install Documentum?"
    assert store.searches[0]["filter"] == {"product": "documentum"}
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(e["outcome"], e["searched_products"]) for e in entries] == [("clarification", []),
                                                                         ("answered", ["documentum"])]


# --- POST /chat: a version named in the question limits the search -------------------------------

def filters_of(store):
    return [search["filter"] for search in store.searches]


def test_chat_searches_only_the_version_named(checks, two_products):
    body, store = ask_about(two_products, "What is deprecated in Content Management 24.4?")
    assert filters_of(store) == [{"version": "24.4", "product": CM}] and body["question_version"] == "24.4"


def test_chat_version_filter_beats_the_version_named(checks, two_products):
    body, store = ask_about(two_products, "What is deprecated in Documentum 24.4?", version="23.4")
    assert filters_of(store) == [{"version": "23.4", "product": "documentum"}] and body["question_version"] is None
    assert body["version_overruled"] == "24.4"


@pytest.mark.parametrize("question, history", [
    ("What is deprecated in Documentum 23.4?", []),  # the same version
    ("What is deprecated in Documentum?", []),
    ("Does Documentum support PostgreSQL 16.2?", []),  # another software's version
    ("What replaces it?", [{"question": "What is deprecated in Documentum 24.4?", "answer": "The client [1]."}]),
])
def test_chat_version_filter_that_agrees_with_the_question_is_no_surprise(checks, two_products, question, history):
    body, store = ask_about(two_products, question, rewriter("What replaces the client in Documentum 24.4?"),
                            version="23.4", history=history)
    assert store.searches[0]["filter"]["version"] == "23.4" and body["version_overruled"] is None


def test_chat_without_a_version_searches_them_all(checks, two_products):
    body, store = ask_about(two_products, "What is deprecated?")
    assert filters_of(store) == [None] and body["question_version"] is None


def test_chat_with_nothing_in_the_version_named_searches_no_other(checks, two_products):
    services = Services(settings=SETTINGS, store=FakeStore([]), chat_model=FakeListChatModel(responses=["unused"]))
    client = TestClient(api.create_app(SETTINGS, services=services, tags=two_products), raise_server_exceptions=False)
    body = client.post("/chat", json={"question": "What is deprecated in Documentum 24.4?"}).json()
    assert body["no_answer"] is True and body["question_version"] == "24.4"
    assert filters_of(services.store) == [{"version": "24.4", "product": "documentum"}]


def test_chat_searches_upgrade_instructions_in_the_target_version(checks, two_products):
    body, store = ask_about(two_products, "How do I upgrade Content Management from 23.4 to 24.4?")
    assert filters_of(store) == [{"version": "24.4", "product": CM}]
    assert body["comparison"] is None and body["model_used"] is True


@pytest.mark.parametrize("question", [
    "Which Java version is required when upgrading Content Management from 23.4 to 24.4?",
    "Is a direct upgrade of Content Management from 23.4 to 24.4 supported?",
    "Which services must be stopped when upgrading Content Management from 23.4 to 24.4?",
])
def test_chat_searches_the_guides_for_any_question_about_an_upgrade(checks, two_products, question):
    body, store = ask_about(two_products, question)
    assert body["comparison"] is None and store.searches[0]["query"] == question
    assert filters_of(store) == [{"version": "24.4", "product": CM}]


def test_chat_upgrade_follow_up_is_not_rewritten_into_a_comparison(checks, two_products):
    question = "How do I upgrade from 23.4 to 24.4?"
    body, store = ask_about(two_products, question, rewriter("What changed between 23.4 and 24.4?"),
                            history=[{"question": "What is Content Management?", "answer": "A platform [1]."}])
    assert body["comparison"] is None and body["standalone_question"] is None
    assert store.searches[0]["query"] == question


def test_chat_follow_up_is_searched_in_the_version_it_asks_about(checks, two_products):
    body, store = ask_about(two_products, "And in 23.4?", rewriter("What is deprecated in Content Management 23.4?"),
                            history=[DEPRECATED_244])
    assert body["question_version"] == "23.4"


# --- POST /chat: a question that depends on the product and names none is asked back ----------------

UPGRADE = "How do I upgrade from 23.4 to 24.4?"


@pytest.mark.parametrize("question", [UPGRADE, "How do I migrate to a new server?", "What is new in 24.4?"])
def test_chat_asks_which_product_when_the_answer_depends_on_it(checks, two_products, question):
    body, store = ask_about(two_products, question)
    assert store.searches == [] and body["sources"] == [] and body["model_used"] is False
    assert body["answer"].startswith("Which product is your question about? Products you can ask about: ")
    assert question in body["answer"] and body["no_answer"] is False and body["comparison"] is None


def test_chat_reply_with_a_product_keeps_the_question_and_its_target_version(checks, two_products, tmp_path):
    log = tmp_path / "questions.jsonl"
    settings = dataclasses.replace(SETTINGS, question_log=str(log))
    asked, _ = ask_about(two_products, UPGRADE, settings=settings)
    model = rewriter("What changed between 23.4 and 24.4?")
    history = [{"question": UPGRADE, "answer": asked["answer"]}]
    body, store = ask_about(two_products, "I meant Documentum", model, settings=settings, history=history)
    assert model.prompts == []  # read by rule, not rewritten
    assert store.searches[0]["query"] == UPGRADE and body["comparison"] is None
    assert filters_of(store) == [{"version": "24.4", "product": "documentum"}]
    outcomes = [json.loads(line)["outcome"] for line in log.read_text(encoding="utf-8").splitlines()]
    assert outcomes == ["clarification", "answered"]
    # The next question stays with the product replied with.
    history.append({"question": "I meant Documentum", "answer": "Run it [1].", "products": ["documentum"]})
    body, store = ask_about(two_products, "What is deprecated in 24.4?", rewriter("What is deprecated in 24.4?"),
                            history=history)
    assert filters_of(store) == [{"version": "24.4", "product": "documentum"}]


def test_chat_with_the_product_filter_or_the_conversations_product_does_not_ask(checks, two_products):
    _, store = ask_about(two_products, UPGRADE, product=CM)
    assert filters_of(store) == [{"version": "24.4", "product": CM}]
    _, store = ask_about(two_products, UPGRADE, rewriter(UPGRADE), history=[DCTM_TURN])
    assert filters_of(store) == [{"version": "24.4", "product": "documentum"}]


def test_chat_with_one_product_in_the_library_does_not_ask(checks, fake_tags):
    body, store = ask_about(fake_tags, UPGRADE)
    assert filters_of(store) == [{"version": "24.4"}] and body["model_used"] is True


def test_chat_asks_about_the_complete_question_of_a_follow_up(checks, two_products):
    body, store = ask_about(two_products, "And in 24.4?", rewriter("How do I configure SSO in 24.4?"),
                            history=[{"question": "How do I configure SSO?", "answer": "Use OTDS in 24.4 [1]."}])
    assert store.searches == [] and "How do I configure SSO in 24.4?" in body["answer"]


@pytest.mark.parametrize("reply, searched, version", [
    ("Documentum 25.4", "How do I upgrade from 23.4 to 25.4?", "25.4"),
    ("Documentum 24.4", UPGRADE, "24.4"),
    ("Documentum 23.4", UPGRADE, "24.4"),  # where the upgrade starts: it still goes to 24.4
])
def test_chat_reply_with_a_product_and_version_needs_no_model(checks, two_products, reply, searched, version):
    if version == "25.4" and not two_products.is_active_code("version", "25.4"):
        two_products.add_value("version", "25.4", "25.4")
    asked, _ = ask_about(two_products, UPGRADE)
    model = rewriter("Something else entirely?")
    body, store = ask_about(two_products, reply, model, history=[{"question": UPGRADE, "answer": asked["answer"]}])
    assert model.prompts == []
    assert store.searches[0]["query"] == body["standalone_question"] == searched
    assert filters_of(store) == [{"version": version, "product": "documentum"}]
    assert body["question_version"] == version and body["comparison"] is None


@pytest.mark.parametrize("sent, used", [({}, 8), ({"k": 3}, 3)])
def test_chat_uses_the_servers_number_of_passages_unless_the_request_says(checks, tmp_path, sent, used):
    log = tmp_path / "questions.jsonl"
    settings, store = dataclasses.replace(SETTINGS, passages_per_question=8, question_log=str(log)), FakeStore([])
    services = Services(settings=settings, store=store, chat_model=FakeListChatModel(responses=["Yes [1]."]))
    client = TestClient(api.create_app(settings, services=services))
    assert client.get("/health").json()["passages_per_question"] == 8
    client.post("/chat", json={"question": "Q?", "version": "1.0", **sent})  # with a version: exactly k candidates
    assert store.searches[0]["k"] == used
    assert json.loads(log.read_text(encoding="utf-8"))["k"] == used
