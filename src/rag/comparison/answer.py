"""Write the answer to a version comparison question from the selected items: a cited summary from the chat model
(Claude), or, without a model (Ollama), the items as a plain grouped list.

Items are numbered [1], [2]... in the order they are given (removed, deprecated, then new and changed by area), like
the passages of an ordinary answer; only cited items become sources, renumbered in order of first citation."""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from langchain_core.documents import Document
from langchain_core.language_models import BaseChatModel
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate

from rag.claude import ClaudeIncomplete
from rag.comparison.merge import Item, PlatformDiff
from rag.comparison.model import AREAS
from rag.comparison.question import ComparisonQuery
from rag.dms.tags import version_sort_key
from rag.generation.citations import has_no_words, renumber_citations, tidy_citations
from rag.generation.llm import Answer

# {product} is the product's label and a space, or nothing.
NO_NOTES_IN_RANGE = "There are no {product}release notes in the library for the releases after {low} up to {high}."
NOTHING_PREPARED = ("None of the {product}release notes in this range have been prepared for comparison yet. "
                    "An administrator can prepare them on the Documents screen.")
# For a product whose release notes the app doesn't prepare (only DEFAULT_COMPARISON_PRODUCT's are).
NOT_AVAILABLE = "Comparing versions isn't available for {product}yet: its release notes can't be prepared."
PLATFORM_CAVEAT = ("From the release notes' support matrices; check OpenText's Compatibility Matrix before "
                   "upgrading.")
NO_CHANGES = "The prepared release notes list no matching changes in this range."
# When one end has no platform list, only the other end's entries in these categories are shown (matched as words
# within the category name, which extraction writes in plain text, e.g. "Operating systems").
KEY_PLATFORM_CATEGORIES = ("operating system", "database", "application server", "java")

# Above this many items, new and changed items go to the model by name only (removals and deprecations, and the
# areas the question names, keep their summaries): the answer gives only a few highlights per area, and a wide range
# (16.2 -> 26.4: 2,700 items, ~90% new or changed) would otherwise cost ~125K input tokens and risk a cut-off answer.
# 23.4 -> 24.4 (425 items) stays in full.
COMPACT_ABOVE = 500
COMPACT_NOTE = ("This range is wide, so new and changed items outside the question's topic are given by name only: "
                "describe them only as far as their names say, adding no detail. Keep each Removed and Deprecated "
                "bullet to one short line.")
# Words of the area names too general to tie a question's topic to an area.
# Words of the area names that don't name the area on their own: common words, and words of product names such as
# "Content Server" / "Content Management" ("content"), "folder view" ("view"), "the rest" ("rest"), "Records Center"
# ("center"); the area is still found by its other words (Aviator, Smart, API, Archive).
_GENERIC_AREA_WORDS = frozenset({"and", "other", "user", "interface", "management", "business", "applications",
                                 "processes", "development", "configuration", "deployment", "upgrade", "compliance",
                                 "storage", "authentication", "content", "view", "rest", "center"})

logger = logging.getLogger(__name__)

_REMOVAL_STATUSES = ("removed", "deprecated")
_CHANGE_STATUSES = ("new", "changed")


@dataclass
class Coverage:
    versions: list[str]  # every release in the range, in version order
    prepared: list[str]  # releases with extracted rows
    missing_notes: list[str]  # no release note in the library
    not_prepared: list[str]  # a release note, but no rows yet
    pending: list[str]  # rows used, but their file changed or was prepared with older settings


def coverage_line(c: Coverage, low: str, high: str) -> str:
    """E.g. "Covers 22 releases after 16.2 up to 24.4; no release notes: 26.3; not prepared yet: 20.3"."""
    count = len(c.versions)
    parts = [f"Covers {count} release{'' if count == 1 else 's'} after {low} up to {high}"]
    for label, versions in (("no release notes", c.missing_notes), ("not prepared yet", c.not_prepared),
                            ("re-extraction pending", c.pending)):
        if versions:
            parts.append(f"{label}: {', '.join(versions)}")
    return "; ".join(parts)


def item_documents(items: list[Item]) -> list[Document]:
    """One source document per item, from its first citation: the quote as the excerpt, and where it is."""
    docs = []
    for item in items:
        first = item.citations[0]
        folders = first.source.replace("\\", "/").split("/")
        doc_type = folders[2] if len(folders) > 3 else ""
        docs.append(Document(page_content=first.quote, metadata={
            "source": first.source, "product": first.product, "version": first.version, "doc_type": doc_type,
            "page": first.page}))
    return docs


