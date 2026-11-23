"""Version comparison: the data rows and the rules that decide what a version range contains (no I/O)."""

import re
from dataclasses import dataclass

from rag.dms.tags import version_sort_key

KINDS = ("new", "changed", "deprecated", "discontinued")

AREAS: tuple[str, ...] = (
    "Smart View & user interface",
    "Document management",
    "Search",
    "Records management & compliance",
    "Workflow & business processes",
    "Archive Center & storage",
    "Microsoft 365 / Office / Teams / Outlook",
    "SAP",
    "Salesforce & other business applications",
    "Content Aviator & AI",
    "Government",
    "Administration & configuration",
    "Security & authentication",
    "REST API & development",
    "Installation, upgrade & deployment",
    "Other",
)

# Bump when the extraction prompt or schema changes so files are re-extracted.
EXTRACTION_VERSION = 1

CS_DOC_TYPE = "cs-release-notes"

# Content Server notes that cover several master versions, by folder version.
_CS_COVERED = {
    "16.2": ["16.2", "16.4", "16.6", "16.7"],
    "20.2": ["20.2", "20.3", "20.4"],
}

_UPDATE_16 = re.compile(r"16\.(?P<minor>\d+)\.(?P<patch>\d+)")
_UPDATE_20_21 = re.compile(r"(20|21)\.\d+")


@dataclass(frozen=True)
class ChangeRow:
    source: str
    product: str
    version: str
    kind: str
    component: str
    area: str
    subject: str
    summary: str
    page: int
    quote: str
    deprecated_in: str | None
    removed_in: str | None


@dataclass(frozen=True)
class PlatformRow:
    source: str
    product: str
    version: str
    category: str
    product_name: str
    product_version: str
    edition: str
    page: int


def version_for_update(update: str) -> str | None:
    """A Content Server update label (16.2.5) as its master version (16.4); None when unknown."""
    update = update.strip()
    match = _UPDATE_16.fullmatch(update)
    if match:
        minor, patch = int(match["minor"]), int(match["patch"])
        if minor == 0:
            return "16.0"
        if minor == 2:
            if patch <= 3:
                return "16.2"
            if patch <= 5:
                return "16.4"
            if patch <= 9:
                return "16.6"
            if patch <= 11:
                return "16.7"
        return None
    if _UPDATE_20_21.fullmatch(update):
        return update
    return None


def covered_versions(folder_version: str, doc_type: str) -> list[str]:
    """The master versions a file covers: Content Server notes may span several, anything else just its own."""
    if doc_type == CS_DOC_TYPE and folder_version in _CS_COVERED:
        return list(_CS_COVERED[folder_version])
    return [folder_version]


def normalise_subject(subject: str) -> str:
    """A subject reduced to compare across versions: lowercase, punctuation as spaces, no leading 'the'."""
    text = re.sub(r"[^a-z0-9]+", " ", subject.lower()).strip()
    if text.startswith("the "):
        text = text[4:]
    return re.sub(r"\s+", " ", text).strip()


def classify(row: ChangeRow, low: str, high: str) -> tuple[str, str | None] | None:
    """Where a row belongs for the range low < v <= high: (status, will_be_removed_in) with status 'removed',
    'deprecated', 'new' or 'changed', or None when it is not part of the range."""

    def in_range(version: str | None) -> bool:
        return (version is not None
                and version_sort_key(low) < version_sort_key(version) <= version_sort_key(high))

    if row.kind in ("new", "changed"):
        return (row.kind, None) if in_range(row.version) else None
    removal = row.removed_in or (row.version if row.kind == "discontinued" else None)
    deprecation = row.deprecated_in or (row.version if row.kind == "deprecated" else None)
    removal_after = removal is not None and version_sort_key(removal) > version_sort_key(high)
    if in_range(removal):
        return ("removed", None)
    if in_range(deprecation):
        return ("deprecated", removal if removal_after else None)
    if removal_after and in_range(row.version):
        return ("deprecated", removal)
    return None


def extraction_fingerprint(model: str) -> str:
    return f"{model};extract=v{EXTRACTION_VERSION}"
