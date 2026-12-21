"""Pre-flight checks, so the scripts stop with one clear line when a service is down or a model is missing."""

import json
from importlib.util import find_spec
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

import psycopg

from rag import database
from rag.config import Settings


def check_services(settings: Settings, need_chat_model: bool) -> list[str]:
    """Problems that would stop the pipeline, as user-facing messages (empty = all good)."""
    models = []
    if settings.embedding_provider == "ollama":
        models.append(settings.embedding_model)
    if need_chat_model and settings.llm_provider == "ollama":
        models.append(settings.llm_model)

    problems = _ollama_problems(settings.ollama_base_url, models) if models else []
    if need_chat_model and settings.llm_provider == "anthropic":
        problems += _claude_problems(settings)
    if settings.embedding_provider == "voyage":
        problems += _voyage_problems(settings)
    if settings.embedding_provider == "fastembed" and find_spec("fastembed") is None:
        problems.append("The fastembed package is not installed. Run: pip install -e \".[local]\"")
    if settings.vector_store == "pgvector":
        problems += _database_problems(settings.database_url)
    return problems


def check_extraction_services(settings: Settings, need_claude: bool) -> list[str]:
    """Problems for extracting release-note changes: the database, and with `need_claude` the Claude setup.
    Ollama is not used, so it is not checked."""
    problems = _database_problems(settings.database_url)
    if need_claude:
        if settings.llm_provider != "anthropic":
            problems.append("Preparing comparisons needs LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY")
        else:
            problems += _claude_problems(settings)
    return problems


def _ollama_problems(base_url: str, models: list[str]) -> list[str]:
    try:
        with urlopen(f"{base_url.rstrip('/')}/api/tags", timeout=5) as response:
            installed = {model["name"] for model in json.load(response)["models"]}
    except (URLError, OSError, ValueError, KeyError):
        return [f"Can't reach Ollama at {base_url}. Is it running? Start Ollama, or check OLLAMA_BASE_URL."]
    return [f"Ollama model '{m}' is not installed. Run: ollama pull {m}" for m in models if _tagged(m) not in installed]


def _claude_problems(settings: Settings) -> list[str]:
    """Only what can be checked without a paid call: the SDK is installed and a key is set. A wrong key or an
    unreachable API shows up on the first question (502 / 503)."""
    if find_spec("anthropic") is None:
        return ["The anthropic package is not installed. Run: pip install -e \".[anthropic]\""]
    if not settings.anthropic_api_key:
        return ["ANTHROPIC_API_KEY is not set. Add your Claude API key to .env (LLM_PROVIDER is anthropic)."]
    return []


def _voyage_problems(settings: Settings) -> list[str]:
    """As for Claude, no paid call: the SDK is installed and a key is set."""
    if find_spec("voyageai") is None:
        return ["The voyageai package is not installed. Run: pip install -e \".[voyage]\""]
    if not settings.voyage_api_key:
        return ["VOYAGE_API_KEY is not set. Add your Voyage AI key to .env (EMBEDDING_PROVIDER is voyage)."]
    return []


def _tagged(model: str) -> str:
    """Ollama lists "nomic-embed-text" as "nomic-embed-text:latest"."""
    return model if ":" in model else f"{model}:latest"


def _database_problems(database_url: str | None) -> list[str]:
    if not database_url:
        return ["DATABASE_URL is not set. Copy .env.example to .env (it points at the local Docker database)."]
    try:
        with database.connect(database_url):
            return []
    except psycopg.OperationalError as error:
        where = urlsplit(database.plain_database_url(database_url))  # host and port only, never the password
        reason = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
        hint = (
            "Check the user name and password in DATABASE_URL."
            if "password authentication failed" in reason
            else "For the local one: is Docker running, and did you run 'docker compose up -d'?"
        )
        return [f"Can't connect to the database at {where.hostname}:{where.port or 5432} ({reason}). {hint}"]
