"""Claude (the Anthropic API) as a LangChain chat model, so generation works with it unchanged.

Calls go through the official Anthropic SDK. Built only by providers.get_chat_model(); nothing else imports the SDK.
"""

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
        if self.model in FALLBACK_MODELS:
            request["betas"] = [FALLBACK_BETA]
            request["fallbacks"] = "default"

        response = self.client.beta.messages.create(**request)
        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None) or "unspecified"
            raise ClaudeIncomplete(f"Claude declined the request (category: {category}).")
        if response.stop_reason == "max_tokens":
            raise ClaudeIncomplete("Claude's answer was cut off (stop reason: max_tokens).")
        text = "".join(block.text for block in response.content if block.type == "text")
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])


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
