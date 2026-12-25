"""Which single version an ordinary question is about, when the Version filter isn't set (no I/O).

Only versions of the master list count, and only when the question is clearly about one of them. An upgrade is about the
version it goes to ("from 16.2 to 24.4": 24.4), whose guides describe it. Two versions, an open range ("since 22.4",
"22.4 or later") or another product's version ("PostgreSQL 16.2") limit nothing: every version is searched.
"""

import re
from collections.abc import Iterable

from rag.comparison.question import asks_how_to_upgrade, is_upgrade

# A dotted version as a whole token, as in rag.comparison.question: "24.4.1" is one (unlisted) version, not "24.4".
_VERSION = re.compile(r"(?<![\w.])v?(\d+(?:\.\d+)+)(?!\d)(?!\.\d)", re.IGNORECASE)
# Right before a number: software the guides mention with versions of its own, or a place in a document.
_NOT_OURS = re.compile(
    r"\b(?:postgres(?:ql)?|oracle|sql server|mysql|mariadb|db2|java|jdk|jre|openjdk|tomcat|jboss|wildfly|weblogic|"
    r"websphere|nginx|apache|windows|linux|rhel|red hat|ubuntu|suse|sles|docker|kubernetes|openshift|helm|chrome|"
    r"firefox|edge|safari|android|ios|macos|node(?:\.js)?|python|\.net|elasticsearch|solr|"
    r"section|chapter|step|page|table|figure)"
    r"(?:\s+(?:database|server|enterprise|framework|linux|version|release|v))*\s*$", re.IGNORECASE)
_RANGE_BEFORE = re.compile(r"\b(?:since|after|before|until|(?:newer|later|older|earlier)\s+than)\s+"
                           r"(?:(?:version|release|(?-i:[A-Z]\w*))\s+){0,3}$", re.IGNORECASE)
_RANGE_AFTER = re.compile(r"\s*(?:\+|(?:or|and)\s+(?:later|newer|above|higher|up|earlier|older|below)\b)", re.IGNORECASE)
_DIRECTION = re.compile(r"\b(from|to|into)\b|->|\u2192", re.IGNORECASE)


def choose_version(typed: str, searched: str, versions: Iterable[str]) -> str | None:
    """The version to search, or None for all. `typed` is the question as asked; only when it names no listed version
    does the one in `searched`, the complete question a follow-up was rewritten into, count."""
    known = set(versions)
    found = _about(typed if _mentions(typed, known) else searched, known)
    return found[0].group(1) if found else None


def split_version(reply: str, versions: Iterable[str]) -> tuple[str, str | None]:
    """A short reply without the one listed version it names, and that version: "InfoArchive 26.4" -> "InfoArchive ",
    "26.4". Unchanged, with None, when it names none or several."""
    found = _mentions(reply, set(versions))
    if len(found) != 1:
        return reply, None
    before = re.sub(r"\b(?:version|release|CE)\s*$", "", reply[:found[0].start()], flags=re.IGNORECASE)
    return f"{before} {reply[found[0].end():]}", found[0].group(1)


def replace_version(question: str, new: str, versions: Iterable[str]) -> tuple[str, str | None]:
    """The question about version `new` instead of the one it is about, and `new`. One the question already names
    changes nothing (None): replying "Content Management 16.2" to "from 16.2 to 24.4" doesn't change the target."""
    known = set(versions)
    if new in {m.group(1) for m in _mentions(question, known)}:
        return question, None
    for mention in reversed(_about(question, known)):
        question = question[:mention.start(1)] + new + question[mention.end(1):]
    return question, new


def depends_on_product(typed: str, searched: str, versions: Iterable[str]) -> bool:
    """Whether the question can't be answered without knowing the product: it names a listed version, which several
    products may have, or asks how to upgrade or migrate."""
    known = set(versions)
    return any(_mentions(text, known) or asks_how_to_upgrade(text) for text in (typed, searched))


def _about(text: str, known: set[str]) -> list[re.Match]:
    """The mentions of the one version the text is about; none when that isn't clear."""
    found = _mentions(text, known)
    if any(_RANGE_BEFORE.search(text[:m.start()]) or _RANGE_AFTER.match(text, m.end()) for m in found):
        return []
    if is_upgrade(text):
        found = _targets(text, found)
    return found if len({m.group(1) for m in found}) == 1 else []


def _mentions(text: str, known: set[str]) -> list[re.Match]:
    return [m for m in _VERSION.finditer(text) if m.group(1) in known and not _NOT_OURS.search(text[:m.start()])]


def _targets(text: str, found: list[re.Match]) -> list[re.Match]:
    """An upgrade's versions without those it comes from: the last one it goes "to", else those with no direction."""
    to, neither, end = [], [], 0
    for mention in found:
        direction = [m.group().lower() for m in _DIRECTION.finditer(text, end, mention.start())]
        if not direction:
            neither.append(mention)
        elif direction[-1] != "from":
            to.append(mention)
        end = mention.end()
    return to[-1:] or neither
