from dataclasses import replace

import pytest
from langchain_ollama import ChatOllama, OllamaEmbeddings

from rag.config import get_settings
from rag.providers import get_chat_model, get_embeddings, get_vector_store


def test_ollama_chat_model_uses_settings():
    settings = get_settings({"LLM_MODEL": "llama3.2:3b", "OLLAMA_BASE_URL": "http://ollama:11434"})
    model = get_chat_model(settings)
    assert isinstance(model, ChatOllama)
    assert model.model == "llama3.2:3b"
    assert model.base_url == "http://ollama:11434"


def test_ollama_embeddings_use_settings():
    settings = get_settings({"EMBEDDING_MODEL": "mxbai-embed-large"})
    embeddings = get_embeddings(settings)
    assert isinstance(embeddings, OllamaEmbeddings)
    assert embeddings.model == "mxbai-embed-large"
    assert embeddings.base_url == "http://127.0.0.1:11434"


def test_models_stay_loaded_between_questions():
    # Ollama's default unloads a model after 5 idle minutes; reloading gemma3:4b added 15-29 s to the next answer.
    settings = get_settings({"OLLAMA_KEEP_ALIVE_MINUTES": "45"})
    assert get_chat_model(settings).keep_alive == 45 * 60
    assert get_embeddings(settings).keep_alive == 45 * 60


def test_keep_alive_minus_one_keeps_models_loaded_until_ollama_stops():
    settings = get_settings({"OLLAMA_KEEP_ALIVE_MINUTES": "-1"})
    assert get_chat_model(settings).keep_alive == -1
    assert get_embeddings(settings).keep_alive == -1


def test_voyage_embeddings_use_settings():
    from rag.voyage import VoyageEmbeddings

    settings = get_settings({"EMBEDDING_PROVIDER": "voyage", "VOYAGE_API_KEY": "pa-test"})
    embeddings = get_embeddings(settings)
    assert isinstance(embeddings, VoyageEmbeddings)
    assert embeddings.model == "voyage-4"


def test_unknown_providers_are_rejected():
    settings = get_settings({})
    with pytest.raises(ValueError, match="Unsupported LLM provider"):
        get_chat_model(replace(settings, llm_provider="other"))
    with pytest.raises(ValueError, match="Unsupported embedding provider"):
        get_embeddings(replace(settings, embedding_provider="other"))
    with pytest.raises(ValueError, match="Unsupported vector store"):
        get_vector_store(replace(settings, vector_store="other"), embeddings=None)


def test_pgvector_requires_database_url():
    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        get_vector_store(get_settings({}), embeddings=None)


def test_error_groups_cover_the_backends_failures():
    import httpx
    import ollama
    import psycopg
    import sqlalchemy.exc

    from rag.providers import model_errors, unavailable_errors

    unavailable = unavailable_errors()
    # the Ollama client raises the built-in ConnectionError when it can't connect
    assert isinstance(ConnectionError("Failed to connect to Ollama"), unavailable)
    assert isinstance(psycopg.OperationalError("down"), unavailable)
    assert isinstance(sqlalchemy.exc.OperationalError("SELECT 1", {}, Exception("down")), unavailable)
    assert isinstance(ollama.ResponseError("out of memory", 500), model_errors())
    assert isinstance(httpx.ReadTimeout("slow"), model_errors())
    assert not isinstance(ollama.ResponseError("x"), unavailable)


