import pytest

from rag.config import get_settings


def test_defaults():
    s = get_settings({})
    assert s.llm_provider == "ollama"
    assert s.llm_model == "gemma3:4b"
    assert s.embedding_model == "nomic-embed-text"
    assert s.ollama_base_url == "http://127.0.0.1:11434"
    assert (s.chunk_size, s.chunk_overlap) == (1000, 150)
    assert s.documents_dir == "documents"
    assert s.max_upload_mb == 50
    assert s.database_url is None
    assert (s.vector_store, s.vector_table) == ("pgvector", "chunks")
    assert s.api_cors_origins == ("http://localhost:5173",)
    assert s.frontend_dist is None  # the API serves only its endpoints unless FRONTEND_DIST is set


@pytest.mark.parametrize(("raw", "expected"), [("frontend/dist", "frontend/dist"), ("  E:\\rag\\dist ", "E:\\rag\\dist"),
                                               ("", None), ("   ", None)])
def test_frontend_dist(raw, expected):
    assert get_settings({"FRONTEND_DIST": raw}).frontend_dist == expected


@pytest.mark.parametrize(("raw", "expected"), [(None, None), ("", None), ("   ", None),
                                               (" E:\\rag\\logs\\questions.jsonl ", "E:\\rag\\logs\\questions.jsonl")])
def test_question_log_is_off_unless_named(raw, expected):
    assert get_settings({} if raw is None else {"QUESTION_LOG": raw}).question_log == expected



def test_the_old_admin_key_setting_is_ignored():
    # Replaced by user roles: a .env that still has ADMIN_KEY gives it no meaning and no field.
    assert not hasattr(get_settings({"ADMIN_KEY": "old-key"}), "admin_key")

def test_cors_origins_are_a_comma_separated_list():
    s = get_settings({"API_CORS_ORIGINS": " http://localhost:5173, https://dms.example.com ,"})
    assert s.api_cors_origins == ("http://localhost:5173", "https://dms.example.com")


def test_overrides():
    s = get_settings({
        "LLM_MODEL": "llama3.2:3b",
        "CHUNK_SIZE": "500",
        "CHUNK_OVERLAP": "50",
        "DATABASE_URL": "postgresql://u:p@localhost:5432/rag",
    })
    assert s.llm_model == "llama3.2:3b"
    assert (s.chunk_size, s.chunk_overlap) == (500, 50)
    assert s.database_url == "postgresql://u:p@localhost:5432/rag"


def test_empty_values_fall_back_to_defaults():
    s = get_settings({"CHUNK_SIZE": "", "DATABASE_URL": ""})
    assert s.chunk_size == 1000
    assert s.database_url is None


def test_non_numeric_chunk_size():
    with pytest.raises(ValueError, match="CHUNK_SIZE must be a whole number"):
        get_settings({"CHUNK_SIZE": "big"})


def test_unsupported_provider():
    with pytest.raises(ValueError, match="LLM_PROVIDER 'azure' is not supported"):
        get_settings({"LLM_PROVIDER": "azure"})


def test_claude_settings():
    s = get_settings({"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": " sk-ant-test-key "})
    assert s.llm_provider == "anthropic"
    assert s.llm_model == "claude-opus-5-5"  # the default model for Claude
    assert s.claude_effort == "medium"
    assert s.anthropic_api_key == "sk-ant-test-key"
    assert "sk-ant-test-key" not in repr(s)  # never in a log line that prints the settings
    assert get_settings({"LLM_PROVIDER": "anthropic", "LLM_MODEL": "claude-sonnet-5-5",
                         "CLAUDE_EFFORT": "low"}).llm_model == "claude-sonnet-5-5"
    assert get_settings({}).anthropic_api_key is None


def test_claude_needs_a_claude_model_name():
    # .env keeps LLM_MODEL=gemma3:4b from the Ollama days: switching only LLM_PROVIDER must say so, not fail later
    with pytest.raises(ValueError, match="LLM_MODEL 'gemma3:4b' is not a Claude model"):
        get_settings({"LLM_PROVIDER": "anthropic", "LLM_MODEL": "gemma3:4b"})


def test_claude_effort_must_be_a_known_level():
    with pytest.raises(ValueError, match="CLAUDE_EFFORT must be one of"):
        get_settings({"LLM_PROVIDER": "anthropic", "CLAUDE_EFFORT": "extreme"})


