"""Recognise a version comparison question ("difference between 16.2 and 24.4", "what's new since 23.1").

Pure text rules, no I/O. Only recognised phrase shapes count, and only their two endpoint versions are checked
against the master Version list; other numbers in the question are ignored. Anything else (one version, an unknown
endpoint, the same version twice, a bare "X to Y" or "since X" without a change cue, or anything about upgrading
from X to Y except what changed) is not a comparison and goes to normal Chat."""

import re
from dataclasses import dataclass

from rag.dms.tags import version_sort_key

# A dotted version as a whole token (optional "v" prefix): not inside a longer number or word; a sentence period
# may follow. Any number of dotted parts, so "16.2.4" is one (unknown) endpoint, not "16.2".
_T = r"(?<![\w.])v?(\d+(?:\.\d+)+)(?!\d)(?!\.\d)"
_PFX = r"(?:[A-Za-z]{1,3}\s+)?"  # "CE 24.4"
_I = re.IGNORECASE

# Explicit shapes: no change cue needed.
_EXPLICIT = [
    re.compile(rf"\b(?:(?:differences?|upgrad\w+|migrat\w+)\s+)?(?:between|from)\s+{_T}\s+(?:and|to|through|up\s+to)\s+{_PFX}{_T}", _I),
    re.compile(rf"{_T}\s*(?:vs\.?|versus)\s*{_PFX}{_T}", _I),
    re.compile(rf"\b(?:do\s+)?{_T}\s+and\s+{_PFX}{_T}\s+differ\w*", _I),
    re.compile(rf"\bcompar\w+\s+{_T}\s+(?:with|to|and)\s+{_PFX}{_T}", _I),
    re.compile(rf"{_T}\s+compared\s+(?:to|with)\s+{_PFX}{_T}", _I),
]
# Bare "X to Y" / "X - Y": only with a change cue.
_BARE = re.compile(rf"{_T}\s*(?:to|-|\u2013|->|\u2192)\s*{_T}", _I)
_SINCE = re.compile(rf"\b(?:since|after)\s+{_T}", _I)
_CUE = re.compile(r"\b(new|chang\w*|differ\w*|difference|removed|removals?|deprecat\w*|discontinued|dropped|added|"
                  r"introduced|upgrad\w*)\b|what['\u2019]?s new", _I)
# Upgrading or migrating: answered by the guides, unless the question asks what changed.
_UPGRADE = re.compile(r"\b(?:upgrad|migrat)\w*", _I)
_HOW_TO = re.compile(r"\bhow\s+(?:do|can|could|should|would|to)\b|\b(?:can|could|should|must|may)\s+(?:i|we|you)\b|"
                     r"\bdo\s+(?:i|we|you)\s+(?:need|have)\b|\bis\s+it\s+possible\b|"
                     r"\b(?:steps?|procedures?|process|instructions?|guides?|paths?|prerequisites?|requirements?)\b", _I)
_CHANGES = re.compile(r"\bno\s+longer\b|\b(?:what|which|anything|everything)\s+new\b|\bnew\s+(?:features?|functionality|capabilities|in)\b|\bwhat(?:['\u2019]?s|\s+is)\s+new\b|"
                      r"\b(?:chang\w*|differ\w*|removed|removals?|deprecat\w*|discontinued|dropped|added|"
                      r"introduced|compar\w*)\b", _I)
_REMOVED = re.compile(r"\b(removed|removals?|discontinued|dropped|no longer supported)\b", _I)
_NEW = re.compile(r"\bnew (features?|functionality|capabilities)\b", _I)
_FILLER = re.compile(r"^(?:compared|up|to|from|with|in|and|between|vs|versus|since|after|on|of)\b\s*|"
                     r"\s*\b(?:compared|up|to|from|with|in|and|between|vs|versus|since|after|on|of)$", _I)


@dataclass(frozen=True)
class ComparisonQuery:
    low: str
    high: str
    topic: str
    only: str | None  # "removed" | "new" | None


def _topic(question: str, span: tuple[int, int]) -> str:
    text = question[:span[0]] + " " + question[span[1]:]
    text = re.sub(r"\s+", " ", text).strip(" \t?!.,;:")
    while True:
        stripped = _FILLER.sub("", text).strip(" ,;:")
        if stripped == text:
            return text
        text = stripped


def _only(question: str) -> str | None:
    removed, new = bool(_REMOVED.search(question)), bool(_NEW.search(question))
    if removed and not new:
        return "removed"
    if new and not removed:
        return "new"
    return None


def is_upgrade(question: str) -> bool:
    return bool(_UPGRADE.search(question))


def is_about_upgrading(question: str) -> bool:
    """Whether it is about an upgrade or migration itself (steps, requirements, support...), not about what changed."""
    return is_upgrade(question) and not _CHANGES.search(question)


def asks_how_to_upgrade(question: str) -> bool:
    """Whether it asks for upgrade or migration instructions."""
    return is_about_upgrading(question) and bool(_HOW_TO.search(question))


def _find_pair(question: str):
    for shape in _EXPLICIT:
        m = shape.search(question)
        if m:
            return m
    m = _BARE.search(question)
    if m and _CUE.search(question):
        return m
    return None


def looks_like_comparison(question: str) -> bool:
    """Whether the question has a comparison's shape, before its versions are checked: a cheap test, so ordinary
    questions never need the master Version list. False means parse_comparison() would return None."""
    if is_about_upgrading(question):
        return False
    return bool(_find_pair(question) or (_SINCE.search(question) and _CUE.search(question)))


def parse_comparison(question: str, versions: list[str]) -> ComparisonQuery | None:
    if not versions or is_about_upgrading(question):
        return None
    known = set(versions)
    pair = _find_pair(question)
    if pair:
        a, b = pair.group(1), pair.group(2)
        if a not in known or b not in known:
            return None
        low, high = sorted((a, b), key=version_sort_key)
    else:
        pair = _SINCE.search(question)
        if not pair or pair.group(1) not in known or not _CUE.search(question):
            return None
        low, high = pair.group(1), max(versions, key=version_sort_key)
    if version_sort_key(low) >= version_sort_key(high):
        return None
    return ComparisonQuery(low=low, high=high, topic=_topic(question, pair.span()), only=_only(question))