def test_claude_chat_model_uses_settings():
    from rag.claude import ClaudeChatModel

    settings = get_settings({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-ant-test", "CLAUDE_EFFORT": "low"})
    chat = get_chat_model(settings)
    assert isinstance(chat, ClaudeChatModel)
    assert (chat.model, chat.effort) == ("claude-opus-5-5", "low")
    assert chat.client.api_key == "sk-ant-test"


def test_claude_errors_map_to_unavailable_and_model_failed():
    import anthropic
    import httpx2

    from rag.claude import ClaudeIncomplete
    from rag.providers import model_errors, unavailable_errors

    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    assert isinstance(anthropic.APIConnectionError(request=request), unavailable_errors())
    assert not isinstance(anthropic.APIConnectionError(request=request), model_errors())
    # a timeout means Claude was reached but took too long: a failed model call, not an outage
    assert isinstance(anthropic.APITimeoutError(request=request), model_errors())
    too_many = anthropic.RateLimitError("slow down", response=httpx2.Response(429, request=request), body=None)
    bad_key = anthropic.AuthenticationError("bad key", response=httpx2.Response(401, request=request), body=None)
    for error in (too_many, bad_key, ClaudeIncomplete("declined")):
        assert isinstance(error, model_errors()) and not isinstance(error, unavailable_errors())


def test_keyword_search_is_bound_to_the_database_and_table():
    from rag import providers
    from rag.providers import METADATA_COLUMNS, get_keyword_search

    settings = get_settings({"DATABASE_URL": "postgresql://u:p@127.0.0.1:5433/rag", "VECTOR_TABLE": "chunks"})
    search = get_keyword_search(settings)
    assert search.func is providers.keyword_search
    assert search.args == ("postgresql://u:p@127.0.0.1:5433/rag", "chunks", list(METADATA_COLUMNS))


def test_no_keyword_search_when_hybrid_search_is_off():
    from rag.providers import get_keyword_search

    assert get_keyword_search(get_settings({"HYBRID_SEARCH": "false"})) is None
    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        get_keyword_search(get_settings({}))


@pytest.mark.parametrize(("hybrid", "ensured"), [("true", [("postgresql://u:p@127.0.0.1:5433/rag", "chunks")]),
                                                 ("false", [])])
def test_vector_store_adds_the_keyword_search_column_only_with_hybrid_search(monkeypatch, hybrid, ensured):
    import langchain_postgres

    from rag import providers

    calls = []
    monkeypatch.setattr(providers, "table_exists", lambda url, table: True)  # an existing table, maybe without it
    monkeypatch.setattr(providers, "vector_dimensions", lambda url, table: 3)  # of the same size as the model's
    monkeypatch.setattr(providers, "ensure_text_search", lambda url, table: calls.append((url, table)))
    monkeypatch.setattr(langchain_postgres.PGEngine, "from_connection_string", staticmethod(lambda url: "engine"))
    monkeypatch.setattr(langchain_postgres.PGVectorStore, "create_sync", staticmethod(lambda **kwargs: "store"))
    settings = get_settings({"DATABASE_URL": "postgresql://u:p@127.0.0.1:5433/rag", "HYBRID_SEARCH": hybrid})
    assert get_vector_store(settings, embeddings=ThreeNumbers()) == "store"
    assert calls == ensured


class ThreeNumbers:
    """Embeddings stand-in giving 3-number vectors."""

    def embed_query(self, text):
        return [0.1, 0.2, 0.3]


def test_vector_store_refuses_an_existing_table_of_another_size(monkeypatch):
    from rag import providers

    monkeypatch.setattr(providers, "table_exists", lambda url, table: True)
    monkeypatch.setattr(providers, "vector_dimensions", lambda url, table: 768)
    settings = get_settings({"DATABASE_URL": "postgresql://u:p@127.0.0.1:5433/rag", "VECTOR_TABLE": "chunks"})
    with pytest.raises(ValueError, match="VECTOR_TABLE chunks holds 768-dimension vectors"):
        get_vector_store(settings, embeddings=ThreeNumbers())


def test_get_extractor_needs_anthropic():
    from rag.claude import ClaudeJsonExtractor
    from rag.providers import get_extractor

    message = "Preparing comparisons needs LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY"
    with pytest.raises(ValueError, match=message):
        get_extractor(get_settings({}))
    with pytest.raises(ValueError, match=message):
        get_extractor(get_settings({"LLM_PROVIDER": "anthropic"}))  # no key
    settings = get_settings({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-ant-test",
                             "EXTRACTION_MODEL": "claude-sonnet-5-5", "CLAUDE_EFFORT": "high"})
    extractor = get_extractor(settings)
    assert isinstance(extractor, ClaudeJsonExtractor)
    assert (extractor.model, extractor.effort) == ("claude-sonnet-5-5", "high")
    assert extractor.client.api_key == "sk-ant-test"


def test_claude_clients_timeouts_and_retries():
    from rag.providers import CLAUDE_TIMEOUT_SECONDS, EXTRACTION_TIMEOUT_SECONDS, get_extractor

    settings = get_settings({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-ant-test"})
    chat = get_chat_model(settings)
    assert (chat.client.timeout, chat.client.max_retries) == (CLAUDE_TIMEOUT_SECONDS, 2)  # chat unchanged
    patient = get_chat_model(settings, timeout_seconds=600, max_retries=1)
    assert (patient.client.timeout, patient.client.max_retries) == (600, 1)
    extractor = get_extractor(settings)
    assert (extractor.client.timeout, extractor.client.max_retries) == (EXTRACTION_TIMEOUT_SECONDS, 1)
    assert EXTRACTION_TIMEOUT_SECONDS == 600


def test_backend_failure_reports_a_claude_timeout_as_a_failed_model_call():
    import anthropic
    import httpx2

    from rag.api.errors import CLAUDE_TOO_SLOW, UNAVAILABLE, backend_failure

    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    assert backend_failure(anthropic.APITimeoutError(request=request)) == (502, CLAUDE_TOO_SLOW)
    assert "too long" in CLAUDE_TOO_SLOW
    assert backend_failure(anthropic.APIConnectionError(request=request)) == (503, UNAVAILABLE)


def test_voyage_errors_map_to_unavailable_and_model_failed():
    # The voyageai SDK's errors derive only from Exception: unclassified, a revoked key was a generic 500.
    import voyageai.error as voyage

    from rag.api.errors import UNAVAILABLE, backend_failure

    for error in (voyage.APIConnectionError("down"), voyage.ServiceUnavailableError("busy"), voyage.Timeout("slow")):
        assert backend_failure(error) == (503, UNAVAILABLE)
    for error in (voyage.AuthenticationError("revoked"), voyage.RateLimitError("429"), voyage.InvalidRequestError("x")):
        status, message = backend_failure(error)
        assert status == 502 and message.startswith("The model service failed")


def test_an_existing_table_with_another_vector_size_is_refused_before_anything_changes():
    from rag.providers import check_vector_size

    check_vector_size(None, 1024, "chunks_voyage")  # a new table: nothing to compare
    check_vector_size(1024, 1024, "chunks_voyage")
    with pytest.raises(ValueError, match="VECTOR_TABLE chunks holds 768-dimension vectors, but the embedding model "
                                         "gives 1024"):
        check_vector_size(768, 1024, "chunks")


def test_the_rewrite_model_is_claude_haiku_at_low_effort_with_a_short_timeout():
    from rag.claude import ClaudeChatModel
    from rag.providers import REWRITE_TIMEOUT_SECONDS, get_rewrite_model

    settings = get_settings({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-ant-test", "CLAUDE_EFFORT": "high"})
    rewrite = get_rewrite_model(settings)
    assert isinstance(rewrite, ClaudeChatModel)
    assert (rewrite.model, rewrite.effort) == ("claude-haiku-5-5", "low")  # not CLAUDE_EFFORT: a small task
    assert (rewrite.client.timeout, rewrite.client.max_retries) == (REWRITE_TIMEOUT_SECONDS, 1)
    assert REWRITE_TIMEOUT_SECONDS <= 30  # a person waits for it before the search even starts
    assert get_chat_model(settings).model == "claude-opus-5-5"  # answers unchanged


def test_the_rewrite_model_with_ollama_is_the_local_model():
    from rag.providers import get_rewrite_model

    rewrite = get_rewrite_model(get_settings({"LLM_MODEL": "llama3.2:3b"}))
    assert isinstance(rewrite, ChatOllama)
    assert (rewrite.model, rewrite.temperature) == ("llama3.2:3b", 0)
