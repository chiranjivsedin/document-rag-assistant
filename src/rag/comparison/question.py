"""Recognise a version comparison question ("difference between 16.2 and 24.4", "what's new since 23.1").

Pure text rules, no I/O. Versions are whole tokens from the master Version list; anything else (one version, an
unknown version, the same version twice, comparison words without two versions) is not a comparison and goes to
normal Chat."""

import re
from dataclasses import dataclass

from rag.dms.tags import version_sort_key

# A dotted version as a whole token: not inside a longer number ("116.2", "16.2.4"); a sentence period may follow.
_VERSION = re.compile(r"(?<![\d.])\d+\.\d+(?!\d)(?!\.\d)")
_V = r"\d+\.\d+"
_COMPARE_WORDS = re.compile(r"\b(between|to|through|vs\.?|versus|differ\w*|difference|compare\w*|comparison)(?!\w)", re.I)
_SINCE_WORDS = re.compile(r"\b(since|after)\b", re.I)
_REMOVED = re.compile(r"\b(removed|removals?|discontinued|dropped|no longer supported)\b", re.I)
_NEW = re.compile(r"\bnew (features?|functionality|capabilities)\b", re.I)

# Version phrases cut out of the question to get the topic, longest first.
_PHRASES = [
    re.compile(rf"\b(upgrade|upgrading|migrat\w+)?\s*(between|from)\s+{_V}\s+(and|to|through)\s+{_V}", re.I),
    re.compile(rf"\b(upgrade|upgrading|migrat\w+)\s+to\s+{_V}", re.I),
    re.compile(rf"{_V}\s+(to|through|vs\.?|versus|and)\s+{_V}", re.I),
    re.compile(rf"\b(since|after|from)\s+{_V}", re.I),
]


@dataclass(frozen=True)
class ComparisonQuery:
    low: str
    high: str
    topic: str
    only: str | None  # "removed" | "new" | None


def _topic(question: str) -> str:
    text = question
    for phrase in _PHRASES:
        text = phrase.sub(" ", text)
    text = _VERSION.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" \t?!.,;:")
    return re.sub(r"\b(between|from|and|to|vs|versus|since|after)$", "", text, flags=re.I).strip(" ,;:")


def _only(question: str) -> str | None:
    removed, new = bool(_REMOVED.search(question)), bool(_NEW.search(question))
    if removed and not new:
        return "removed"
    if new and not removed:
        return "new"
    return None


def parse_comparison(question: str, versions: list[str]) -> ComparisonQuery | None:
    if not versions:
        return None
    known = set(versions)
    mentioned = {m.group() for m in _VERSION.finditer(question)}
    mentioned_known = sorted(mentioned & known, key=version_sort_key)
    if mentioned - known:
        return None  # a version the master list doesn't have: normal Chat
    if len(mentioned_known) >= 2 and _COMPARE_WORDS.search(question):
        low, high = mentioned_known[0], mentioned_known[-1]
    elif len(mentioned_known) == 1 and _SINCE_WORDS.search(question):
        low, high = mentioned_known[0], max(versions, key=version_sort_key)
    else:
        return None
    if version_sort_key(low) >= version_sort_key(high):
        return None
    return ComparisonQuery(low=low, high=high, topic=_topic(question), only=_only(question))