def product_line(product: str, overrides: Sequence[str] = ()) -> str:
    """Which product a comparison covers; `overrides`: other products the question names, when the filter decided."""
    if not overrides:
        return f"Product: {product}."
    return (f"Product: {product}, as set in the Product filter. Your question also mentions {', '.join(overrides)}: "
            "change the filter to compare that instead.")


def write_answer(query: ComparisonQuery, items: list[Item], platforms: PlatformDiff, coverage: Coverage,
                 chat_model: BaseChatModel | None, product: str | None = None, overrides: Sequence[str] = (),
                 can_prepare: bool = True) -> Answer:
    """The answer, opening with the product (its label) and the coverage line. With nothing prepared in the range the
    reply is fixed, without a model call: NO_NOTES_IN_RANGE when the range has no release note at all (or no release),
    else NOTHING_PREPARED, or NOT_AVAILABLE for a product whose notes can't be prepared. Without a model, or with no
    items to summarise, the items are listed plainly, each cited."""
    about = product_line(product, overrides) if product else ""
    if not coverage.prepared:
        fixed = (NO_NOTES_IN_RANGE if not coverage.not_prepared else NOTHING_PREPARED if can_prepare
                 else NOT_AVAILABLE)
        text = fixed.format(product=f"{product} " if product else "", low=query.low, high=query.high)
        if overrides:
            text = f"{about}\n\n{text}"
        return Answer(text=text, sources=[], retrieved=[], model_used=False)
    items = _ordered([i for i in items if _wanted(i, query.only)])
    docs = item_documents(items)
    opening = " ".join(part for part in (about, coverage_line(coverage, query.low, query.high)) if part)
    if chat_model is not None and items:
        try:
            reply = _chain(chat_model).invoke(_inputs(query, items, platforms, opening, product))
        except ClaudeIncomplete as error:
            if error.reason != "max_tokens":
                raise
            # The answer was paid for but cut off: show the plain list rather than an error.
            logger.warning("The comparison answer %s -> %s (%d items) was cut off; showing the plain list",
                           query.low, query.high, len(items))
            reply = ""
        text = tidy_citations(reply, len(items)).strip()
        if not has_no_words(text):
            text, order = renumber_citations(text)
            return Answer(text=f"{opening}\n\n{text}", sources=[docs[n - 1] for n in order], retrieved=docs)
    text = "\n".join([opening, "", *_sections(query, items, platforms, _plain_line, counts=False)]).rstrip()
    return Answer(text=text, sources=docs, retrieved=docs, model_used=False)


def removal_version(item: Item, low: str, high: str) -> str:
    """The version an item was removed in: a citation's removed_in, or the note version of a discontinued notice,
    the earliest inside the range (falling back to the first note's version)."""
    named = [c.removed_in or (c.version if c.kind == "discontinued" else None) for c in item.citations]
    return _first_in_range(named, low, high) or item.versions[0]


def deprecation_version(item: Item, low: str, high: str) -> str:
    """The version an item was deprecated in: the earliest deprecated_in, or note version of a deprecation notice,
    even when it is before the range (a notice deprecated in 16.0 that is only removed after the range is still
    listed for an upgrade from 16.2). Only when no citation names one: the earliest note version in range, then the
    first."""
    named = [v for v in (c.deprecated_in or (c.version if c.kind == "deprecated" else None) for c in item.citations)
             if v]
    if named:
        return min(named, key=version_sort_key)
    return _first_in_range(item.versions, low, high) or item.versions[0]


def _deprecation_label(item: Item, low: str, high: str) -> tuple[str, str]:
    """(version, where): where is "before this range", "after this range" or ""."""
    version = deprecation_version(item, low, high)
    if version_sort_key(version) <= version_sort_key(low):
        return version, "before this range"
    if version_sort_key(version) > version_sort_key(high):
        return version, "after this range"
    return version, ""


def _first_in_range(versions: list[str | None], low: str, high: str) -> str | None:
    inside = [v for v in versions
              if v and version_sort_key(low) < version_sort_key(v) <= version_sort_key(high)]
    return min(inside, key=version_sort_key) if inside else None


def _wanted(item: Item, only: str | None) -> bool:
    if only == "removed":
        return item.status in _REMOVAL_STATUSES
    if only == "new":
        return item.status in _CHANGE_STATUSES
    return True


def _area_rank(area: str) -> int:
    return AREAS.index(area) if area in AREAS else len(AREAS)


def _ordered(items: list[Item]) -> list[Item]:
    """Removed, deprecated, then new and changed together by area (version order within an area); stable."""
    def key(item: Item) -> tuple:
        if item.status in _REMOVAL_STATUSES:
            return (_REMOVAL_STATUSES.index(item.status), 0, ())
        return (2, _area_rank(item.area), version_sort_key(item.versions[0]))
    return sorted(items, key=key)


