"""Claude (the Anthropic API) as a LangChain chat model, so generation works with it unchanged.

Calls go through the official Anthropic SDK. Built only by providers.get_chat_model() (and, for the version
comparison's structured extraction, providers.get_extractor()); nothing else imports the SDK.
"""

import json
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

# Room for the model's (always-on) thinking plus a concise answer, while staying a non-streaming request.
MAX_TOKENS = 16000

# Models whose declined requests the API can re-run on another model itself ("server-side fallback"); for them a
# rare false-positive safety decline doesn't fail the question. Others (e.g. claude-haiku-5-5) don't offer it.
FALLBACK_MODELS = frozenset({"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1",
                             "claude-fable-5-2"})
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeIncomplete(Exception):
    """Claude returned no usable answer: it declined the request, or the answer was cut off."""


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
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])


class ClaudeJsonExtractor:
    """One Messages API call per extract(), answered as JSON matching `schema` (structured output), so the reply
    always parses. Every object in the schema needs "additionalProperties": false and all its properties listed
    in "required"."""

    def __init__(self, client: Any, model: str, effort: str):
        self.client = client  # anthropic.Anthropic, holding the API key
        self.model = model
        self.effort = effort

    def __repr__(self) -> str:
        return f"ClaudeJsonExtractor(model={self.model!r}, effort={self.effort!r})"

    def extract(self, system: str, user: str, schema: dict) -> dict:
        response = _create(self.client, self.model, {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
        })
        text = next((block.text for block in response.content if block.type == "text"), None)
        if text is None:
            raise ClaudeIncomplete("Claude's answer had no text.")
        return json.loads(text)


def _create(client: Any, model: str, request: dict[str, Any]) -> Any:
    """Send one request (asking for the server-side fallback where the model offers it); a declined or cut-off
    answer raises ClaudeIncomplete."""
    if model in FALLBACK_MODELS:
        request = {**request, "betas": [FALLBACK_BETA], "fallbacks": "default"}
    response = client.beta.messages.create(**request)
    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None) or "unspecified"
        raise ClaudeIncomplete(f"Claude declined the request (category: {category}).")
    if response.stop_reason == "max_tokens":
        raise ClaudeIncomplete("Claude's answer was cut off (stop reason: max_tokens).")
    return response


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