def test_anthropic_has_no_embeddings():
    with pytest.raises(ValueError, match="EMBEDDING_PROVIDER 'anthropic' is not supported"):
        get_settings({"EMBEDDING_PROVIDER": "anthropic"})


@pytest.mark.parametrize("size, overlap", [("100", "100"), ("100", "-1"), ("0", "0")])
def test_invalid_chunking(size, overlap):
    with pytest.raises(ValueError, match="CHUNK_"):
        get_settings({"CHUNK_SIZE": size, "CHUNK_OVERLAP": overlap})


def test_keep_alive_defaults_to_30_minutes():
    assert get_settings({}).ollama_keep_alive_minutes == 30
    assert get_settings({"OLLAMA_KEEP_ALIVE_MINUTES": "-1"}).ollama_keep_alive_minutes == -1


@pytest.mark.parametrize("value", ["-2", "soon"])
def test_invalid_keep_alive(value):
    with pytest.raises(ValueError, match="OLLAMA_KEEP_ALIVE_MINUTES"):
        get_settings({"OLLAMA_KEEP_ALIVE_MINUTES": value})


def test_max_upload_mb():
    assert get_settings({"MAX_UPLOAD_MB": "200"}).max_upload_mb == 200


@pytest.mark.parametrize("value", ["0", "-5", "big"])
def test_invalid_max_upload_mb(value):
    with pytest.raises(ValueError, match="MAX_UPLOAD_MB"):
        get_settings({"MAX_UPLOAD_MB": value})


def test_unsupported_vector_store():
    with pytest.raises(ValueError, match="VECTOR_STORE 'chroma' is not supported"):
        get_settings({"VECTOR_STORE": "chroma"})


@pytest.mark.parametrize("table", ["chunks; drop table x", "my chunks", "1chunks"])
def test_vector_table_must_be_plain_name(table):
    with pytest.raises(ValueError, match="VECTOR_TABLE must be a plain table name"):
        get_settings({"VECTOR_TABLE": table})


def test_reads_os_environment(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "from-env")
    assert get_settings().llm_model == "from-env"


def test_preferred_doc_type_defaults_and_overrides():
    # Off by default: with guides loaded, keeping places for release notes pushed the right guide passage out.
    s = get_settings({})
    preference = (s.preferred_doc_type, s.preferred_doc_type_slots, s.preferred_doc_type_max_gap)
    assert preference == (None, 2, 0.15)
    s = get_settings({"PREFERRED_DOC_TYPE": " notes ", "PREFERRED_DOC_TYPE_SLOTS": "1",
                      "PREFERRED_DOC_TYPE_MAX_GAP": "0.3"})
    assert (s.preferred_doc_type, s.preferred_doc_type_slots, s.preferred_doc_type_max_gap) == ("notes", 1, 0.3)
    assert get_settings({"PREFERRED_DOC_TYPE": " "}).preferred_doc_type is None  # off


@pytest.mark.parametrize(("env", "message"), [
    ({"PREFERRED_DOC_TYPE_SLOTS": "-1"}, "PREFERRED_DOC_TYPE_SLOTS must be 0"),
    ({"PREFERRED_DOC_TYPE_MAX_GAP": "-0.1"}, "PREFERRED_DOC_TYPE_MAX_GAP must be a cosine distance"),
    ({"PREFERRED_DOC_TYPE_MAX_GAP": "close"}, "PREFERRED_DOC_TYPE_MAX_GAP must be a number"),
])
def test_invalid_preferred_doc_type_settings(env, message):
    with pytest.raises(ValueError, match=message):
        get_settings(env)


def test_hybrid_search_is_on_by_default():
    s = get_settings({})
    assert (s.hybrid_search, s.hybrid_rrf_k) == (True, 10)
    assert get_settings({"HYBRID_RRF_K": "60"}).hybrid_rrf_k == 60


@pytest.mark.parametrize(("raw", "expected"), [("false", False), (" FALSE ", False), ("0", False), ("no", False),
                                               ("off", False), ("true", True), ("1", True), ("Yes", True), ("", True)])
def test_hybrid_search_switch(raw, expected):
    assert get_settings({"HYBRID_SEARCH": raw}).hybrid_search is expected


@pytest.mark.parametrize(("env", "message"), [
    ({"HYBRID_SEARCH": "maybe"}, "HYBRID_SEARCH must be true or false"),
    ({"HYBRID_RRF_K": "-1"}, "HYBRID_RRF_K must be 0 or more"),
    ({"HYBRID_RRF_K": "ten"}, "HYBRID_RRF_K must be a whole number"),
])
def test_invalid_hybrid_settings(env, message):
    with pytest.raises(ValueError, match=message):
        get_settings(env)


