"""Application settings, loaded from the environment / .env file."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from dotenv import load_dotenv

SUPPORTED_LLM_PROVIDERS = {"ollama", "anthropic"}
# Anthropic offers no embeddings. Voyage AI is hosted (key); "fastembed" runs an open-source model inside this
# process (no key, no separate service: rag.local_embeddings).
SUPPORTED_EMBEDDING_PROVIDERS = {"ollama", "voyage", "fastembed"}
DEFAULT_EMBEDDING_MODELS = {"ollama": "nomic-embed-text", "voyage": "voyage-4", "fastembed": "BAAI/bge-base-en-v1.5"}
SUPPORTED_VECTOR_STORES = {"pgvector"}
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_LLM_MODELS = {"ollama": "gemma3:4b", "anthropic": "claude-opus-5-5"}
# The model that rewrites a follow-up question into a complete one: a small task, so with Claude the small model;
# with Ollama the answering model (no second model to pull and keep loaded).
DEFAULT_REWRITE_MODELS = {"anthropic": "claude-haiku-5-5"}
# Passages per question. More of them hold the answer more often (28 questions, bge-small, 2026-12-25: 21 with 3,
# 27 with 8); a local model takes minutes longer to read them.
DEFAULT_PASSAGES = {"ollama": 3, "anthropic": 8}
MAX_PASSAGES = 20


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llm_model: str
    embedding_provider: str
    embedding_model: str
    ollama_base_url: str
    ollama_keep_alive_minutes: int  # how long Ollama keeps a model loaded after a call; -1 = until Ollama stops
    chunk_size: int
    chunk_overlap: int
    # Retrieval keeps up to preferred_doc_type_slots of the passages for this document type (None = off), if
    # within preferred_doc_type_max_gap of the closest passage's distance (see retrieval.search.Preference).
    preferred_doc_type: str | None
    preferred_doc_type_slots: int
    preferred_doc_type_max_gap: float
    # Hybrid retrieval: also search the chunks by keyword (PostgreSQL full-text search) and merge both rankings
    # with Reciprocal Rank Fusion, a passage scoring 1 / (hybrid_rrf_k + its rank) per list (retrieval.search.fuse).
    hybrid_search: bool
    hybrid_rrf_k: int
    # With no version chosen, a passage repeated across versions counts once, as its newest version
    # (retrieval.search.drop_version_duplicates).
    dedupe_versions: bool
    documents_dir: str
    max_upload_mb: int  # largest file the document library accepts
    database_url: str | None
    vector_store: str
    vector_table: str
    api_cors_origins: tuple[str, ...]  # browser origins allowed to call the HTTP API
    frontend_dist: str | None  # built web app (frontend/dist) the API serves at /; None = API only
    question_log: str | None  # file the API appends one JSON line per /chat question to (rag.question_log); None = off
    # With LLM_PROVIDER=anthropic: how much Claude thinks before answering (CLAUDE_EFFORTS), and the API key.
    claude_effort: str = "medium"
    anthropic_api_key: str | None = field(default=None, repr=False)
    # The Claude model that extracts the change list from release notes (version comparison); needs the key above.
    extraction_model: str = "claude-opus-5-5"
    # With EMBEDDING_PROVIDER=voyage: the Voyage AI API key. Kept out of repr().
    voyage_api_key: str | None = field(default=None, repr=False)
    # Start each chunk with a line naming its document, product, version and type (ingestion.chunking); part of
    # the index fingerprint only when on, so turning it on re-indexes and leaving it off changes nothing.
    chunk_context: bool = False
    # With EMBEDDING_PROVIDER=fastembed: where the model files are kept (None = fastembed's own cache folder; set it
    # on a server that can't download them, after copying them there) and how many CPU threads to use (None = all).
    embedding_cache_dir: str | None = None
    embedding_threads: int | None = None
    # Sign-in (rag.api.auth): how long a session lasts from sign-in, and whether its cookie is marked Secure (sent
    # only over HTTPS; browsers also accept it on http://localhost and http://127.0.0.1 during development).
    session_hours: int = 8
    session_cookie_secure: bool = True
    # How many proxies stand between the internet and this app; tells sign-in limits where the visitor's address is in
    # X-Forwarded-For (rag.auth.attempts.client_address). 0 = none, the header is ignored.
    trusted_proxy_count: int = 0
    # Follow-up questions (rag.generation.rewrite): with an earlier turn sent along, the question is first rewritten
    # into a complete one by rewrite_model (same provider as LLM_PROVIDER). Off = every question is searched as asked.
    follow_ups: bool = True
    rewrite_model: str = ""
    # How many passages an answer is based on when the request doesn't say.
    passages_per_question: int = 3
    # Chat limits per user, with LLM_PROVIDER=anthropic only (rag.chat_limits); 0 = no such limit.
    chat_daily_limit: int = 50
    chat_per_minute_limit: int = 5


def get_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build settings from `env`, or from os.environ after loading .env."""
    if env is None:
        load_dotenv()
        env = os.environ

    llm_provider = env.get("LLM_PROVIDER") or "ollama"
    embedding_provider = env.get("EMBEDDING_PROVIDER") or "ollama"
    settings = Settings(
        llm_provider=llm_provider,
        llm_model=env.get("LLM_MODEL") or DEFAULT_LLM_MODELS.get(llm_provider, ""),
        embedding_provider=embedding_provider,
        embedding_model=env.get("EMBEDDING_MODEL") or DEFAULT_EMBEDDING_MODELS.get(embedding_provider, ""),
        ollama_base_url=env.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        ollama_keep_alive_minutes=_int(env, "OLLAMA_KEEP_ALIVE_MINUTES", 30),
        chunk_size=_int(env, "CHUNK_SIZE", 1000),
        chunk_overlap=_int(env, "CHUNK_OVERLAP", 150),
        preferred_doc_type=env.get("PREFERRED_DOC_TYPE", "").strip() or None,  # off unless set (see .env.example)
        preferred_doc_type_slots=_int(env, "PREFERRED_DOC_TYPE_SLOTS", 2),
        preferred_doc_type_max_gap=_float(env, "PREFERRED_DOC_TYPE_MAX_GAP", 0.15),
        hybrid_search=_bool(env, "HYBRID_SEARCH", True),
        hybrid_rrf_k=_int(env, "HYBRID_RRF_K", 10),
        dedupe_versions=_bool(env, "DEDUPE_VERSIONS", True),
        documents_dir=env.get("DOCUMENTS_DIR", "documents"),
        max_upload_mb=_int(env, "MAX_UPLOAD_MB", 50),
        database_url=env.get("DATABASE_URL") or None,
        vector_store=env.get("VECTOR_STORE", "pgvector"),
        vector_table=env.get("VECTOR_TABLE", "chunks"),
        api_cors_origins=_list(env.get("API_CORS_ORIGINS") or "http://localhost:5173"),
        frontend_dist=(env.get("FRONTEND_DIST") or "").strip() or None,
        question_log=(env.get("QUESTION_LOG") or "").strip() or None,
        claude_effort=(env.get("CLAUDE_EFFORT") or "medium").strip().lower(),
        anthropic_api_key=(env.get("ANTHROPIC_API_KEY") or "").strip() or None,
        extraction_model=(env.get("EXTRACTION_MODEL") or "").strip() or "claude-opus-5-5",
        voyage_api_key=(env.get("VOYAGE_API_KEY") or "").strip() or None,
        chunk_context=_bool(env, "CHUNK_CONTEXT", False),
        embedding_cache_dir=(env.get("EMBEDDING_CACHE_DIR") or "").strip() or None,
        embedding_threads=_int(env, "EMBEDDING_THREADS", 0) or None,
        session_hours=_int(env, "SESSION_HOURS", 8),
        session_cookie_secure=_bool(env, "SESSION_COOKIE_SECURE", True),
        trusted_proxy_count=_int(env, "TRUSTED_PROXY_COUNT", 0),
        follow_ups=_bool(env, "FOLLOW_UPS", True),
        rewrite_model=((env.get("REWRITE_MODEL") or "").strip() or DEFAULT_REWRITE_MODELS.get(llm_provider)
                       or env.get("LLM_MODEL") or DEFAULT_LLM_MODELS.get(llm_provider, "")),
        passages_per_question=_int(env, "PASSAGES_PER_QUESTION", DEFAULT_PASSAGES.get(llm_provider, 3)),
        chat_daily_limit=_int(env, "CHAT_DAILY_LIMIT", 50),
        chat_per_minute_limit=_int(env, "CHAT_PER_MINUTE_LIMIT", 5),
    )
    _validate(settings)
    return settings


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number, got {raw!r}") from None


