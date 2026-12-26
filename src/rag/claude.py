"""Claude (the Anthropic API) as a LangChain chat model, so generation works with it unchanged.

Calls go through the official Anthropic SDK. Built only by providers.get_chat_model() (and, for the version
comparison's structured extraction, providers.get_extractor()); nothing else imports the SDK.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

# Room for the model's (always-on) thinking plus a concise answer, while staying a non-streaming request.
MAX_TOKENS = 16000
# Extraction streams its requests, so one answer may be far longer: thinking plus a long JSON list for a dense range
# of release-note pages.
EXTRACTION_MAX_TOKENS = 64000

# Models whose declined requests the API can re-run on another model itself ("server-side fallback"); for them a
# rare false-positive safety decline doesn't fail the question. Others (e.g. claude-haiku-5-5) don't offer it.
FALLBACK_MODELS = frozenset({"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1",
                             "claude-fable-5-2"})
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeIncomplete(Exception):
    """Claude returned no usable answer: it declined the request ("refusal"), the answer was cut off
    ("max_tokens") or it had no text ("no_text"). The tokens the call used are kept, since they are billed."""

    def __init__(self, message: str, reason: str = "", input_tokens: int = 0, output_tokens: int = 0):
        super().__init__(message)
        self.reason = reason
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


@dataclass(frozen=True)
class JsonReply:
    """Claude's parsed JSON answer and the tokens the call used."""

    data: dict
    input_tokens: int
    output_tokens: int


@dataclass
class ClaudeCalls:
    """How many chat calls Claude was reached with (see count_claude_calls)."""

    made: int = 0


_calls: ContextVar[ClaudeCalls | None] = ContextVar("claude_calls", default=None)


@contextmanager
def count_claude_calls() -> Iterator[ClaudeCalls]:
    """Count the ClaudeChatModel calls made inside the block, on this thread: those Claude answered (a refusal or a
    cut-off answer too: they are billed) and those that timed out (it was probably working). A call that was turned
    away (rejected key, rate limit, outage, no connection) costs nothing and doesn't count."""
    calls = ClaudeCalls()
    token = _calls.set(calls)
    try:
        yield calls
    finally:
        _calls.reset(token)


def _count_call() -> None:
    calls = _calls.get()
    if calls is not None:
        calls.made += 1


class ClaudeChatModel(BaseChatModel):
    """One Messages API call per invoke(): system messages become the system prompt, the rest the conversation.

    No temperature or thinking settings are sent: current models reject them; `effort` sets how much the model
    thinks (low / medium / high / xhigh / max)."""

    model: str
    effort: str
    client: Any = Field(default=None, exclude=True, repr=False)  # anthropic.Anthropic, holding the API key

    @property
    def _llm_type(self) -> str:
        return "anthropic-claude"

    def _generate(self, messages: list[BaseMessage], stop: list[str] | None = None, run_manager: Any = None,
                  **kwargs: Any) -> ChatResult:
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "messages": _conversation(messages),
            "output_config": {"effort": self.effort},
        }
        system = "\n\n".join(_text(m) for m in messages if isinstance(m, SystemMessage))
        if system:
            request["system"] = system
        if stop:
            request["stop_sequences"] = stop
        response = _create(self.client, self.model, request)
        text = "".join(block.text for block in response.content if block.type == "text")
        input_tokens, output_tokens = _usage(response)  # billed tokens, thinking included in output
        usage = {"input_tokens": input_tokens, "output_tokens": output_tokens,
                 "total_tokens": input_tokens + output_tokens}
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text, usage_metadata=usage))])


class ClaudeJsonExtractor:
    """One streamed Messages API call per extract(), answered as JSON matching `schema` (structured output), so the
    reply always parses. Streaming lets one answer use up to EXTRACTION_MAX_TOKENS without the SDK refusing a
    long non-streaming request. Every object in the schema needs "additionalProperties": false and all its
    properties listed in "required"."""

    def __init__(self, client: Any, model: str, effort: str):
        self.client = client  # anthropic.Anthropic, holding the API key
        self.model = model
        self.effort = effort

    def __repr__(self) -> str:
        return f"ClaudeJsonExtractor(model={self.model!r}, effort={self.effort!r})"

    def extract(self, system: str, user: str, schema: dict) -> JsonReply:
        request = _with_fallback(self.model, {
            "model": self.model,
            "max_tokens": EXTRACTION_MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
        })
        with self.client.beta.messages.stream(**request) as stream:
            response = stream.get_final_message()
        usage = _usage(response)
        _check(response, usage)
        text = next((block.text for block in response.content if block.type == "text"), None)
        if text is None:
            raise ClaudeIncomplete("Claude's answer had no text.", "no_text", *usage)
        return JsonReply(json.loads(text), *usage)


def _create(client: Any, model: str, request: dict[str, Any]) -> Any:
    """Send one request (asking for the server-side fallback where the model offers it); a declined or cut-off
    answer raises ClaudeIncomplete."""
    try:
        response = client.beta.messages.create(**_with_fallback(model, request))
    except Exception as error:
        from rag.providers import timeout_errors  # imported here: providers builds this module's models

        if isinstance(error, timeout_errors()):
            _count_call()
        raise
    _count_call()
    _check(response, _usage(response))
    return response


def _with_fallback(model: str, request: dict[str, Any]) -> dict[str, Any]:
    """The request, asking for the server-side fallback where the model offers it."""
    if model in FALLBACK_MODELS:
        return {**request, "betas": [FALLBACK_BETA], "fallbacks": "default"}
    return request


def _usage(response: Any) -> tuple[int, int]:
    """(input tokens, output tokens) of a response; 0 where the response doesn't say."""
    usage = getattr(response, "usage", None)
    return (getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0)


def _check(response: Any, usage: tuple[int, int]) -> None:
    """Raise ClaudeIncomplete for a declined or cut-off answer."""
    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None) or "unspecified"
        raise ClaudeIncomplete(f"Claude declined the request (category: {category}).", "refusal", *usage)
    if response.stop_reason == "max_tokens":
        raise ClaudeIncomplete("Claude's answer was cut off (stop reason: max_tokens).", "max_tokens", *usage)


def _conversation(messages: list[BaseMessage]) -> list[dict[str, str]]:
    turns = []
    for message in messages:
        if isinstance(message, SystemMessage):
            continue
        if isinstance(message, HumanMessage):
            turns.append({"role": "user", "content": _text(message)})
        elif isinstance(message, AIMessage):
            turns.append({"role": "assistant", "content": _text(message)})
        else:
            raise ValueError(f"Unsupported message type for Claude: {type(message).__name__}")
    return turns


def _text(message: BaseMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    return "".join(part if isinstance(part, str) else part.get("text", "") for part in message.content)