def test_extraction_model_setting_and_validation():
    assert get_settings({}).extraction_model == "claude-opus-5-5"
    assert get_settings({"EXTRACTION_MODEL": " claude-sonnet-5-5 "}).extraction_model == "claude-sonnet-5-5"
    assert get_settings({"EXTRACTION_MODEL": ""}).extraction_model == "claude-opus-5-5"
    with pytest.raises(ValueError, match="EXTRACTION_MODEL"):
        get_settings({"EXTRACTION_MODEL": "gemma3:4b"})


def test_voyage_embedding_settings():
    s = get_settings({"EMBEDDING_PROVIDER": "voyage", "VOYAGE_API_KEY": " pa-secret "})
    assert (s.embedding_provider, s.embedding_model, s.voyage_api_key) == ("voyage", "voyage-4", "pa-secret")
    assert "pa-secret" not in repr(s)
    assert get_settings({"EMBEDDING_PROVIDER": "voyage", "EMBEDDING_MODEL": "voyage-4-lite"}).embedding_model ==         "voyage-4-lite"
    assert get_settings({}).embedding_model == "nomic-embed-text"  # the Ollama default is unchanged


def test_a_voyage_provider_needs_a_voyage_model():
    with pytest.raises(ValueError, match="EMBEDDING_MODEL 'nomic-embed-text' is not a Voyage model"):
        get_settings({"EMBEDDING_PROVIDER": "voyage", "EMBEDDING_MODEL": "nomic-embed-text"})


def test_cross_version_duplicates_are_dropped_by_default():
    assert get_settings({}).dedupe_versions is True
    assert get_settings({"DEDUPE_VERSIONS": "false"}).dedupe_versions is False


def test_session_settings():
    defaults = get_settings({})
    assert (defaults.session_hours, defaults.session_cookie_secure) == (8, True)
    custom = get_settings({"SESSION_HOURS": "24", "SESSION_COOKIE_SECURE": "false"})
    assert (custom.session_hours, custom.session_cookie_secure) == (24, False)
    for bad in ("0", "169", "-1"):
        with pytest.raises(ValueError, match="SESSION_HOURS"):
            get_settings({"SESSION_HOURS": bad})


def test_the_trusted_proxy_count():
    assert get_settings({}).trusted_proxy_count == 0
    assert get_settings({"TRUSTED_PROXY_COUNT": "1"}).trusted_proxy_count == 1
    for bad in ("-1", "11"):
        with pytest.raises(ValueError, match="TRUSTED_PROXY_COUNT"):
            get_settings({"TRUSTED_PROXY_COUNT": bad})


def test_follow_ups_are_on_and_rewritten_by_the_answering_model_with_ollama():
    s = get_settings({})
    assert (s.follow_ups, s.rewrite_model) == (True, "gemma3:4b")
    assert get_settings({"LLM_MODEL": "llama3.2:3b"}).rewrite_model == "llama3.2:3b"


def test_follow_ups_are_rewritten_by_claude_haiku_with_claude():
    s = get_settings({"LLM_PROVIDER": "anthropic"})
    assert s.rewrite_model == "claude-haiku-5-5"
    assert get_settings({"LLM_PROVIDER": "anthropic", "REWRITE_MODEL": "claude-sonnet-5-5"}).rewrite_model == \
        "claude-sonnet-5-5"


def test_follow_ups_can_be_turned_off():
    assert get_settings({"FOLLOW_UPS": "false"}).follow_ups is False


def test_the_rewrite_model_must_be_a_claude_model_with_claude():
    with pytest.raises(ValueError, match="REWRITE_MODEL"):
        get_settings({"LLM_PROVIDER": "anthropic", "REWRITE_MODEL": "gemma3:4b"})


def test_passages_per_question_follow_the_answering_model():
    assert get_settings({}).passages_per_question == 3
    assert get_settings({"LLM_PROVIDER": "anthropic", "PASSAGES_PER_QUESTION": ""}).passages_per_question == 8
    assert get_settings({"LLM_PROVIDER": "anthropic", "PASSAGES_PER_QUESTION": "5"}).passages_per_question == 5
    for wrong in ("0", "21"):
        with pytest.raises(ValueError, match="PASSAGES_PER_QUESTION must be from 1 to 20"):
            get_settings({"PASSAGES_PER_QUESTION": wrong})
