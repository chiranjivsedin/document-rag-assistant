"""Turn a follow-up question ("And in 23.4?", "What replaces it?") into a complete one, using the conversation.

The complete question is what gets searched (and recognised as a version comparison): a follow-up's own words
rarely find the right passages. A small model writes it; code then checks the result and keeps the question as asked
whenever something is off, so a bad rewrite can make a follow-up no better, never worse than without this step:

- the model fails, times out, or replies with nothing, several lines or something far longer than a question;
- the reply names a version or a product (from the master list) that is in neither the question nor the conversation;
- the question names its own version or product and the reply adds others from the conversation (a new topic must not
  inherit the old one), unless the question compares ("since", "compared with", ...);
- the reply replaces the product the question names with another one.
"""

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from rag.generation.conversation import ConversationTurn

logger = logging.getLogger(__name__)

# Each earlier answer is cut to this many characters in the prompt: what a follow-up refers to is nearly always near
# the start, and a shorter prompt keeps the step quick (a local model reads every word before writing).
ANSWER_CHARS = 800
# The longest acceptable rewrite: a question, not an essay.
MAX_REWRITE_CHARS = 400

SYSTEM = """You rewrite the last question of a conversation about OpenText product documentation so that it can be \
understood on its own, without the conversation.

Rules:
- If the last question refers to something earlier ("it", "that", "this feature", "the same", "those", \
"and in 23.4?", "what about ..."), replace the reference with what it refers to, taking the product, version and \
subject from the conversation.
- If the last question already makes sense on its own, or starts a new topic, return it exactly as it is. Do not add \
a product, version or subject it does not refer to.
- Never add a version number or product name that appears in neither the last question nor the conversation.
- Keep the question's own wording, and its product and version where it names them.
- If the last question compares two versions ("how does that compare with 22.4?", "and since 22.4?", "what is \
different from 23.4?"), write it as "What changed between <older version> and <newer version>?", with the subject \
before "between" if there is one (e.g. "What changed in search between 22.4 and 24.4?").
- Do not answer the question and do not explain. Reply with the rewritten question only, on one line."""

# A dotted version as a whole token, as in rag.comparison.question: "16.2", "24.4.1" (one version, not "24.4").
_VERSION = re.compile(r"(?<![\w.])v?(\d+(?:\.\d+)+)(?!\d)(?!\.\d)", re.IGNORECASE)
# Words with which a question asks to relate two things, so the conversation's version or product belongs in it.
_RELATING = re.compile(r"\b(compar\w*|since|after|before|between|differ\w*|vs\.?|versus|than|same)\b", re.IGNORECASE)
_LABEL = re.compile(r"^(?:standalone|rewritten|complete|last)?\s*question\s*:\s*", re.IGNORECASE)
_CITATION = re.compile(r"\s*\[\d+(?:\s*[,\u2013-]\s*\d+)*\]")


@dataclass(frozen=True)
class Rewrite:
    """The question to search and answer with. `rewritten` is False when it is the question as asked; `reason` then
    says why (None for a first question, which needs no rewrite)."""

    question: str
    rewritten: bool
    reason: str | None = None


def condense(question: str, history: Sequence[ConversationTurn], chat_model: BaseChatModel,
             products: Iterable[str] = ()) -> Rewrite:
    """The follow-up `question` rewritten as a complete question, or the question as asked (see the module doc).
    `products`: the master list's product codes and labels, to catch a product the model brought in from nowhere."""
    if not history:
        return Rewrite(question, False)
    try:
        reply = chat_model.invoke(_prompt(question, history)).content
    except Exception as error:  # any failure (timeout, outage, refusal) costs the follow-up nothing
        logger.warning("Rewriting a follow-up question failed (%s); searching the question as asked",
                       type(error).__name__)
        return Rewrite(question, False, "failed")
    candidate = _clean(reply if isinstance(reply, str) else str(reply))
    reason = _problem(question, candidate, history, list(products))
    if reason is not None:
        return Rewrite(question, False, reason)
    return Rewrite(candidate, True)


def _prompt(question: str, history: Sequence[ConversationTurn]) -> list:
    lines = []
    for turn in history:
        answer = re.sub(r"\s+", " ", _CITATION.sub("", turn.answer)).strip()
        if len(answer) > ANSWER_CHARS:
            answer = answer[:ANSWER_CHARS].rsplit(" ", 1)[0] + " ..."
        lines += [f"User: {turn.question}", f"Assistant: {answer}"]
    conversation = "\n".join(lines)
    return [SystemMessage(content=SYSTEM),
            HumanMessage(content=f"Conversation:\n{conversation}\n\nLast question: {question}")]


def _clean(reply: str) -> str:
    text = _LABEL.sub("", reply.strip()).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'\u201c\u201d`":
        text = text[1:-1].strip()
    return text.strip("\u201c\u201d").strip()


def _problem(question: str, candidate: str, history: Sequence[ConversationTurn], products: list[str]) -> str | None:
    if not candidate:
        return "empty"
    if "\n" in candidate:
        return "not one line"
    if len(candidate) > max(MAX_REWRITE_CHARS, 2 * len(question)):
        return "too long"
    if _same(candidate, question):
        return "unchanged"
    earlier = " ".join(f"{turn.question} {turn.answer}" for turn in history)
    relating = bool(_RELATING.search(question))
    for kind, find in (("version", _versions), ("product", lambda text: _products(text, products))):
        named, asked, before = find(candidate), find(question), find(earlier)
        if named - asked - before:
            return f"invented {kind}"
        if asked and not relating and named - asked:
            return f"kept the question's {kind}"
        if kind == "product" and asked - named and named - asked:
            return "replaced the question's product"
    return None


def _same(a: str, b: str) -> bool:
    def norm(text: str) -> str:
        return re.sub(r"\s+", " ", text).strip(" ?!.").casefold()
    return norm(a) == norm(b)


def _versions(text: str) -> set[str]:
    return {match.group(1) for match in _VERSION.finditer(text)}


def _products(text: str, products: list[str]) -> set[str]:
    """The products of the master list named in `text`, as whole words, ignoring case; "content-management" and
    "Content Management" are the same name."""
    found = set()
    for name in products:
        words = [re.escape(word) for word in re.split(r"[\s-]+", name.strip()) if word]
        if words and re.search(r"(?<!\w)" + r"[\s-]+".join(words) + r"(?!\w)", text, re.IGNORECASE):
            found.add(" ".join(word.casefold() for word in re.split(r"[\s-]+", name.strip()) if word))
    return found
