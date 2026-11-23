"""Extract the change list and platform support from release notes with Claude, in page batches, and store it.

Mirrors pipeline.ingest(): a release note is (re)extracted when it is new, its file changed or the extraction
fingerprint (model + EXTRACTION_VERSION) changed; rows of notes no longer on disk are deleted. Only ever started
by a person (script or admin endpoint), never by uploads or ingestion.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from rag.claude import JsonReply
from rag.comparison.model import (
    AREAS,
    CS_DOC_TYPE,
    KINDS,
    ChangeRow,
    PlatformRow,
    covered_versions,
    version_for_update,
)
from rag.comparison.store import ChangeStore
from rag.dms.tags import version_sort_key
from rag.ingestion.loaders import file_metadata, iter_files, load_file

logger = logging.getLogger(__name__)

DOC_TYPES = ("release-notes", CS_DOC_TYPE)
BATCH_PAGES = 12
BATCH_OVERLAP = 1
MAX_QUOTE_CHARS = 300

# US dollars per million tokens (input, output), for the estimate shown before a run. Unknown models are priced
# like the dearest one, so the estimate errs high.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0)}
_FALLBACK_PRICE = max(PRICES.values())


class Extractor(Protocol):
    def extract(self, system: str, user: str, schema: dict) -> JsonReply: ...


def _object(properties: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


_TEXT = {"type": "string"}

SCHEMA: dict = _object({
    "changes": {"type": "array", "items": _object({
        "kind": {"type": "string", "enum": list(KINDS)},
        "component": _TEXT,
        "area": {"type": "string", "enum": list(AREAS)},
        "subject": _TEXT,
        "summary": _TEXT,
        "page": {"type": "integer"},
        "quote": _TEXT,
        "update": _TEXT,
        "deprecated_in": _TEXT,
        "removed_in": _TEXT,
    })},
    "platforms": {"type": "array", "items": _object({
        "category": _TEXT,
        "product_name": _TEXT,
        "product_version": _TEXT,
        "edition": _TEXT,
        "page": {"type": "integer"},
    })},
})

_AREA_LIST = "\n".join(f"- {area}" for area in AREAS)

SYSTEM_PROMPT = f"""You extract a structured change list from one part of a software release note.

The user message names the release note's version and document type, then gives a range of its pages. Each page \
starts with a marker line "=== page N ===".

Extract only what these pages state; never add knowledge of your own.

"changes": one entry per new feature, changed behaviour, deprecation or discontinuation, from any section of the \
pages (including deprecations listed inside component sections). Do not extract fixed issues, known issues, \
workarounds or documentation errata.
- kind: "new" (a new feature or capability), "changed" (changed behaviour), "deprecated" (still there, but \
announced to be removed) or "discontinued" (removed or no longer supported).
- component: the component heading the change sits under, as written in the notes, or "" if there is none.
- area: exactly one of these areas; use "Other" when none fits:
{_AREA_LIST}
- subject: a short name for the feature, e.g. "Navigation menu".
- summary: one plain-English sentence saying only what the notes say.
- page: the number from the nearest "=== page N ===" marker before the text you quote.
- quote: a verbatim extract from that page, copied exactly as written (at most 300 characters) that supports the \
summary. Never paraphrase, shorten with "..." or join text from two pages.
- update: for Content Server release notes, the update the section names, e.g. a heading "Changes – 16.2.7" \
gives "16.2.7" and "Changes – 20.3" gives "20.3"; otherwise "".
- deprecated_in, removed_in: for deprecation and discontinuation notices, the versions the notice names, e.g. \
"deprecated as of 24.1, discontinued with 25.2" gives "24.1" and "25.2"; otherwise "".

"platforms": one entry per supported item in a support matrix (supported platforms, operating systems, databases, \
application and web servers, Java, browsers, mobile, Office, SAP, Kubernetes, virtualization and so on).
- category: e.g. "operating system", "database", "application server", "web server", "Java", "browser".
- product_name: the canonical product name with its major release, e.g. "Windows Server 2019", "SQL Server 2022", \
"Oracle Database 19c", "PostgreSQL 16", "Tomcat 10.1".
- product_version: a more precise version or patch level the matrix gives, or "".
- edition: editions the matrix names (e.g. "Standard, Enterprise"), never in product_name; or "".
- page: the number from the nearest "=== page N ===" marker before the entry.

