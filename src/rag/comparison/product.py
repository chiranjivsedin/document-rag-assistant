"""Decide which product a version comparison is about, or that the person has to say (no I/O of its own).

In this order: the Product filter; the product named in the question as typed; the one named in the rewritten question
(a follow-up); the only active product, and only when the question names no product at all. Anything else is a
clarification, never another product's answer:

- two or more products named, or none with several to choose from;
- a product that isn't in the master list. Two checks find one: OTHER_PRODUCTS, and, when a product would otherwise be
  assumed, a name in the question that appears nowhere in that product's prepared changes ("Foobar", but not "Smart
  View" or "Oracle").
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from rag.comparison.model import AREAS, PLATFORM_CATEGORIES
from rag.dms.tags import TagCategory, TagValue

# OpenText products people may ask about. One that is in the master list is recognised from there instead.
OTHER_PRODUCTS = (
    "AppWorks", "Archive Server", "ArcSight", "Axcelerate", "Brava", "Capture Center", "Captiva", "Carbonite",
    "Core Capture", "Core Share", "Documentum", "Documentum D2", "eDOCS", "EnCase", "Exstream", "Filr", "Fortify",
    "GroupWise", "InfoArchive", "Intelligent Capture", "Intelligent Viewing", "LoadRunner", "Magellan", "MBPM",
    "Media Management", "Process Suite", "RightFax", "StreamServe", "TeamSite", "Vendor Invoice Management", "Vertica",
    "VIM", "Web Site Management",
)
# Older names of Content Management and its server: on their own they don't say which product of the list is meant, but
# next to a recognised product they are part of it ("Content Server in Content Management").
FORMER_NAMES = ("Content Server", "Content Suite", "Extended ECM", "Livelink", "xECM")

# Other names of a listed product (by code): longer ones that hold another product's name, and what a label shortens.
FULL_NAMES = {"documentum": ("Documentum Content Management", "Documentum CM"),
              "vim": ("Vendor Invoice Management", "Capture for SAP")}

_VERSION = re.compile(r"(?<![\w.])v?\d+(?:\.\d+)+(?![\w])", re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*")
# Words before a name: "changed in Foobar", "new for the foobar".
_BEFORE_NAME = frozenset({"in", "of", "for", "about", "with", "within"})
_ARTICLES = frozenset({"a", "an", "our", "the", "your"})
# The wording of the question itself, which is never a name. Words of the product's own notes needn't be listed.
_QUESTION_WORDS = _BEFORE_NAME | _ARTICLES | frozenset(
    "add added after all and any anything are at be been before between both breaking briefly but by can ce change "
    "changed changes compare compared comparing comparison could deprecated deprecation deprecations detail details "
    "did differ difference differences different discontinued do does dropped each every everything explain feature "
    "features find from full general get gimme give got had has have help hi hello how i if important improved "
    "improvements introduced is it its key know latest like list longer main major me most my need new newer no not "
    "notable now old older on only opentext or ot other out over overview please product products provide release "
    "released releases removal removals removed s same shall should show significant since so some something summarise "
    "summarize summary support supported t tell terms than thanks that them there these they thing things this those "
    "through to top up upgrade upgraded upgrades upgrading us use using v version versions vs versus want was we were "
    "what whats when where whether which while who why will would you".split())


# What may surround the name in a reply that only names a product.
_REPLY_WORDS = _ARTICLES | frozenset(
    "about and compare for i i'd in is it just like mean meant of ok okay one only or please product s sorry "
    "thank thanks to want yes you".split())


@dataclass(frozen=True)
class ProductChoice:
    """The product to compare, or a `clarification` to answer with instead (`reason` says why, for the log)."""

    code: str | None = None
    label: str | None = None
    overrides: tuple[str, ...] = ()  # products the question names that the Product filter overrules
    clarification: str | None = None
    reason: str | None = None  # "unrecognised" | "several" | "none"
    can_reply: bool = False  # the clarification lists products to choose from


def choose_product(filter_code: str | None, typed: str, searched: str, categories: Iterable[TagCategory],
                   own_words: Callable[[str], set[str]]) -> ProductChoice:
    """`typed` is the question as asked, `searched` the one it was rewritten into (the same without a rewrite).
    `own_words(code)`: the words of that product's prepared changes, read only when a product would be assumed."""
    values = _products(categories)
    labels = {value.code: value.label for value in values}
    known, other = _names(typed, values)
    if filter_code:
        named = [labels[code] for code in known if code != filter_code] + other
        return ProductChoice(filter_code, labels.get(filter_code, filter_code), overrides=tuple(named))

    active = [value.label for value in values if value.active]
    if not known and not other and searched != typed:
        known, other = _names(searched, values)
        typed_names_it = False
    else:
        typed_names_it = bool(known)
    if len(known) + len(other) > 1:
        return _ask("several", f"Your question names more than one product ({_listed([labels[c] for c in known] + other)}"
                               "). A comparison covers one product at a time.", active)
    if other:
        return _ask("unrecognised", _not_recognised(other[0]), active)
    if known:
        code = known[0]
    elif len(active) == 1:
        code = next(value.code for value in values if value.active)
    else:
        return _ask("none", "Which product do you want to compare?", active)
    if not typed_names_it:  # assumed, or from the rewrite: the typed question must not name something else
        texts = (typed,) if known else dict.fromkeys((typed, searched))
        unknown = next((name for text in texts if (name := _unknown_name(text, values, lambda: own_words(code)))), None)
        if unknown:
            return _ask("unrecognised", _not_recognised(unknown), active)
    return ProductChoice(code, labels[code])


