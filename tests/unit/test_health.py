import io
import json
from contextlib import contextmanager
from urllib.error import URLError

import psycopg
import pytest

from rag import health
from rag.config import get_settings

SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag"})


def ollama_with(*names):
    """Stand-in for urlopen returning Ollama's /api/tags listing these models."""
    @contextmanager
    def fake_urlopen(url, timeout):
        yield io.BytesIO(json.dumps({"models": [{"name": n} for n in names]}).encode())
    return fake_urlopen


@contextmanager
def db_ok(url):
    yield object()


def db_down(url):
    raise psycopg.OperationalError("connection timeout expired")


@pytest.fixture(autouse=True)
def healthy(monkeypatch):
    monkeypatch.setattr(health, "urlopen", ollama_with("gemma3:4b", "nomic-embed-text:latest"))
    monkeypatch.setattr(health.database, "connect", db_ok)


def test_all_good():
    assert health.check_services(SETTINGS, need_chat_model=True) == []


def test_ollama_not_running(monkeypatch):
    def refuse(url, timeout):
        raise URLError("connection refused")
    monkeypatch.setattr(health, "urlopen", refuse)
    assert health.check_services(SETTINGS, need_chat_model=True) == [
        "Can't reach Ollama at http://127.0.0.1:11434. Is it running? Start Ollama, or check OLLAMA_BASE_URL."
    ]


def test_missing_chat_model_is_named_with_the_fix(monkeypatch):
    monkeypatch.setattr(health, "urlopen", ollama_with("nomic-embed-text:latest"))
    assert health.check_services(SETTINGS, need_chat_model=True) == [
        "Ollama model 'gemma3:4b' is not installed. Run: ollama pull gemma3:4b"
    ]


CLAUDE = {"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag", "LLM_PROVIDER": "anthropic"}


def test_claude_needs_only_the_embedding_model_from_ollama_and_a_key(monkeypatch):
    monkeypatch.setattr(health, "urlopen", ollama_with("nomic-embed-text:latest"))  # no gemma3:4b
    assert health.check_services(get_settings({**CLAUDE, "ANTHROPIC_API_KEY": "sk-ant-x"}),
                                 need_chat_model=True) == []


def test_claude_without_a_key_says_how_to_fix_it(monkeypatch):
    monkeypatch.setattr(health, "urlopen", ollama_with("nomic-embed-text:latest"))
    assert health.check_services(get_settings(CLAUDE), need_chat_model=True) == [
        "ANTHROPIC_API_KEY is not set. Add your Claude API key to .env (LLM_PROVIDER is anthropic)."
    ]
    assert health.check_services(get_settings(CLAUDE), need_chat_model=False) == []  # ingest doesn't need it


def test_claude_without_the_sdk_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(health, "urlopen", ollama_with("nomic-embed-text:latest"))
    monkeypatch.setattr(health, "find_spec", lambda name: None)
    assert health.check_services(get_settings({**CLAUDE, "ANTHROPIC_API_KEY": "sk-ant-x"}),
                                 need_chat_model=True) == [
        "The anthropic package is not installed. Run: pip install -e \".[anthropic]\""
    ]


def test_chat_model_not_needed_for_ingest(monkeypatch):
    monkeypatch.setattr(health, "urlopen", ollama_with("nomic-embed-text:latest"))
    assert health.check_services(SETTINGS, need_chat_model=False) == []


def test_database_down_message_hides_password(monkeypatch):
    monkeypatch.setattr(health.database, "connect", db_down)
    [message] = health.check_services(SETTINGS, need_chat_model=False)
    assert message.startswith("Can't connect to the database at 127.0.0.1:5433 (connection timeout expired).")
    assert "docker compose up -d" in message
    assert "secret" not in message


def test_wrong_password_gets_its_own_hint(monkeypatch):
    def bad_password(url):
        raise psycopg.OperationalError('FATAL:  password authentication failed for user "rag"')
    monkeypatch.setattr(health.database, "connect", bad_password)
    [message] = health.check_services(SETTINGS, need_chat_model=False)
    assert message.endswith("Check the user name and password in DATABASE_URL.")
    assert "docker compose" not in message


def test_missing_database_url():
    [message] = health.check_services(get_settings({}), need_chat_model=False)
    assert message.startswith("DATABASE_URL is not set")


def test_extraction_checks_ignore_ollama(monkeypatch):
    def down(url, timeout):
        raise URLError("refused")

    monkeypatch.setattr(health, "urlopen", down)
    assert health.check_extraction_services(SETTINGS, need_claude=False) == []


def test_extraction_checks_report_the_database(monkeypatch):
    monkeypatch.setattr(health.database, "connect", db_down)
    problems = health.check_extraction_services(SETTINGS, need_claude=False)
    assert len(problems) == 1 and "Can't connect to the database" in problems[0]


def test_extraction_checks_claude_only_when_needed(monkeypatch):
    monkeypatch.setattr(health, "find_spec", lambda name: object())
    ollama_settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "LLM_PROVIDER": "ollama"})
    no_key = get_settings({"DATABASE_URL": SETTINGS.database_url, "LLM_PROVIDER": "anthropic",
                           "ANTHROPIC_API_KEY": ""})
    with_key = get_settings({"DATABASE_URL": SETTINGS.database_url, "LLM_PROVIDER": "anthropic",
                             "ANTHROPIC_API_KEY": "sk-test"})
    assert health.check_extraction_services(ollama_settings, need_claude=False) == []
    assert health.check_extraction_services(no_key, need_claude=False) == []
    assert "LLM_PROVIDER=anthropic" in health.check_extraction_services(ollama_settings, need_claude=True)[0]
    assert "ANTHROPIC_API_KEY is not set" in health.check_extraction_services(no_key, need_claude=True)[0]
    assert health.check_extraction_services(with_key, need_claude=True) == []


VOYAGE = {"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag", "EMBEDDING_PROVIDER": "voyage"}


def test_voyage_embeddings_need_no_ollama_embedding_model_but_a_key(monkeypatch):
    monkeypatch.setattr(health, "urlopen", ollama_with("gemma3:4b"))  # no nomic-embed-text
    monkeypatch.setattr(health, "_database_problems", lambda url: [])
    assert health.check_services(get_settings({**VOYAGE, "VOYAGE_API_KEY": "pa-x"}), need_chat_model=True) == []
    assert health.check_services(get_settings(VOYAGE), need_chat_model=False) == [
        "VOYAGE_API_KEY is not set. Add your Voyage AI key to .env (EMBEDDING_PROVIDER is voyage)."
    ]


def test_voyage_without_the_sdk_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(health, "urlopen", ollama_with("gemma3:4b"))
    monkeypatch.setattr(health, "_database_problems", lambda url: [])
    monkeypatch.setattr(health, "find_spec", lambda name: None)
    assert health.check_services(get_settings({**VOYAGE, "VOYAGE_API_KEY": "pa-x"}), need_chat_model=False) == [
        "The voyageai package is not installed. Run: pip install -e \".[voyage]\""
    ]
