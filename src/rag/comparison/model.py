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

# The categories a platform support row may have (an enum in the extraction schema).
PLATFORM_CATEGORIES: tuple[str, ...] = (
    "operating system",
    "database",
    "application server",
    "web server",
    "Java",
    "browser",
    "mobile",
    "Microsoft Office",
    "SAP",
    "Salesforce",
    "Kubernetes",
    "virtualization",
    "file format",
    "other",
)

# Bump when the extraction prompt or schema changes so files are re-extracted.
EXTRACTION_VERSION = 2

CS_DOC_TYPE = "cs-release-notes"

# Release notes are extracted, and a comparison without a product filter compares, for this product only.
DEFAULT_COMPARISON_PRODUCT = "content-management"

# Content Server notes that cover several master versions, by folder version.
_CS_COVERED = {
    "16.2": ["16.2", "16.4", "16.6", "16.7"],
    "20.2": ["20.2", "20.3", "20.4"],
}

# The first version-like token in an update label ("Changes – 16.2.7", "16.2.7 (EP5)", "21.1.0").
_VERSION_TOKEN = re.compile(r"(?<![\d.])(?P<major>\d+)\.(?P<minor>\d+)(?:\.(?P<patch>\d+))?(?![\d])")
# Content Server 16 versions a label may name without an update number.
_CS_16_MINORS = (0, 2, 4, 6, 7)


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
    """A Content Server update label as its master version, from the label's first version-like token:
    16.2.0–16.2.3 → 16.2, 16.2.4–16.2.5 → 16.4, 16.2.6–16.2.9 → 16.6, 16.2.10–16.2.11 → 16.7, 16.0 / 16.0.x → 16.0,
    16.2 (or 16.4, 16.6, 16.7) alone → itself, 20.x / 21.x (with or without a patch) → major.minor. None when the
    label has no such token."""
    match = _VERSION_TOKEN.search(update)
    if match is None:
        return None
    major, minor = int(match["major"]), int(match["minor"])
    patch = int(match["patch"]) if match["patch"] is not None else None
    if major == 16:
        if minor == 2 and patch is not None:
            for last, version in ((3, "16.2"), (5, "16.4"), (9, "16.6"), (11, "16.7")):
                if patch <= last:
                    return version
            return None
        if minor == 0 or (minor in _CS_16_MINORS and patch is None):
            return f"16.{minor}"
        return None
    if major in (20, 21):
        return f"{major}.{minor}"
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
