"""Comparison questions inside a conversation that need no model to be understood (no I/O).

A small model rewriting a follow-up can garble one that was already clear ("Documentum between 25.4 and 26.4" became
"Document Generation between 26.2 and 26.4"). So two kinds are read by rule and never rewritten:

- a complete comparison: it states its own versions and refers to nothing earlier ("it", "those", ...);
- the reply to a clarification: only a product's name, after this app asked which product to compare.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from rag.comparison.product import first_product, only_names_products, without_products
from rag.comparison.question import ComparisonQuery, looks_like_comparison, parse_comparison
from rag.dms.tags import TagCategory
from rag.generation.conversation import ConversationTurn
from rag.retrieval.version import split_version

# Ends every clarification that a reply can answer: it marks the answer as one and carries the versions, since the
# question before it may have been a follow-up without any.
_REPLY_HINT = "To compare {low} with {high}, reply with a product's name or choose it in the Product filter."
_HINT = re.compile(r"To compare (\S+) with (\S+), reply with a product's name or choose it in the Product filter\.\s*$")
# Words that point back at the conversation. "that" doesn't when it starts a clause ("features that were removed").
_REFERS_BACK = re.compile(
    r"\b(it|its|them|they|their|those|these|this|same|there|then|"
    r"that(?!\s+(?:are|changed|got|had|has|have|is|no|was|were|will)\b))\b", re.IGNORECASE)


@dataclass(frozen=True)
class DirectComparison:
    """A comparison understood without a rewrite. The product is looked for in `typed`, then in `context`. `shown`:
    the complete question, for the reader, when it isn't the one typed."""

    query: ComparisonQuery
    typed: str
    context: str
    shown: str | None = None


def reply_hint(low: str, high: str) -> str:
    return _REPLY_HINT.format(low=low, high=high)


def may_be_direct(question: str, history: Sequence[ConversationTurn]) -> bool:
    """A cheap test, so ordinary questions never need the master lists. False means read_directly() is None."""
    return looks_like_comparison(question) or _asked_range(history) is not None


def read_directly(question: str, history: Sequence[ConversationTurn], versions: list[str],
                  categories: Iterable[TagCategory]) -> DirectComparison | None:
    categories = list(categories)
    query = parse_comparison(question, versions)
    if query is not None:
        if history and _REFERS_BACK.search(question):
            return None
        # Without a product of its own, it is about the one the conversation last named.
        context = next((turn.question for turn in reversed(history) if first_product(turn.question, categories)),
                       question)
        return DirectComparison(query, question, context)
    asked = _asked_range(history)
    if asked is None:
        return None
    product, version = split_version(question, versions)  # "Documentum 26.4", one of the two versions compared
    if version is not None and version not in asked or not only_names_products(product, categories):
        return None
    # The question that was asked back about, without the products it named: the reply replaces them.
    text = f"What changed between {asked[0]} and {asked[1]}?"
    for turn in reversed(history):
        earlier = without_products(turn.question, categories)
        found = parse_comparison(earlier, versions)
        if found is not None and (found.low, found.high) == asked:
            text = earlier
            break
        if _HINT.search(turn.answer) is None:
            break
    query = parse_comparison(text, versions)
    if query is None:  # a version was removed from the list meanwhile
        return None
    return DirectComparison(query, question, question, shown=f"{first_product(question, categories)}: {text}")


def keeps_versions(question: str, rewritten: str, versions: list[str]) -> bool:
    """Whether a rewrite still compares the versions the question itself states (True when it states none)."""
    asked = parse_comparison(question, versions)
    if asked is None:
        return True
    found = parse_comparison(rewritten, versions)
    return found is not None and (found.low, found.high) == (asked.low, asked.high)


def _asked_range(history: Sequence[ConversationTurn]) -> tuple[str, str] | None:
    match = _HINT.search(history[-1].answer) if history else None
    return (match.group(1), match.group(2)) if match else None
