"""Does an upload look like the product, version and document type chosen for it?

Plain rules over the file's name and its first pages of text: no model and no service. The answer is only ever a
warning, because names mislead: add-ons carry their own version numbers, and guides mention other products.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from rag.comparison.product import named_products
from rag.dms.tags import TagCategory, TagValue

# Of the pages with text: the first has the title, and OpenText's guides name their version on the second ("This
# documentation has been created for ... CE 22.4").
TITLE_PAGES, VERSION_PAGES = 1, 2
PAGE_CHARS = 1500

_VERSION = re.compile(r"(?<![\w.])v?(\d{2}\.\d{1,2})(?:\.\d+)*(?![\d.]*\d)", re.IGNORECASE)
_WORD = re.compile(r"[a-z]+")
_COMMON_WORDS = frozenset({"and", "document", "documents", "guide", "guides", "manual", "note", "notes", "of", "the"})
_STEM = 5  # letters compared, so "admin-guide" matches "Administration" and "developer-guide" "Development"


@dataclass(frozen=True)
class Mismatch:
    field: str  # product | version | doc_type
    message: str  # one sentence for the administrator
    suggested: str | None = None  # the active code the file points at, when there is exactly one


class ClassificationMismatch(Exception):
    """The upload looks like something else than was chosen. Nothing is stored; the administrator decides."""

    def __init__(self, mismatches: Sequence[Mismatch]):
        super().__init__("This file may not match the product, version or document type you chose.")
        self.mismatches = list(mismatches)


def find_mismatches(filename: str, pages: Sequence[str], chosen: dict[str, str],
                    categories: Sequence[TagCategory]) -> list[Mismatch]:
    """`chosen`: the codes picked for product, version and doc_type. `pages`: the file's text."""
    name = filename.rpartition(".")[0].replace("_", " ") or filename
    pages = [page[:PAGE_CHARS] for page in pages if page.strip()]
    title, first_pages = "\n".join(pages[:TITLE_PAGES]), "\n".join(pages[:VERSION_PAGES])
    values = {category.key: category.values for category in categories if category.builtin}
    versions, types = values.get("version", []), values.get("doc_type", [])
    listed = {value.code for value in versions}  # in running text "12.4" may be a section number
    evidence = {  # what each says; the text is only asked when the file name says nothing
        "product": (named_products(name, categories)[0], named_products(title, categories)[0]),
        "version": (_versions(name), [v for v in _versions(first_pages) if v in listed]),
        "doc_type": (_types(name, types), _types(title, types)),
    }
    found = []
    for field, (by_name, by_text) in evidence.items():
        named = by_name or by_text
        if named and not _agrees(field, chosen[field], named):
            where = "file name says" if by_name else "first pages say"
            found.append(_mismatch(field, chosen[field], named, where, values.get(field, [])))
    return found


def _agrees(field: str, code: str, named: Sequence[str]) -> bool:
    if field == "doc_type":  # "cs-release-notes" and "release-notes" are both release notes
        return any(_stems(code) & _stems(other) for other in named)
    return code in named


def _versions(text: str) -> list[str]:
    return list(dict.fromkeys(match.group(1) for match in _VERSION.finditer(text)))


def _types(text: str, values: Sequence[TagValue]) -> list[str]:
    words = {word[:_STEM] for word in _WORD.findall(text.lower())}
    return [value.code for value in values if value.active and (stems := _stems(value.code)) and stems <= words]


def _stems(code: str) -> set[str]:
    return {word[:_STEM] for word in _WORD.findall(code.lower()) if word not in _COMMON_WORDS}


def _mismatch(field: str, code: str, named: Sequence[str], where: str, values: Sequence[TagValue]) -> Mismatch:
    labels = {value.code: value.label for value in values}
    active = [value.code for value in values if value.active and value.code in named]
    said = " and ".join(labels.get(other, other) for other in named)
    label = {"product": "Product", "version": "Version", "doc_type": "Document type"}[field]
    return Mismatch(field, f"{label}: you chose {labels.get(code, code)}, but the {where} {said}.",
                    active[0] if len(active) == 1 else None)