Use "" for any text field that does not apply. Return empty lists when the pages state no changes or no support \
matrix entries."""


@dataclass
class PendingFile:
    source: str
    path: Path
    product: str
    version: str
    doc_type: str
    reason: str  # "new" | "changed" | "settings"
    chars: int


@dataclass
class FileResult:
    source: str
    changes: int
    platforms: int
    dropped: int
    error: str | None


def _release_notes(documents_dir: Path) -> list[tuple[Path, dict]]:
    """(path, file_metadata) of every release note in the documents folder."""
    found = []
    for path in iter_files(documents_dir):
        meta = file_metadata(path, documents_dir)
        if meta["doc_type"] in DOC_TYPES:
            found.append((path, meta))
    return found


def pending_files(documents_dir: Path, store: ChangeStore, extracted_with: str) -> list[PendingFile]:
    """Release notes whose stored rows are missing or out of date, in version order."""
    prepared = store.prepared_files()
    pending = []
    for path, meta in _release_notes(documents_dir):
        previous = prepared.get(meta["source"])
        if previous is None:
            reason = "new"
        elif previous[0] != meta["file_hash"]:
            reason = "changed"
        elif previous[1] != extracted_with:
            reason = "settings"
        else:
            continue
        pending.append(PendingFile(source=meta["source"], path=path, product=meta["product"],
                                   version=meta["version"], doc_type=meta["doc_type"], reason=reason,
                                   chars=_chars(path, documents_dir)))
    return sorted(pending, key=lambda f: (version_sort_key(f.version), f.source))


def _chars(path: Path, documents_dir: Path) -> int:
    try:
        return sum(len(text) for _, text in _pages(path, documents_dir))
    except Exception as error:  # an unreadable file is reported when it is prepared; here it only costs nothing
        logger.warning("Could not read %s to estimate its size: %s", path, error)
        return 0


def stale_sources(documents_dir: Path, store: ChangeStore) -> list[str]:
    """Prepared sources that are no longer release notes on disk."""
    on_disk = {meta["source"] for _, meta in _release_notes(documents_dir)}
    return sorted(set(store.prepared_files()) - on_disk)


def estimate_cost(chars: int, model: str) -> float:
    """Estimated US dollars to extract this many characters: input tokens ≈ chars / 4, output ≈ half the input."""
    input_price, output_price = PRICES.get(model, _FALLBACK_PRICE)
    input_tokens = chars / 4
    output_tokens = 0.5 * input_tokens
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000


def page_batches(pages: list[tuple[int, str]], size: int = BATCH_PAGES,
                 overlap: int = BATCH_OVERLAP) -> list[list[tuple[int, str]]]:
    """Pages in batches of `size`, each starting with the last `overlap` pages of the one before, so a heading at
    a boundary is seen with the text under it."""
    if not 0 <= overlap < size:
        raise ValueError("overlap must be at least 0 and smaller than size")
    batches, start = [], 0
    while start < len(pages):
        batches.append(pages[start:start + size])
        if start + size >= len(pages):
            break
        start += size - overlap
    return batches


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _text(row: dict, key: str) -> str:
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def _page(row: dict, pages: dict[int, str]) -> int | None:
    page = row.get("page")
    if isinstance(page, int) and not isinstance(page, bool) and page in pages:
        return page
    return None


def parse_batch(data: dict, file: PendingFile, pages: dict[int, str],
                known_versions: set[str]) -> tuple[list[ChangeRow], list[PlatformRow], int]:
    """Claude's answer for one batch as validated rows, and how many rows were dropped.

    A change row is dropped when its page isn't one of `pages`, its quote is empty, longer than MAX_QUOTE_CHARS
    or (whitespace collapsed) not on that page, its kind or area is unknown, its subject is empty, or, in a
    Content Server note, its update gives no known version. Versions in deprecated_in / removed_in that aren't in
    `known_versions` become None. A platform row is dropped when its page isn't one of `pages` or it names no
    product; in a Content Server note it is repeated for every version the note covers."""
    collapsed_pages = {number: _collapse(text) for number, text in pages.items()}
    changes: list[ChangeRow] = []
    platforms: list[PlatformRow] = []
    dropped = 0
    for row in data.get("changes") or []:
        change = _change(row, file, collapsed_pages, known_versions) if isinstance(row, dict) else None
        if change is None:
            dropped += 1
        else:
            changes.append(change)
    for row in data.get("platforms") or []:
        page = _page(row, pages) if isinstance(row, dict) else None
        product_name = _text(row, "product_name") if page is not None else ""
        if not product_name:
            dropped += 1
            continue
        for version in covered_versions(file.version, file.doc_type):
            platforms.append(PlatformRow(
                source=file.source, product=file.product, version=version, category=_text(row, "category"),
                product_name=product_name, product_version=_text(row, "product_version"),
                edition=_text(row, "edition"), page=page))
    return changes, platforms, dropped


def _change(row: dict, file: PendingFile, collapsed_pages: dict[int, str],
            known_versions: set[str]) -> ChangeRow | None:
    page = _page(row, collapsed_pages)
    quote = _collapse(_text(row, "quote"))
    kind, area, subject = _text(row, "kind"), _text(row, "area"), _text(row, "subject")
    if page is None or not quote or len(quote) > MAX_QUOTE_CHARS or quote not in collapsed_pages[page]:
        return None
    if kind not in KINDS or area not in AREAS or not subject:
        return None
    version = file.version
    if file.doc_type == CS_DOC_TYPE:
        version = version_for_update(_text(row, "update"))
        if version is None:
            return None

    def known(key: str) -> str | None:
        value = _text(row, key)
        return value if value in known_versions else None

    return ChangeRow(source=file.source, product=file.product, version=version, kind=kind,
                     component=_text(row, "component"), area=area, subject=subject,
                     summary=_text(row, "summary"), page=page, quote=quote,
                     deprecated_in=known("deprecated_in"), removed_in=known("removed_in"))


def _pages(path: Path, documents_dir: Path) -> list[tuple[int, str]]:
    """(page number, text) of a file; a Markdown or text file counts as page 1."""
    return [(doc.metadata.get("page") or 1, doc.page_content) for doc in load_file(path, documents_dir)]


def _user_message(file: PendingFile, batch: list[tuple[int, str]]) -> str:
    label = "Content Server release notes" if file.doc_type == CS_DOC_TYPE else "release notes"
    header = f"Version: {file.version}\nDocument type: {file.doc_type} ({label})\n"
    return header + "".join(f"\n=== page {number} ===\n{text}\n" for number, text in batch)


def prepare_file(file: PendingFile, documents_dir: Path, store: ChangeStore, extractor: Extractor,
                 extracted_with: str, known_versions: set[str]) -> FileResult:
    """Extract one release note and replace its stored rows. Any failure (e.g. Claude cutting one batch off)
    keeps the previous rows and is returned as `error`."""
    try:
        file_hash = file_metadata(file.path, documents_dir)["file_hash"]
        pages = _pages(file.path, documents_dir)
        if not pages:
            raise ValueError("the file has no text to extract (a scanned PDF?)")
        changes: list[ChangeRow] = []
        platforms: list[PlatformRow] = []
        dropped = 0
        for batch in page_batches(pages):
            data = extractor.extract(SYSTEM_PROMPT, _user_message(file, batch), SCHEMA).data
            batch_changes, batch_platforms, batch_dropped = parse_batch(data, file, dict(batch), known_versions)
            changes += batch_changes
            platforms += batch_platforms
            dropped += batch_dropped
        changes = list(dict.fromkeys(changes))  # the overlap page is read twice
        platforms = list(dict.fromkeys(platforms))
        store.replace_file(file.source, file_hash, extracted_with, changes, platforms)
    except Exception as error:
        logger.exception("Extracting changes from %s failed", file.source)
        return FileResult(source=file.source, changes=0, platforms=0, dropped=0,
                          error=f"{type(error).__name__}: {error}")
    return FileResult(source=file.source, changes=len(changes), platforms=len(platforms), dropped=dropped,
                      error=None)


def prepare(documents_dir: Path, store: ChangeStore, extractor: Extractor, extracted_with: str,
            known_versions: set[str], progress: Callable[[int, int], None] | None = None) -> list[FileResult]:
    """Extract every pending release note (in version order), then delete the rows of notes no longer on disk.
    `progress(done, total)` is called before the first file and after each one."""
    files = pending_files(documents_dir, store, extracted_with)
    results = []
    if progress:
        progress(0, len(files))
    for done, file in enumerate(files, start=1):
        results.append(prepare_file(file, documents_dir, store, extractor, extracted_with, known_versions))
        if progress:
            progress(done, len(files))
    for source in stale_sources(documents_dir, store):
        store.delete_file(source)
    return results