def first_product(text: str, categories: Iterable[TagCategory]) -> str | None:
    """The first product named, in the master list or not, as written in the text."""
    spans = _spans(text, _products(categories))
    return text[spans[0][0]:spans[0][1]] if spans else None


def named_products(text: str, categories: Iterable[TagCategory]) -> tuple[list[str], list[str]]:
    """The codes of the master list's products named, and the names of other products."""
    return _names(text, _products(categories))


def replace_name(text: str, name: str, new: str) -> str:
    """The text with a product's name replaced, however it is spaced or capitalised."""
    pattern = _pattern(name)
    return pattern.sub(lambda _: new, text) if pattern else text


def only_names_products(text: str, categories: Iterable[TagCategory]) -> bool:
    """Whether the text is nothing but a product's name ("Documentum", "for Documentum, please")."""
    rest, count = _blank(text, _spans(text, _products(categories)))
    return count > 0 and all(word.lower() in _REPLY_WORDS for word in re.findall(r"[\w']+", rest))


def without_products(text: str, categories: Iterable[TagCategory]) -> str:
    """The text without the products it names, and the "in"/"for"/"and" that led to them."""
    rest, _ = _blank(text, _spans(text, _products(categories)))
    rest = re.sub(r"(?:\b(?:in|of|for|about|with|and|or)\s+|,\s*)?(?:the\s+)?\0(?:'s\b)?", " ", rest, flags=re.IGNORECASE)
    return re.sub(r"\s+([?.!,])", r"\1", re.sub(r"\s+", " ", rest)).strip()


def _blank(text: str, spans: list) -> tuple[str, int]:
    for start, end, *_ in reversed(spans):
        text = f"{text[:start]}\0{text[end:]}"
    return text, len(spans)


def _products(categories: Iterable[TagCategory]) -> list[TagValue]:
    return next((list(category.values) for category in categories if category.key == "product"), [])


def words_of(texts: Iterable[str]) -> set[str]:
    """The lower-case words of a product's changes, for `own_words`."""
    return {word.lower() for text in texts for word in _WORD.findall(text)}


def not_recognised(name: str) -> str:
    return f"I don't recognise \u201c{name}\u201d as a product in this library,"


def _not_recognised(name: str) -> str:
    return f"{not_recognised(name)} so I haven't compared anything."


def offer(active: list[str]) -> str:
    """The products to choose from, after a clarification's opening."""
    return f" Products you can ask about: {', '.join(active)}." if active else ""


def _ask(reason: str, opening: str, active: list[str]) -> ProductChoice:
    return ProductChoice(clarification=opening + offer(active), reason=reason, can_reply=bool(active))


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _pattern(name: str) -> re.Pattern | None:
    words = [re.escape(word) for word in re.split(r"[\s_-]+", name) if word]
    return re.compile(r"(?<!\w)" + r"[\s_-]+".join(words) + r"(?!\w)", re.IGNORECASE) if words else None


def _spans(text: str, values: list[TagValue]) -> list[tuple[int, int, str | None, str]]:
    """(start, end, code or None, name) of every product named, in order. Where names overlap the longest counts
    ("Documentum D2", not "Documentum"), and at the same length the master list's."""
    names = [(value.code, name) for value in values
             for name in dict.fromkeys((value.label, value.code, *FULL_NAMES.get(value.code, ())))]
    names += [(None, name) for name in (*OTHER_PRODUCTS, *FORMER_NAMES)]
    found = [(m.start(), m.end(), code, name) for code, name in names if (pattern := _pattern(name))
             for m in pattern.finditer(text)]
    kept: list[tuple[int, int, str | None, str]] = []
    for hit in sorted(found, key=lambda h: (h[0] - h[1], h[2] is None)):
        if all(hit[1] <= start or end <= hit[0] for start, end, *_ in kept):
            kept.append(hit)
    return sorted(kept, key=lambda h: h[0])


def _names(text: str, values: list[TagValue]) -> tuple[list[str], list[str]]:
    """(codes of the master list's products named, names of other products)."""
    spans = _spans(text, values)
    known = list(dict.fromkeys(code for *_, code, _name in spans if code))
    other = list(dict.fromkeys(name for *_, code, name in spans if code is None))
    if known:
        other = [name for name in other if name not in FORMER_NAMES]
    return known, other


def _unknown_name(text: str, values: list[TagValue], own_words: Callable[[], set[str]]) -> str | None:
    """A word used as a name that is neither the question's own wording nor in the product's changes. Used as a name:
    written with a capital, after "in", "of", "for"..., or right before a version. None when nothing is prepared:
    there is then nothing to compare it with, and no answer to get wrong."""
    for start, end, *_ in reversed(_spans(text, values)):
        text = text[:start] + " , " + text[end:]
    version_starts = {m.start() for m in _VERSION.finditer(text)}
    text = _VERSION.sub(lambda m: "," * len(m.group()), text)
    candidates, previous = [], ""
    for match in _WORD.finditer(text):
        word = match.group()
        lower = word.lower()
        gap = len(text[match.end():]) - len(text[match.end():].lstrip())
        if lower not in _QUESTION_WORDS and (word != lower or previous in _BEFORE_NAME
                                             or match.end() + gap in version_starts):
            candidates.append(word)
        if lower not in _ARTICLES:
            previous = lower
    if not candidates:
        return None
    own = own_words()
    if not own:
        return None
    own = own | words_of((*AREAS, *PLATFORM_CATEGORIES))
    return next((word for word in candidates if not _in(word.lower(), own)), None)


def _in(word: str, words: set[str]) -> bool:
    return word in words or word + "s" in words or (word.endswith("s") and word[:-1] in words)
