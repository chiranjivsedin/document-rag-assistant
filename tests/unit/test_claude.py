from types import SimpleNamespace

import pytest
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from rag.claude import ClaudeChatModel, ClaudeIncomplete
from rag.generation.llm import answer


def block(kind, **fields):
    return SimpleNamespace(type=kind, **fields)


class FakeClient:
    """Stands in for anthropic.Anthropic(): records each create() call and returns the next prepared response."""

    def __init__(self, *responses):
        self.calls = []
        self._responses = list(responses)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self._responses.pop(0)


def reply(*content, stop_reason="end_turn", stop_details=None):
    return SimpleNamespace(content=list(content), stop_reason=stop_reason, stop_details=stop_details)


def model(client, name="claude-opus-5-5", effort="medium"):
    return ClaudeChatModel(model=name, effort=effort, client=client)


def test_sends_system_and_conversation_and_returns_only_the_text():
    client = FakeClient(reply(block("thinking", thinking=""), block("text", text="Froala Editor "),
                              block("text", text="replaced it [3].")))
    result = model(client).invoke([SystemMessage("Rules."), HumanMessage("Which editor?"),
                                   AIMessage("Earlier answer."), HumanMessage("And now?")])
    assert result.content == "Froala Editor replaced it [3]."
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["system"] == "Rules."
    assert call["messages"] == [{"role": "user", "content": "Which editor?"},
                                {"role": "assistant", "content": "Earlier answer."},
                                {"role": "user", "content": "And now?"}]
    assert call["output_config"] == {"effort": "medium"}
    assert call["max_tokens"] == 16000
    # current models reject sampling settings and a disabled-thinking setting, so none are sent
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(call)


def test_models_with_a_server_side_fallback_ask_for_it():
    client = FakeClient(reply(block("text", text="ok")), reply(block("text", text="ok")))
    model(client, "claude-opus-5-5").invoke([HumanMessage("q")])
    model(client, "claude-haiku-5-5").invoke([HumanMessage("q")])  # Haiku 5.5 has no server-side fallback
    assert client.calls[0]["fallbacks"] == "default"
    assert client.calls[0]["betas"] == ["server-side-fallback-2026-07-01"]
    assert "fallbacks" not in client.calls[1] and "betas" not in client.calls[1]


def test_no_system_prompt_is_sent_when_there_is_none():
    client = FakeClient(reply(block("text", text="ok")))
    model(client).invoke([HumanMessage("q")])
    assert "system" not in client.calls[0]


def test_a_refusal_is_an_error_not_an_answer():
    client = FakeClient(reply(stop_reason="refusal", stop_details=SimpleNamespace(category="cyber")))
    with pytest.raises(ClaudeIncomplete, match="cyber"):
        model(client).invoke([HumanMessage("q")])


def test_a_cut_off_answer_is_an_error():
    client = FakeClient(reply(block("text", text="Half an ans"), stop_reason="max_tokens"))
    with pytest.raises(ClaudeIncomplete, match="max_tokens"):
        model(client).invoke([HumanMessage("q")])


def test_answers_through_the_rag_prompt_and_citation_tidying():
    client = FakeClient(reply(block("text", text="Froala Editor replaced the HTML Editor [1], 1].")))
    docs = [Document(page_content="HTML Editor: Replaced with Froala Editor.",
                     metadata={"source": "content-management/24.4/release-notes/notes.pdf", "page": 6,
                               "version": "24.4", "product": "content-management", "doc_type": "release-notes"})]
    result = answer("Which HTML editor replaced the old one?", docs, model(client))
    assert result.text == "Froala Editor replaced the HTML Editor [1]."
    call = client.calls[0]
    assert "using only the numbered context passages" in call["system"]
    assert "Which HTML editor replaced the old one?" in call["messages"][0]["content"]
    assert "Replaced with Froala Editor." in call["messages"][0]["content"]


def test_the_client_is_never_printed():
    shown = repr(ClaudeChatModel(model="claude-opus-5-5", effort="medium", client=FakeClient()))
    assert "FakeClient" not in shown and "client" not in shown


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "items": {"type": "string"}}}}


def test_claude_json_extractor_sends_schema_and_parses_json():
    from rag.claude import ClaudeJsonExtractor

    client = FakeClient(reply(block("thinking", thinking=""), block("text", text='{"items": ["a", "b"]}')))
    result = ClaudeJsonExtractor(client, "claude-opus-5-5", "high").extract("Rules.", "Pages.", SCHEMA)
    assert result == {"items": ["a", "b"]}
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["system"] == "Rules."
    assert call["messages"] == [{"role": "user", "content": "Pages."}]
    assert call["output_config"] == {"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}}
    assert call["max_tokens"] == 16000
    assert call["betas"] == ["server-side-fallback-2026-07-01"] and call["fallbacks"] == "default"
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(call)


def test_claude_json_extractor_raises_on_max_tokens():
    from rag.claude import ClaudeJsonExtractor

    client = FakeClient(reply(block("text", text='{"items": ["a"'), stop_reason="max_tokens"))
    with pytest.raises(ClaudeIncomplete, match="max_tokens"):
        ClaudeJsonExtractor(client, "claude-opus-5-5", "medium").extract("s", "u", SCHEMA)


def test_claude_json_extractor_raises_on_refusal_and_skips_fallback_on_other_models():
    from rag.claude import ClaudeJsonExtractor

    client = FakeClient(reply(stop_reason="refusal", stop_details=SimpleNamespace(category="cyber")))
    with pytest.raises(ClaudeIncomplete, match="cyber"):
        ClaudeJsonExtractor(client, "claude-haiku-5-5", "medium").extract("s", "u", SCHEMA)
    assert "betas" not in client.calls[0] and "fallbacks" not in client.calls[0]
