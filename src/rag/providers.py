"""The only module that knows which model backends are used.

Everything else asks here for a chat model or embeddings and works with
LangChain's standard interfaces, so switching to Azure later means adding
a branch here, not changing callers.
"""

from contextlib import AbstractContextManager
from functools import partial
from typing import TYPE_CHECKING

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.vectorstores import VectorStore

from rag.config import Settings
from rag.database import async_database_url, table_exists, vector_dimensions
from rag.ingestion.passages import PassageStore, open_passage_store
from rag.retrieval.keyword import ensure_text_search, keyword_search
from rag.retrieval.search import KeywordSearch

if TYPE_CHECKING:
    from rag.comparison.extract import Extractor

# Chunk metadata kept as real table columns, so retrieval can filter on them in SQL.
METADATA_COLUMNS = {
    "source": "TEXT",
    "file_hash": "TEXT",
    "product": "TEXT",
    "version": "TEXT",
    "doc_type": "TEXT",
    "page": "INTEGER",
    "embedding_model": "TEXT",
}


def get_chat_model(settings: Settings, timeout_seconds: float | None = None,
                   max_retries: int | None = None) -> BaseChatModel:
    """The chat model. For Claude, `timeout_seconds` and `max_retries` replace the client's defaults
    (CLAUDE_TIMEOUT_SECONDS, CLAUDE_MAX_RETRIES), e.g. for the version comparison's longer answers."""
    if settings.llm_provider == "ollama":
        from langchain_ollama import ChatOllama

        # temperature 0: answers about documentation should be consistent, not creative
        return ChatOllama(model=settings.llm_model, base_url=settings.ollama_base_url, temperature=0,
                          keep_alive=_keep_alive_seconds(settings))
    if settings.llm_provider == "anthropic":
        import anthropic

        from rag.claude import ClaudeChatModel

        # The SDK retries connection errors, timeouts, 429 and 5xx itself (max_retries times, with backoff).
        client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key,
            timeout=CLAUDE_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds,
            max_retries=CLAUDE_MAX_RETRIES if max_retries is None else max_retries)
        return ClaudeChatModel(model=settings.llm_model, effort=settings.claude_effort, client=client)
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider!r}")


def get_rewrite_model(settings: Settings) -> BaseChatModel:
    """The model that rewrites a follow-up question into a complete one (REWRITE_MODEL). With Claude: low effort, a
    short timeout and one retry, since the person waits for it before the search starts, and a failure only means
    the question is searched as asked. With Ollama: like the chat model."""
    if settings.llm_provider == "anthropic":
        import anthropic

        from rag.claude import ClaudeChatModel

        client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=REWRITE_TIMEOUT_SECONDS,
                                     max_retries=1)
        return ClaudeChatModel(model=settings.rewrite_model, effort="low", client=client)
    if settings.llm_provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(model=settings.rewrite_model, base_url=settings.ollama_base_url, temperature=0,
                          keep_alive=_keep_alive_seconds(settings))
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider!r}")


# Rewriting a question takes a second or two; past this the question is searched as asked.
REWRITE_TIMEOUT_SECONDS = 20
# An answer normally takes seconds; this only stops a stuck call from holding a request for the SDK's 10 minutes.
CLAUDE_TIMEOUT_SECONDS = 120
CLAUDE_MAX_RETRIES = 2  # the SDK's default
# A version comparison's answer summarises up to hundreds of items and can take minutes; a retry repeats all of
# that, so only one.
COMPARISON_TIMEOUT_SECONDS = 600
COMPARISON_MAX_RETRIES = 1
# One streamed extraction batch can write a long JSON list after its thinking, which takes minutes. Every retry is
# paid again, so only one.
EXTRACTION_TIMEOUT_SECONDS = 600
EXTRACTION_MAX_RETRIES = 1