def _float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = (env.get(name) or "").strip().lower()
    if raw == "":
        return default
    if raw in ("true", "1", "yes", "on"):
        return True
    if raw in ("false", "0", "no", "off"):
        return False
    raise ValueError(f"{name} must be true or false, got {env.get(name)!r}")


def _list(raw: str) -> tuple[str, ...]:
    """Comma-separated values, trimmed, empty items dropped."""
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _validate(s: Settings) -> None:
    for name, provider, supported in (("LLM_PROVIDER", s.llm_provider, SUPPORTED_LLM_PROVIDERS),
                                      ("EMBEDDING_PROVIDER", s.embedding_provider, SUPPORTED_EMBEDDING_PROVIDERS)):
        if provider not in supported:
            raise ValueError(f"{name} {provider!r} is not supported; use one of {sorted(supported)}")
    if s.llm_provider == "anthropic" and not s.llm_model.startswith("claude-"):
        raise ValueError(f"LLM_MODEL {s.llm_model!r} is not a Claude model; set e.g. LLM_MODEL=claude-opus-5-5, "
                         "or remove the line to use that default")
    if s.embedding_provider == "voyage" and not s.embedding_model.startswith("voyage-"):
        raise ValueError(f"EMBEDDING_MODEL {s.embedding_model!r} is not a Voyage model; set e.g. "
                         "EMBEDDING_MODEL=voyage-4, or remove the line to use that default")
    if not s.extraction_model.startswith("claude-"):
        raise ValueError(f"EXTRACTION_MODEL {s.extraction_model!r} is not a Claude model; set e.g. "
                         "EXTRACTION_MODEL=claude-opus-5-5, or remove the line to use that default")
    if s.llm_provider == "anthropic" and not s.rewrite_model.startswith("claude-"):
        raise ValueError(f"REWRITE_MODEL {s.rewrite_model!r} is not a Claude model; set e.g. "
                         "REWRITE_MODEL=claude-haiku-5-5, or remove the line to use that default")
    if s.claude_effort not in CLAUDE_EFFORTS:
        raise ValueError(f"CLAUDE_EFFORT must be one of {', '.join(CLAUDE_EFFORTS)}, got {s.claude_effort!r}")
    if s.vector_store not in SUPPORTED_VECTOR_STORES:
        raise ValueError(
            f"VECTOR_STORE {s.vector_store!r} is not supported; use one of {sorted(SUPPORTED_VECTOR_STORES)}"
        )
    if not s.vector_table.isidentifier():
        raise ValueError(f"VECTOR_TABLE must be a plain table name, got {s.vector_table!r}")
    if s.ollama_keep_alive_minutes < -1:
        raise ValueError("OLLAMA_KEEP_ALIVE_MINUTES must be -1 (keep loaded) or a number of minutes from 0")
    if s.chunk_size <= 0:
        raise ValueError("CHUNK_SIZE must be greater than 0")
    if not 0 <= s.chunk_overlap < s.chunk_size:
        raise ValueError("CHUNK_OVERLAP must be at least 0 and smaller than CHUNK_SIZE")
    if s.preferred_doc_type_slots < 0:
        raise ValueError("PREFERRED_DOC_TYPE_SLOTS must be 0 (off) or more")
    if not 0 <= s.preferred_doc_type_max_gap <= 2:
        raise ValueError("PREFERRED_DOC_TYPE_MAX_GAP must be a cosine distance from 0 to 2")
    if s.hybrid_rrf_k < 0:
        raise ValueError("HYBRID_RRF_K must be 0 or more")
    if s.embedding_threads is not None and s.embedding_threads < 0:
        raise ValueError("EMBEDDING_THREADS must be 0 (all CPU threads) or more")
    if not 1 <= s.session_hours <= 168:
        raise ValueError("SESSION_HOURS must be from 1 to 168 (a week)")
    if not 0 <= s.trusted_proxy_count <= 10:
        raise ValueError("TRUSTED_PROXY_COUNT must be from 0 (no proxy in front) to 10")
    if not 1 <= s.passages_per_question <= MAX_PASSAGES:
        raise ValueError(f"PASSAGES_PER_QUESTION must be from 1 to {MAX_PASSAGES}")
    for name, limit in (("CHAT_DAILY_LIMIT", s.chat_daily_limit), ("CHAT_PER_MINUTE_LIMIT", s.chat_per_minute_limit)):
        if limit < 0:
            raise ValueError(f"{name} must be 0 (no limit) or more")
    if s.max_upload_mb <= 0:
        raise ValueError("MAX_UPLOAD_MB must be greater than 0")
