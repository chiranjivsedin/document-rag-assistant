"""Version comparison: choose the items of a version range, merge repeats, and diff platform support (no I/O)."""

from dataclasses import dataclass

from rag.comparison.model import (AREAS, ChangeRow, PlatformRow, classify, covered_versions,
                                  normalise_subject)
from rag.dms.tags import version_sort_key

_STATUS_ORDER = {"removed": 0, "deprecated": 1, "new": 2, "changed": 3}


@dataclass
class Item:
    status: str
    area: str
    subject: str
    summary: str
    versions: list[str]
    will_be_removed_in: str | None
    citations: list[ChangeRow]


@dataclass
class PlatformDiff:
    dropped: dict[str, list[str]]
    added: dict[str, list[str]]
    low_available: bool
    high_available: bool
    as_of_note: str | None


def _area_rank(area: str) -> int:
    return AREAS.index(area) if area in AREAS else len(AREAS)  # unknown areas go after "Other"


def _citation_key(row: ChangeRow) -> tuple:
    return (version_sort_key(row.version), row.source, row.page, row.subject)


def select_items(rows: list[ChangeRow], low: str, high: str) -> list[Item]:
    """Items for low < v <= high. Removed/deprecated notices merge across releases by subject (any removed
    member makes the group removed); new/changed merge only within one version and subject. The merged item's
    area, subject and summary come from its earliest citation (version order, then source and page)."""
    groups: dict[tuple, list[tuple[ChangeRow, str, str | None]]] = {}
    for r in rows:
        result = classify(r, low, high)
        if result is None:
            continue
        status, will_be = result
        subject = normalise_subject(r.subject)
        if status in ("removed", "deprecated"):
            key = ("gone", subject)
        else:
            key = (status, r.version, subject)
        groups.setdefault(key, []).append((r, status, will_be))

    items = []
    for members in groups.values():
        members.sort(key=lambda m: _citation_key(m[0]))
        citations = [m[0] for m in members]
        statuses = {m[1] for m in members}
        status = "removed" if "removed" in statuses else members[0][1]
        will_be = None
        if status == "deprecated":
            will_be = next((m[2] for m in members if m[2]), None)
        first = citations[0]
        versions = sorted({c.version for c in citations}, key=version_sort_key)
        items.append(Item(status, first.area, first.subject, first.summary, versions, will_be, citations))
    items.sort(key=lambda i: (_STATUS_ORDER[i.status], _area_rank(i.area), version_sort_key(i.versions[0]),
                              normalise_subject(i.subject)))
    return items


def _normalised(text: str) -> str:
    return " ".join(text.split()).casefold()


def _entries(rows: list[PlatformRow]) -> dict[tuple[str, str, str], tuple[str, str]]:
    """Entries keyed by (category, product name, product version), the names compared ignoring case and spacing,
    each with the (category, 'name version') shown for it (from the first row, in sorted order)."""
    entries: dict[tuple[str, str, str], tuple[str, str]] = {}
    for r in sorted(rows, key=lambda r: (r.category, r.product_name, r.product_version)):
        key = (r.category, _normalised(r.product_name), _normalised(r.product_version))
        shown = " ".join(f"{r.product_name} {r.product_version}".split())
        entries.setdefault(key, (r.category, shown))
    return entries


def _group(entries: list[tuple[str, str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for category, shown in sorted(entries):
        out.setdefault(category, []).append(shown)
    return out


def _as_of_note(rows: list[PlatformRow]) -> str | None:
    notes = []
    for source in sorted({r.source for r in rows}):
        parts = source.replace("\\", "/").split("/")
        if len(parts) < 4:
            continue
        folder_version, doc_type = parts[1], parts[2]
        covered = covered_versions(folder_version, doc_type)
        if len(covered) > 1:
            notes.append(f"{folder_version} platform list as of the last update of the {folder_version} line "
                         f"({covered[-1]})")
    return "; ".join(dict.fromkeys(notes)) or None


def platform_diff(low_rows: list[PlatformRow], high_rows: list[PlatformRow]) -> PlatformDiff:
    """Platform support removed and added between two releases, ignoring edition and differences of case or
    spacing in the names. Entries read 'product_name product_version', grouped by category and sorted."""
    low, high = _entries(low_rows), _entries(high_rows)
    notes = [n for n in (_as_of_note(low_rows), _as_of_note(high_rows)) if n]
    dropped = [shown for key, shown in low.items() if key not in high]
    added = [shown for key, shown in high.items() if key not in low]
    return PlatformDiff(_group(dropped), _group(added), bool(low_rows), bool(high_rows), "; ".join(notes) or None)