def get_extractor(settings: Settings) -> "Extractor":
    """Claude answering in JSON, for extracting the version comparison's change list (EXTRACTION_MODEL)."""
    if settings.llm_provider != "anthropic" or not settings.anthropic_api_key:
        raise ValueError("Preparing comparisons needs LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY")
    import anthropic

    from rag.claude import ClaudeJsonExtractor

    client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=EXTRACTION_TIMEOUT_SECONDS,
                                 max_retries=EXTRACTION_MAX_RETRIES)
    return ClaudeJsonExtractor(client, settings.extraction_model, settings.claude_effort)


def get_embeddings(settings: Settings) -> Embeddings:
    if settings.embedding_provider == "ollama":
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(model=settings.embedding_model, base_url=settings.ollama_base_url,
                                keep_alive=_keep_alive_seconds(settings))
    if settings.embedding_provider == "voyage":
        from rag.voyage import voyage_embeddings

        return voyage_embeddings(settings.voyage_api_key, settings.embedding_model)
    if settings.embedding_provider == "fastembed":
        from rag.local_embeddings import LocalEmbeddings

        return LocalEmbeddings(settings.embedding_model, settings.embedding_cache_dir, settings.embedding_threads)
    raise ValueError(f"Unsupported embedding provider: {settings.embedding_provider!r}")


def _keep_alive_seconds(settings: Settings) -> int:
    """Sent with every Ollama call. Ollama's own default unloads a model after 5 idle minutes, and reloading
    gemma3:4b on a laptop CPU added 15-29 s to the next answer."""
    minutes = settings.ollama_keep_alive_minutes
    return -1 if minutes == -1 else minutes * 60


def get_vector_store(settings: Settings, embeddings: Embeddings) -> VectorStore:
    """Connect to the vector store, creating its table on first use (and, with HYBRID_SEARCH, its full-text search
    column and index, added to an existing table too)."""
    if settings.vector_store == "pgvector":
        return _pgvector_store(settings, embeddings)
    raise ValueError(f"Unsupported vector store: {settings.vector_store!r}")


def open_passages(settings: Settings) -> AbstractContextManager[PassageStore]:
    """Where an ingestion run writes, held by one run at a time (IngestionRunning otherwise). Call get_vector_store()
    first: it creates the table."""
    if settings.vector_store == "pgvector":
        if not settings.database_url:
            raise ValueError("DATABASE_URL is required when VECTOR_STORE is pgvector")
        return open_passage_store(settings.database_url, settings.vector_table, list(METADATA_COLUMNS))
    raise ValueError(f"Unsupported vector store: {settings.vector_store!r}")


def get_keyword_search(settings: Settings) -> KeywordSearch | None:
    """The keyword half of hybrid retrieval, or None when HYBRID_SEARCH is off. Call get_vector_store() first: it
    adds the column this searches."""
    if not settings.hybrid_search:
        return None
    if settings.vector_store == "pgvector":
        if not settings.database_url:
            raise ValueError("DATABASE_URL is required when VECTOR_STORE is pgvector")
        return partial(keyword_search, settings.database_url, settings.vector_table, list(METADATA_COLUMNS))
    raise ValueError(f"Unsupported vector store: {settings.vector_store!r}")


def unavailable_errors() -> tuple[type[Exception], ...]:
    """Exceptions meaning Ollama, the Claude API or the database couldn't be reached (refused, timed out,
    dropped). anthropic.APITimeoutError is a subclass of the connection error listed here, but means Claude was
    reached and took too long: it is also in model_errors() and timeout_errors(), so check those first."""
    import psycopg
    from sqlalchemy.exc import InterfaceError, OperationalError

    # OSError covers the Ollama client's ConnectionError and asyncpg's refused/timed-out connections.
    errors: tuple[type[Exception], ...] = (OSError, psycopg.OperationalError, OperationalError, InterfaceError)
    anthropic = _anthropic()
    if anthropic is not None:
        errors += (anthropic.APIConnectionError,)  # includes APITimeoutError
    voyage = _voyage_errors()
    if voyage is not None:
        errors += (voyage.APIConnectionError, voyage.ServiceUnavailableError, voyage.Timeout)
    return errors


