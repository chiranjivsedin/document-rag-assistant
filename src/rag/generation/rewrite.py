"""Turn a follow-up question ("And in 23.4?", "What replaces it?") into a complete one, using the conversation.

The complete question is what gets searched (and recognised as a version comparison): a follow-up's own words
rarely find the right passages. A small model writes it; code then checks the result and never searches one that is off:

- the model fails, times out, or replies with nothing, several lines or something far longer than a question;
- the reply is a statement where a question was asked: small models tend to answer, or repeat the last answer;
- the reply lost most of the key words of the question, so it asks something else;
- the reply names a version or a product (from the master list) that is in neither the question nor the conversation;
- the question names its own version or product and the reply adds others from the conversation (a new topic must not
  inherit the old one), unless the question compares ("since", "compared with", ...);
- the reply replaces the product the question names with another one.

A refused rewrite leaves the question as asked. When the reply was unusable and the question is a short one that names
no product or version of its own ("What are the prerequisites?"), the earlier question it follows is added instead:
"What are the prerequisites? (about: How do I install Content Management 26.2?)".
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
# The most of the earlier questions added to a follow-up whose rewrite was refused.
MAX_ABOUT_CHARS = 300
# A question with more key words than this says enough by itself, and may well start a new topic.
MAX_SHORT_WORDS = 3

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
# How a question or a request starts, for one written without a question mark.
_ASKS = re.compile(r"(?:what|which|who|whose|when|where|why|how|is|are|was|were|do|does|did|can|could|should|would|will|"
                   r"has|have|must|may|list|show|tell|explain|describe|give|compare|find|summari[sz]e)\b", re.IGNORECASE)
# "that setting", "the same option": the rewrite puts what it refers to in its place, so the noun may go.
_REFERENCE = re.compile(r"\b(?:that|this|these|those|same)\s+\w+", re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]\w+")
_ENDING = re.compile(r"(?:ations?|ments?|ions?|ing|ed|es|s|e)$")
# Words a good rewrite may drop or replace: grammar, references to the conversation, ways of asking and comparing.
_COMMON = frozenset("""
    what which who whose when where why how is are was were be been being am do does did done can could should would
    will shall has have had having must may might the an and or but if then so not no yes of in on at to from by for
    with without about into onto as than there here it its itself they them their he she his her we us our you your my
    me one ones this that these those same such other others another else both each any some all only own first second
    third last next previous earlier above below former latter also too still again just even exactly really actually
    please thanks ok okay more most less much many detail details example examples mean means meaning tell show give
    explain describe list find get see know want need elaborate summarise summarize thing things way kind
    version versions release releases compare compared comparison differ different difference differences since between
    before after versus vs change changes changed instead work works
""".split())
# Refused because the reply is no usable question at all, so it says nothing about what the follow-up is about.
# With the other reasons the model read a version or a product into it: adding an earlier one could be just as wrong.
_UNUSABLE = frozenset({"failed", "empty", "not one line", "too long", "not a question", "lost the question's words"})


@dataclass(frozen=True)
class Rewrite:
    """The question to search and answer with. `rewritten` is False when it is the question as asked. `reason` says why
    the model's rewrite isn't used (None when it is, and for a first question, which needs none); with `rewritten` True
    the question is then the one asked plus the earlier question it is about."""

    question: str
    rewritten: bool
    reason: str | None = None


def condense(question: str, history: Sequence[ConversationTurn], chat_model: BaseChatModel,
             products: Iterable[str] = ()) -> Rewrite:
    """The follow-up `question` as a complete question, or as asked (see the module doc).
    `products`: the master list's product codes and labels, to catch a product the model brought in from nowhere."""
    if not history:
        return Rewrite(question, False)
    products = list(products)
    try:
        reply = chat_model.invoke(_prompt(question, history)).content
    except Exception as error:  # any failure (timeout, outage, refusal) costs the follow-up nothing
        logger.warning("Rewriting a follow-up question failed (%s)", type(error).__name__)
        return _refused(question, history, products, "failed")
    candidate = _clean(reply if isinstance(reply, str) else str(reply))
    reason = _problem(question, candidate, history, products)
    if reason is not None:
        if reason != "unchanged":
            logger.info("Refused the rewrite of a follow-up question: %s", reason)  # never the text itself
        return _refused(question, history, products, reason)
    return Rewrite(candidate, True)


def _refused(question: str, history: Sequence[ConversationTurn], products: list[str], reason: str) -> Rewrite:
    """What to search instead of a refused rewrite: the question with what it is about, or as asked."""
    if (reason not in _UNUSABLE or _versions(question) or _products(question, products)
            or len(_key_words(question)) > MAX_SHORT_WORDS):
        return Rewrite(question, False, reason)
    return Rewrite(f"{question.strip()} (about: {_about(history, products)})", True, reason)


def _about(history: Sequence[ConversationTurn], products: list[str]) -> str:
    """The last question, after the ones before it for as long as it says little itself: "What are the prerequisites?"
    is about the question it followed, and so is a reply that is only a product's name."""
    asked: list[str] = []
    for turn in reversed(history):
        asked.insert(0, re.sub(r"\s+", " ", turn.question).strip())
        names = _products(turn.question, products)
        rest = _key_words(turn.question) - {_stem(word) for name in names for word in name.split()}
        if len(rest) >= MAX_SHORT_WORDS or (rest and (names or _versions(turn.question))):
            break
    text = " ".join(asked)
    return text if len(text) <= MAX_ABOUT_CHARS else text[:MAX_ABOUT_CHARS].rsplit(" ", 1)[0] + " ..."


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
    if _is_question(question) and not _is_question(candidate):
        return "not a question"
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
    words = _key_words(_REFERENCE.sub(" ", question))
    kept = _key_words(candidate)
    if 2 * sum(any(_alike(word, other) for other in kept) for word in words) < len(words):
        return "lost the question's words"
    return None


def _same(a: str, b: str) -> bool:
    def norm(text: str) -> str:
        return re.sub(r"\s+", " ", text).strip(" ?!.").casefold()
    return norm(a) == norm(b)


def _is_question(text: str) -> bool:
    text = text.strip()
    return text.endswith(("?", "\uff1f", "\u061f")) or _ASKS.match(text) is not None


def _key_words(text: str) -> set[str]:
    """The words that say what a question is about, without their endings."""
    return {_stem(word) for word in _WORD.findall(text.casefold()) if word not in _COMMON}


def _stem(word: str) -> str:
    stem = _ENDING.sub("", word.casefold())
    return stem if len(stem) >= 3 else word.casefold()


def _alike(a: str, b: str) -> bool:
    """The same word in another form: "install" and "installation", "deprecated" and "deprecation"."""
    return a == b or (min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)))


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