def _removal_plan(item: Item, plain: bool) -> str | None:
    """How a deprecated item's removal date reads: the latest notice's date, or that it is no longer stated, plus the
    earlier dates when release notes moved or dropped it. None when no notice ever gave a date."""
    if item.will_be_removed_in:
        text = f"will be removed in {item.will_be_removed_in}"
    elif item.earlier_removal_dates:
        text = "removal date no longer stated"
    else:
        return None
    if item.earlier_removal_dates:
        earlier = ", ".join(item.earlier_removal_dates)
        text += f"; earlier notes said {earlier}" if plain else f" (earlier notes said {earlier})"
    return text


def _plain_line(number: int, item: Item, low: str, high: str) -> str:
    if item.status == "removed":
        label = removal_version(item, low, high)
    elif item.status == "deprecated":
        version, where = _deprecation_label(item, low, high)
        label = version + (f", {where}" if where else "")
        plan = _removal_plan(item, plain=True)
        if plan:
            label += f", {plan}"
    else:
        label = item.versions[0] + (", changed" if item.status == "changed" else "")
    return f"- {item.subject}: {item.summary} ({label}) [{number}]"


def _prompt_line(number: int, item: Item, low: str, high: str) -> str:
    if item.status == "removed":
        when = f"removed in {removal_version(item, low, high)}"
    elif item.status == "deprecated":
        version, where = _deprecation_label(item, low, high)
        when = f"deprecated in {version}" + (f" ({where})" if where else "")
        plan = _removal_plan(item, plain=False)
        if plan:
            when += f"; {plan}"
    else:
        when = f"{item.status} in {item.versions[0]}"
    return f"[{number}] {item.subject} ({when}): {item.summary}"


def _short_prompt_line(number: int, item: Item, low: str, high: str) -> str:
    return f"[{number}] {item.subject} ({item.status} in {item.versions[0]})"


def topic_areas(topic: str) -> set[str]:
    """The areas a question's topic names, by a shared word (e.g. "Search changes" -> Search, "Teams" -> Microsoft
    365 / Office / Teams / Outlook); none for a general topic such as "what changed"."""
    words = set(re.findall(r"[a-z0-9]+", topic.lower()))
    return {area for area in AREAS
            if words & (set(re.findall(r"[a-z0-9]+", area.lower())) - _GENERIC_AREA_WORDS)}


def _sections(query: ComparisonQuery, items: list[Item], platforms: PlatformDiff, line, counts: bool) -> list[str]:
    """Markdown lines: ## Removed, ## Deprecated, ## Platform support, ## New and changed: <area> (only the
    sections the question asks for). Items are numbered by their position in `items`."""
    numbered = list(enumerate(items, 1))
    out: list[str] = []
    if not items:
        out += [NO_CHANGES, ""]

    def section(heading: str, members: list[tuple[int, Item]]) -> None:
        if members:
            out.append(f"## {heading}" + (f" ({len(members)} item{'' if len(members) == 1 else 's'})"
                                          if counts else ""))
            out.extend(line(n, i, query.low, query.high) for n, i in members)
            out.append("")

    section("Removed", [(n, i) for n, i in numbered if i.status == "removed"])
    section("Deprecated", [(n, i) for n, i in numbered if i.status == "deprecated"])
    if query.only != "new":
        out += ["## Platform support", *platform_lines(platforms, query.low, query.high, query.only), ""]
    areas = dict.fromkeys(i.area for i in items if i.status in _CHANGE_STATUSES)
    for area in areas:
        section(f"New and changed: {area}",
                [(n, i) for n, i in numbered if i.status in _CHANGE_STATUSES and i.area == area])
    return out


def platform_lines(platforms: PlatformDiff, low: str, high: str, only: str | None = None) -> list[str]:
    """The platform support section's lines: the caveat, then what is no longer and newly supported (only the
    former when the question asks only about removals), or which end has no platform list."""
    out = platform_notice(platforms, low, high)

    def listing(title: str, groups: dict[str, list[str]], key_only: bool = False) -> None:
        groups = {c: names for c, names in groups.items()
                  if not key_only or any(k in c.lower() for k in KEY_PLATFORM_CATEGORIES)}
        if groups:
            out.append(title)
            out.extend(f"- {category}: {', '.join(names)}" for category, names in groups.items())

    if not platforms.low_available and not platforms.high_available:
        pass  # platform_notice() says so
    elif not platforms.low_available:
        if only != "removed":
            listing(f"{high} supports (main categories):", platforms.added, key_only=True)
    elif not platforms.high_available:
        listing(f"{low} supported (main categories):", platforms.dropped, key_only=True)
    else:
        listing(f"No longer supported in {high} (supported in {low}):", platforms.dropped)
        if only != "removed":
            listing(f"Newly supported in {high}:", platforms.added)
        if not platforms.dropped and (only == "removed" or not platforms.added):
            out.append(f"No differences found between the {low} and {high} platform lists.")
    return out