def model_errors() -> tuple[type[Exception], ...]:
    """Exceptions meaning the model service was reached but the call failed (e.g. not enough memory, a bad API
    key, rate limits, or Claude declining)."""
    import httpx

    from rag.claude import ClaudeIncomplete

    errors: tuple[type[Exception], ...] = (httpx.HTTPError, ClaudeIncomplete)
    try:  # a Claude-only server doesn't install the ollama package
        from ollama import ResponseError
    except ImportError:
        pass
    else:
        errors += (ResponseError,)
    anthropic = _anthropic()
    if anthropic is not None:
        errors += (anthropic.APIStatusError, anthropic.APITimeoutError)
    voyage = _voyage_errors()
    if voyage is not None:
        # The voyageai SDK's errors derive only from Exception. Its connection, outage and timeout errors are in
        # unavailable_errors(), which callers check first; everything else (a rejected key, a rate limit) is here.
        errors += (voyage.VoyageError,)
    return errors


def timeout_errors() -> tuple[type[Exception], ...]:
    """Exceptions meaning Claude was reached but didn't answer in time (a failed model call, not an outage)."""
    anthropic = _anthropic()
    return (anthropic.APITimeoutError,) if anthropic is not None else ()


def run_stopping_errors() -> tuple[type[Exception], ...]:
    """Besides unavailable_errors(): errors that will repeat for every request of a run, so a batch job (preparing
    comparisons) stops instead of paying for more calls: a rejected or unauthorised API key."""
    anthropic = _anthropic()
    if anthropic is None:
        return ()
    return (anthropic.AuthenticationError, anthropic.PermissionDeniedError)


def _voyage_errors():
    """The voyageai SDK's error module, or None where the optional "voyage" dependencies aren't installed."""
    try:
        import voyageai.error
    except ImportError:
        return None
    return voyageai.error


def check_vector_size(existing: int | None, wanted: int, table: str) -> None:
    """Refuse an existing vector table whose vectors have another size than the embedding model gives (None = no
    such table yet). Without it, switching EMBEDDING_PROVIDER but keeping VECTOR_TABLE failed only while indexing,
    after the first file's old chunks had been deleted."""
    if existing is not None and existing != wanted:
        raise ValueError(
            f"VECTOR_TABLE {table} holds {existing}-dimension vectors, but the embedding model gives {wanted}. "
            "Each embedding model needs its own table: set VECTOR_TABLE to a new name (or the table made for this "
            "model) and index the documents into it."
        )


def _anthropic():
    """The Anthropic SDK module, or None where the optional "anthropic" dependencies aren't installed."""
    try:
        import anthropic
    except ImportError:
        return None
    return anthropic


def _pgvector_store(settings: Settings, embeddings: Embeddings) -> VectorStore:
    from langchain_postgres import Column, PGEngine, PGVectorStore

    if not settings.database_url:
        raise ValueError("DATABASE_URL is required when VECTOR_STORE is pgvector")

    engine = PGEngine.from_connection_string(url=async_database_url(settings.database_url))
    size = len(embeddings.embed_query("dimension probe"))
    if table_exists(settings.database_url, settings.vector_table):
        check_vector_size(vector_dimensions(settings.database_url, settings.vector_table), size, settings.vector_table)
    else:
        engine.init_vectorstore_table(
            table_name=settings.vector_table,
            vector_size=size,
            metadata_columns=[Column(name, sql_type) for name, sql_type in METADATA_COLUMNS.items()],
        )
    if settings.hybrid_search:
        ensure_text_search(settings.database_url, settings.vector_table)
    return PGVectorStore.create_sync(
        engine=engine,
        embedding_service=embeddings,
        table_name=settings.vector_table,
        metadata_columns=list(METADATA_COLUMNS),
    )
