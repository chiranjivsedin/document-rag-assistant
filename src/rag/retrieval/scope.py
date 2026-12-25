"""Decide which products an ordinary question is searched in (no I/O).

In this order: the Product filter; the master-list products named in the question as typed; the ones the conversation
was last about, read from its earlier turns and not from the model's rewrite of the question; those named in that
rewrite (the conversation then only names them in an answer). One or more named: only their documents are searched, and nothing falls back to
another product's. None named: the whole library, or, when the answer depends on the product (a version or an upgrade:
rag.retrieval.version.depends_on_product) and there are several, the person is asked. Only a product that isn't in the list: the person is asked which one
they mean, and a reply that is just a product's name asks the same question again with that product in its place.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from rag.comparison.product import FORMER_NAMES, named_products, not_recognised, offer, only_names_products, replace_name
from rag.dms.tags import TagCategory
from rag.generation.conversation import ConversationTurn
from rag.retrieval.version import replace_version, split_version

# OpenText products that the guides of other products cover as a part of them: in an ordinary question they are its
# subject, not the product it is about, so they neither limit the search nor get a question back.
COMPONENTS = frozenset({"AppWorks", "Archive Server", "Brava", "Capture Center", "Core Capture", "Core Share",
                        "Intelligent Viewing"})

# Ends a clarification: it marks the answer as one and carries the complete question a reply is about.
_REPLY_HINT = "To ask \u201c{question}\u201d about one of them, reply with its name or choose it in the Product filter."
_HINT = re.compile(r"To ask \u201c(.+)\u201d about one of them, reply with its name or choose it in the Product "
                   r"filter\.\s*$", re.DOTALL)


@dataclass(frozen=True)
class SearchScope:
    """The products to search (none = the whole library), or a `clarification` to answer with instead."""

    codes: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    chosen_by: str | None = None  # "filter" | "question" | "conversation"
    overruled: tuple[str, ...] = ()  # products the question names that the Product filter overrules
    unrecognised: tuple[str, ...] = ()  # products it names besides these that aren't in the master list
    clarification: str | None = None


def choose_scope(filter_code: str | None, typed: str, searched: str, categories: Iterable[TagCategory],
                 history: Sequence[ConversationTurn] = (), needs_product: bool = False) -> SearchScope:
    """`typed` is the question as asked, `searched` the one it was rewritten into (the same without a rewrite),
    `history` the conversation's earlier turns, oldest first. With `needs_product`, a question that names no product
    at all is asked back about when the list has several."""
    categories = list(categories)
    values = [value for category in categories if category.key == "product" for value in category.values]
    labels = {value.code: value.label for value in values}
    known, other = _named(typed, categories)
    if filter_code:
        overruled = [labels[code] for code in known if code != filter_code] + other
        return SearchScope((filter_code,), (labels.get(filter_code, filter_code),), "filter", tuple(overruled))
    chosen_by = "question"
    if not known and not other:
        chosen_by = "conversation"
        known, other = _last_products(history, categories, labels)
        if known:
            other = []  # named in an earlier question, not in this one
        elif not other and searched != typed:
            known, other = _named(searched, categories)
    if known:
        return SearchScope(tuple(known), tuple(labels[code] for code in known), chosen_by, unrecognised=tuple(other))
    active = [value.label for value in values if value.active]
    if other:
        about = searched if other[0] in _named(searched, categories)[1] else typed  # a rewrite may lose the name
        hint = f" {_REPLY_HINT.format(question=about)}" if active else ""
        return SearchScope(clarification=f"{not_recognised(other[0])} so I haven't searched for an answer."
                                         f"{offer(active)}{hint}")
    # A part of a product or an older name ("Brava", "Content Server") says enough to search with.
    if needs_product and len(active) > 1 and not any(any(named_products(text, categories))
                                                     for text in (typed, searched)):
        return SearchScope(clarification=f"Which product is your question about?{offer(active)} "
                                         f"{_REPLY_HINT.format(question=searched)}")
    return SearchScope()


def rewrite_fits(typed: str, rewritten: str, scope: SearchScope, categories: Iterable[TagCategory]) -> bool:
    """Whether a rewritten question keeps every listed product the typed one names, and names none outside the scope
    (the filter's aside, which may well differ from the conversation's). Otherwise it is about something else."""
    categories = list(categories)
    named = set(_named(rewritten, categories)[0])
    return set(_named(typed, categories)[0]) <= named and (scope.chosen_by == "filter" or named <= set(scope.codes))


def _last_products(history: Sequence[ConversationTurn], categories: list[TagCategory],
                   labels: dict[str, str]) -> tuple[list[str], list[str]]:
    """The listed and other products of the most recent turn that has any: searched for its answer, else named in its
    question."""
    for turn in reversed(history):
        known = [code for code in dict.fromkeys(turn.products) if code in labels]
        if known:
            return known, []
        known, other = _named(turn.question, categories)
        if known or other:
            return known, other
    return [], []


def question_replied_to(reply: str, history: Sequence[ConversationTurn],
                        categories: Iterable[TagCategory]) -> tuple[str, str | None] | None:
    """The question asked again when `reply` only names a product, right after a clarification, and the version the
    reply chooses with it ("InfoArchive 26.4"), if any; else None. The reply's product takes the place of the unlisted
    one ("Which databases does InfoArchive support?" + "Documentum"), and its version that of the question's."""
    categories = list(categories)
    versions = [value.code for category in categories if category.key == "version" for value in category.values]
    reply, version = split_version(reply, versions)
    match = _HINT.search(history[-1].answer) if history else None
    if match is None or not only_names_products(reply, categories):
        return None
    question = match.group(1)
    known, other = _named(reply, categories)
    labels = {value.code: value.label for category in categories if category.key == "product"
              for value in category.values}
    new = " and ".join([labels[code] for code in known] or other)
    unlisted = _named(question, categories)[1]
    # With two unlisted products it isn't clear which one the reply replaces: the question stays as it was.
    question = replace_name(question, unlisted[0], new) if new and len(unlisted) == 1 else question
    return replace_version(question, version, versions) if version else (question, None)


def _named(text: str, categories: Iterable[TagCategory]) -> tuple[list[str], list[str]]:
    known, other = named_products(text, categories)
    codes = {value.code for category in categories if category.key == "product" for value in category.values}
    if "Documentum D2" in other and "documentum" in codes:  # Documentum's own client, covered by its guides
        known = list(dict.fromkeys([*known, "documentum"]))
        other.remove("Documentum D2")
    return known, [name for name in other if name not in COMPONENTS and name not in FORMER_NAMES]