def platform_notice(platforms: PlatformDiff, low: str, high: str) -> list[str]:
    """The lines the platform section always carries: the caveat (with the "as of" note) and, when an end has no
    platform list, a sentence saying so. The model is told to include them as written."""
    out = [PLATFORM_CAVEAT + (f" {platforms.as_of_note}." if platforms.as_of_note else "")]
    if not platforms.low_available and not platforms.high_available:
        out.append(f"No platform lists are available for {low} or {high}.")
    elif not platforms.low_available:
        out.append(f"No platform list for {low} is available, so what is no longer supported can't be listed.")
    elif not platforms.high_available:
        out.append(f"No platform list for {high} is available, so what is no longer supported can't be listed.")
    return out


# Written for Claude (the only model that gets this prompt); not yet checked against real answers.
COMPARISON_PROMPT = ChatPromptTemplate.from_messages([
    (
        "system",
        "You summarise the changes between two releases of a product for someone planning an upgrade, using only "
        "the numbered items given, which were taken from the release notes.\n"
        "- Use only the items given. Do not guess or add outside knowledge. Items that are clearly the same "
        "change may be described together.\n"
        "- Write sections in this order, leaving out sections with no items: Removed, Deprecated, "
        "Platform support, then one New and changed section per area.\n"
        "- Format: Use only `## ` headings and `- ` bullet lines, besides plain paragraphs; no bold, italics, "
        "tables, numbered or nested lists, and no other heading levels.\n"
        "- Removed and Deprecated: give every item with the version it applies to; for a deprecated item, say when "
        "it will be removed if that is given.\n"
        "- Platform support: summarise what is no longer and what is newly supported, and include these lines as "
        "written:\n{caveat}\nPlatform entries have no numbers: don't cite them.\n"
        "- New and changed: for each area, say how many items it has, give a one-line summary, then the most "
        "significant items.\n"
        '- End each statement about an item with its number, e.g. "Tempo Box integration was removed in 22.4 [3]." '
        "Cite only the items that state it.\n"
        "- The coverage line is shown above your answer: don't repeat it.\n"
        "- End with this line: Ask e.g. '{hint}' for the full list of one area.",
    ),
    ("human", "{product}Releases compared: after {low} up to {high}.\nCoverage: {coverage}\n{focus}\nItems:\n\n{items}"),
])


def _chain(chat_model: BaseChatModel):
    return COMPARISON_PROMPT | chat_model | StrOutputParser()


def _focus(query: ComparisonQuery) -> str:
    lines = []
    if query.only == "removed":
        lines.append("The question asks only about removals: write only the Removed, Deprecated and Platform "
                     "support sections.")
    elif query.only == "new":
        lines.append("The question asks only about new features: write only the New and changed sections.")
    if query.topic:
        lines.append(f"Topic of the question: {query.topic}. Give every item that matches this topic in full and "
                     "leave out the others; if the topic is general (e.g. 'what changed'), treat it as no topic.")
    return "\n".join(lines)


def _inputs(query: ComparisonQuery, items: list[Item], platforms: PlatformDiff, opening: str,
            product: str | None = None) -> dict:
    compact = len(items) > COMPACT_ABOVE
    full_areas = topic_areas(query.topic) if compact else set()

    def line(number: int, item: Item, low: str, high: str) -> str:
        if compact and item.status in _CHANGE_STATUSES and item.area not in full_areas:
            return _short_prompt_line(number, item, low, high)
        return _prompt_line(number, item, low, high)

    focus = "\n".join(part for part in (_focus(query), COMPACT_NOTE if compact else "") if part)
    return {
        "caveat": "\n".join(platform_notice(platforms, query.low, query.high)),
        "hint": f"{_hint_area(items)} changes between {query.low} and {query.high}",
        "product": f"Product: {product}\n" if product else "",
        "low": query.low,
        "high": query.high,
        "coverage": opening,
        "focus": focus,
        "items": "\n".join(_sections(query, items, platforms, line, counts=True)).rstrip(),
    }


def _hint_area(items: list[Item]) -> str:
    """The area named in the follow-up hint: the first one with new or changed items, else Smart View."""
    return next((i.area for i in items if i.status in _CHANGE_STATUSES), "Smart View")
