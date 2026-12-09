"""Extract the change list and platform support from release notes with Claude, in page batches, and store it.

Mirrors pipeline.ingest(): a release note of the comparison product (DEFAULT_COMPARISON_PRODUCT) is (re)extracted
when it is new, its file changed or the extraction fingerprint (model + EXTRACTION_VERSION) changed; rows of notes no
longer on disk are deleted. Only ever started by a person (script or admin endpoint), never by uploads or ingestion,
and by one process at a time (callers hold ChangeStore.try_preparation_lock()).

A file's error is always one of the fixed, client-safe sentences below: the exception itself goes to the server log
only, since its message may hold API error bodies, host names or paths.
"""

import logging
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from rag.claude import ClaudeIncomplete, JsonReply
from rag.comparison.model import (
    AREAS,
    CS_DOC_TYPE,
    DEFAULT_COMPARISON_PRODUCT,
    KINDS,
    PLATFORM_CATEGORIES,
    ChangeRow,
    PlatformRow,
    covered_versions,
    version_for_update,
)
from rag.comparison.store import ChangeStore
from rag.dms.tags import version_sort_key
from rag.ingestion.loaders import file_metadata, iter_files, load_file
from rag.providers import model_errors, run_stopping_errors, timeout_errors, unavailable_errors

logger = logging.getLogger(__name__)

DOC_TYPES = ("release-notes", CS_DOC_TYPE)
BATCH_PAGES = 12
BATCH_OVERLAP = 1
MAX_QUOTE_CHARS = 300
MIN_QUOTE_CHARS = 20  # after folding (see fold_text); a shorter quote checks too little

# US dollars per million tokens (input, output), for the estimate shown before a run and the cost of a run.
# Unknown models are priced like the dearest one, so figures err high.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0)}
_FALLBACK_PRICE = max(PRICES.values())

# A file's error, shown to clients (the API's open endpoints and the script) as written.
NO_TEXT = "The file has no text to extract (a scanned PDF?)."
UNREADABLE = "The file could not be read; see the server log."
CUT_OFF = "Claude's answer was cut off, even for a single page; see the server log."
DECLINED = "Claude declined to extract this file."
TOO_SLOW = "Claude took too long to answer; see the server log."
KEY_REJECTED = "Claude rejected the API key (not valid, or not permitted); see the server log."
MODEL_FAILED = "The model service failed; see the server log."
UNAVAILABLE = "Claude or the database could not be reached."
FAILED = "Extraction failed; see the server log."
NOT_ATTEMPTED = "Not attempted: the run stopped after {source} failed ({reason})."
# When ChangeStore.try_preparation_lock() finds the lock taken.
PREPARATION_RUNNING_ELSEWHERE = "A preparation is already running (another process)."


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
        "category": {"type": "string", "enum": list(PLATFORM_CATEGORIES)},
        "product_name": _TEXT,
        "product_version": _TEXT,
        "edition": _TEXT,
        "page": {"type": "integer"},
    })},
})

_AREA_LIST = "\n".join(f"- {area}" for area in AREAS)
_CATEGORY_LIST = ", ".join(f'"{category}"' for category in PLATFORM_CATEGORIES)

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
- quote: a verbatim extract from that page, copied exactly as written (at least a full phrase of 20 characters, at \
most 300 characters) that supports the summary. Never paraphrase, shorten with "..." or join text from two pages.
- update: for Content Server release notes, the update the section names, e.g. a heading "Changes – 16.2.7" \
gives "16.2.7" and "Changes – 20.3" gives "20.3"; otherwise "".
- deprecated_in, removed_in: for deprecation and discontinuation notices, the versions the notice names, e.g. \
"deprecated as of 24.1, discontinued with 25.2" gives "24.1" and "25.2"; otherwise "".

"platforms": one entry per supported item in a support matrix (supported platforms, operating systems, databases, \
application and web servers, Java, browsers, mobile, Office, SAP, Kubernetes, virtualization and so on).
- category: exactly one of {_CATEGORY_LIST}; use "other" when none fits.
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
    error: str | None  # one of the fixed sentences above, never an exception's text
    input_tokens: int = 0  # Claude usage for this file, over all its batches (retries and failed calls included)
    output_tokens: int = 0


def _release_notes(documents_dir: Path) -> list[tuple[Path, dict]]:
    """(path, file_metadata) of every release note of the comparison product in the documents folder."""
    found = []
    for path in iter_files(documents_dir):
        meta = file_metadata(path, documents_dir)
        if meta["doc_type"] in DOC_TYPES and meta["product"] == DEFAULT_COMPARISON_PRODUCT:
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


def select_files(files: list[PendingFile], only: Iterable[str] = (), limit: int | None = None) -> list[PendingFile]:
    """The files to run: with `only`, those whose source contains one of them (a whole source path or part of one,
    either slash); with `limit`, the first `limit` of those (files are in version order)."""
    wanted = [text.replace("\\", "/") for text in only if text]
    if wanted:
        files = [f for f in files if any(text in f.source.replace("\\", "/") for text in wanted)]
    return files if limit is None else files[:max(limit, 0)]


def _chars(path: Path, documents_dir: Path) -> int:
    try:
        return sum(len(text) for _, text in _pages(path, documents_dir))
    except Exception as error:  # an unreadable file is reported when it is prepared; here it only costs nothing
        logger.warning("Could not read %s to estimate its size: %s", path, error)
        return 0


def stale_sources(documents_dir: Path, store: ChangeStore) -> list[str]:
    """Prepared sources that are no longer release notes (of the comparison product) on disk."""
    on_disk = {meta["source"] for _, meta in _release_notes(documents_dir)}
    return sorted(set(store.prepared_files()) - on_disk)


# Tokens per character of release-note text, from the first real run (24.4 notes, 128,309 characters, Claude
# Opus 5.5, 2026-12-01: 64,954 input and 30,980 output tokens, $0.88). Input is about twice the text: every
# 12-page batch resends the instructions and the schema, plus its overlap page. Output is about as long as the
# text: each change is written out with its quote. Rounded up, so the estimate errs high.
INPUT_TOKENS_PER_CHAR = 0.51
OUTPUT_TOKENS_PER_CHAR = 0.25


def estimate_cost(chars: int, model: str) -> float:
    """Estimated US dollars to extract this many characters (see INPUT_TOKENS_PER_CHAR)."""
    return usage_cost(chars * INPUT_TOKENS_PER_CHAR, chars * OUTPUT_TOKENS_PER_CHAR, model)


def usage_cost(input_tokens: float, output_tokens: float, model: str) -> float:
    """US dollars for this many tokens of `model`."""
    input_price, output_price = PRICES.get(model, _FALLBACK_PRICE)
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


_CHAR_FOLDS = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",  # curly single quotes, prime
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',  # curly double quotes, double prime
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-",  # hyphens, dashes
    "\u2212": "-",  # minus sign
    "\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",  # ligatures
    "\u00a0": " ", "\u2007": " ", "\u2009": " ", "\u200a": " ", "\u202f": " ",  # no-break, figure, thin spaces
})
_SOFT_HYPHEN = re.compile(r"\u00ad\s*")  # with the line break that may follow it
_LINE_END_HYPHEN = re.compile(r"-[ \t]*\r?\n\s*")
_HYPHENATED_WORD = re.compile(r"-[ \t]*\r?\n\s*(?=[a-z])")  # a lowercase letter after the break


def fold_text(text: str, join_hyphenation: bool = True) -> str:
    """Text reduced for the quote check, so typography the model doesn't copy exactly still matches: curly quotes
    straight, dashes and non-breaking hyphens as "-", ligatures as letters, special spaces as spaces, soft hyphens
    gone, a word hyphenated at a line end ("-" + line break + lowercase) joined, whitespace collapsed, casefolded.
    With join_hyphenation False every hyphen at a line end keeps its hyphen and loses the break instead
    ("Content-" + break + "Server" → "content-server"); the quote check tries both forms of a page."""
    text = _SOFT_HYPHEN.sub("", text.translate(_CHAR_FOLDS))
    if join_hyphenation:
        text = _HYPHENATED_WORD.sub("", text)
    else:
        text = _LINE_END_HYPHEN.sub("-", text)
    return _collapse(text).casefold()


def _quote_on_page(folded_quote: str, page_variants: tuple[str, str]) -> bool:
    return any(folded_quote in variant for variant in page_variants)


def _text(row: dict, key: str) -> str:
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def _page(row: dict, pages: dict[int, object]) -> int | None:
    page = row.get("page")
    if isinstance(page, int) and not isinstance(page, bool) and page in pages:
        return page
    return None


def parse_batch(data: dict, file: PendingFile, pages: dict[int, str],
                known_versions: set[str]) -> tuple[list[ChangeRow], list[PlatformRow], int]:
    """Claude's answer for one batch as validated rows, and how many rows were dropped.

    A change row is dropped when its page isn't one of `pages`, its quote is empty, longer than MAX_QUOTE_CHARS,
    shorter than MIN_QUOTE_CHARS once folded or (both folded with fold_text) not on that page, its kind or area is
    unknown, or its subject is empty. In a Content Server note that covers several versions, a row's version comes
    from its update label and the row is dropped when that gives no version the note covers; a note covering one
    version gives every row that version. Versions in deprecated_in / removed_in that aren't in `known_versions`
    become None. A platform row is dropped when its page isn't one of `pages`, it names no product or its category
    isn't one of PLATFORM_CATEGORIES; in a Content Server note it is repeated for every version the note covers."""
    folded_pages = {number: (fold_text(text), fold_text(text, join_hyphenation=False))
                    for number, text in pages.items()}
    changes: list[ChangeRow] = []
    platforms: list[PlatformRow] = []
    dropped = 0
    for row in data.get("changes") or []:
        change = _change(row, file, folded_pages, known_versions) if isinstance(row, dict) else None
        if change is None:
            dropped += 1
        else:
            changes.append(change)
    for row in data.get("platforms") or []:
        page = _page(row, pages) if isinstance(row, dict) else None
        product_name = _text(row, "product_name") if page is not None else ""
        category = _text(row, "category") if page is not None else ""
        if not product_name or category not in PLATFORM_CATEGORIES:
            dropped += 1
            continue
        for version in covered_versions(file.version, file.doc_type):
            platforms.append(PlatformRow(
                source=file.source, product=file.product, version=version, category=category,
                product_name=product_name, product_version=_text(row, "product_version"),
                edition=_text(row, "edition"), page=page))
    return changes, platforms, dropped


def _change(row: dict, file: PendingFile, folded_pages: dict[int, tuple[str, str]],
            known_versions: set[str]) -> ChangeRow | None:
    page = _page(row, folded_pages)
    quote = _collapse(_text(row, "quote"))
    kind, area, subject = _text(row, "kind"), _text(row, "area"), _text(row, "subject")
    if page is None or not quote or len(quote) > MAX_QUOTE_CHARS:
        return None
    folded_quote = fold_text(quote)
    if len(folded_quote) < MIN_QUOTE_CHARS or not _quote_on_page(folded_quote, folded_pages[page]):
        return None
    if kind not in KINDS or area not in AREAS or not subject:
        return None
    version: str | None = file.version
    if file.doc_type == CS_DOC_TYPE:
        covered = covered_versions(file.version, file.doc_type)
        if len(covered) == 1:
            version = covered[0]
        else:
            version = version_for_update(_text(row, "update"))
            if version not in covered:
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


@dataclass
class _Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, input_tokens: int, output_tokens: int) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens


def _extract_pages(extractor: Extractor, file: PendingFile, batch: list[tuple[int, str]],
                   usage: _Usage) -> list[tuple[dict, list[tuple[int, str]]]]:
    """Claude's answers for a batch, with the pages each covers. An answer cut off at the output limit is retried
    as two halves of the batch (each split again if needed, down to single pages); a single page cut off fails."""
    try:
        reply = extractor.extract(SYSTEM_PROMPT, _user_message(file, batch), SCHEMA)
    except ClaudeIncomplete as error:
        usage.add(error.input_tokens, error.output_tokens)
        if error.reason != "max_tokens" or len(batch) < 2:
            raise
        logger.warning("Claude's answer for pages %s-%s of %s was cut off; retrying them in two halves",
                       batch[0][0], batch[-1][0], file.source)
        half = len(batch) // 2
        return (_extract_pages(extractor, file, batch[:half], usage)
                + _extract_pages(extractor, file, batch[half:], usage))
    usage.add(reply.input_tokens, reply.output_tokens)
    return [(reply.data, batch)]


class _NoText(Exception):
    pass


def _failure(error: Exception) -> tuple[str, bool]:
    """(client-safe message, whether the run should stop) for an error while extracting or storing a file. The run
    stops on errors that would repeat for every file: Claude or the database unreachable, the API key rejected."""
    if isinstance(error, ClaudeIncomplete):
        return {"max_tokens": CUT_OFF, "refusal": DECLINED}.get(error.reason, MODEL_FAILED), False
    if isinstance(error, run_stopping_errors()):
        return KEY_REJECTED, True
    if isinstance(error, timeout_errors()):  # before unavailable_errors(): to the SDK a timeout is a connection error
        return TOO_SLOW, False
    if isinstance(error, unavailable_errors()):
        return UNAVAILABLE, True
    if isinstance(error, model_errors()):
        return MODEL_FAILED, False
    return FAILED, False


def prepare_file(file: PendingFile, documents_dir: Path, store: ChangeStore, extractor: Extractor,
                 extracted_with: str, known_versions: set[str]) -> FileResult:
    """Extract one release note and replace its stored rows. Any failure (e.g. Claude cutting a single page off)
    keeps the previous rows and is returned as `error`, a fixed client-safe sentence."""
    return _prepare_file(file, documents_dir, store, extractor, extracted_with, known_versions)[0]


def _prepare_file(file: PendingFile, documents_dir: Path, store: ChangeStore, extractor: Extractor,
                  extracted_with: str, known_versions: set[str]) -> tuple[FileResult, bool]:
    """prepare_file(), and whether the run should stop (see _failure)."""
    usage = _Usage()

    def failed(message: str) -> FileResult:
        return FileResult(source=file.source, changes=0, platforms=0, dropped=0, error=message,
                          input_tokens=usage.input_tokens, output_tokens=usage.output_tokens)

    try:  # reading the file: a failure is this file's only
        file_hash = file_metadata(file.path, documents_dir)["file_hash"]
        pages = _pages(file.path, documents_dir)
        if not pages:
            raise _NoText
    except _NoText:
        return failed(NO_TEXT), False
    except Exception:
        logger.exception("Reading %s for extraction failed", file.source)
        return failed(UNREADABLE), False
    try:
        changes: list[ChangeRow] = []
        platforms: list[PlatformRow] = []
        dropped = 0
        for batch in page_batches(pages):
            for data, covered in _extract_pages(extractor, file, batch, usage):
                batch_changes, batch_platforms, batch_dropped = parse_batch(data, file, dict(covered),
                                                                            known_versions)
                changes += batch_changes
                platforms += batch_platforms
                dropped += batch_dropped
        changes = list(dict.fromkeys(changes))  # the overlap page is read twice
        platforms = list(dict.fromkeys(platforms))
        store.replace_file(file.source, file_hash, extracted_with, changes, platforms)
    except Exception as error:
        logger.exception("Extracting changes from %s failed", file.source)
        message, stop = _failure(error)
        return failed(message), stop
    return FileResult(source=file.source, changes=len(changes), platforms=len(platforms), dropped=dropped,
                      error=None, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens), False


def prepare(documents_dir: Path, store: ChangeStore, extractor: Extractor, extracted_with: str,
            known_versions: set[str], progress: Callable[[int, int], None] | None = None,
            sources: Collection[str] | None = None) -> list[FileResult]:
    """Extract every pending release note (in version order; with `sources`, only those of them), then delete the
    rows of notes no longer on disk. `progress(done, total)` is called before the first file and after each one.
    When a file fails in a way that would repeat for every file (Claude or the database unreachable, the API key
    rejected), the remaining files are reported as not attempted, without calling Claude, and nothing is deleted."""
    files = pending_files(documents_dir, store, extracted_with)
    if sources is not None:
        files = [f for f in files if f.source in sources]
    results: list[FileResult] = []
    stopped: str | None = None
    if progress:
        progress(0, len(files))
    for done, file in enumerate(files, start=1):
        if stopped is not None:
            results.append(FileResult(source=file.source, changes=0, platforms=0, dropped=0, error=stopped))
        else:
            result, stop = _prepare_file(file, documents_dir, store, extractor, extracted_with, known_versions)
            results.append(result)
            if stop:
                stopped = NOT_ATTEMPTED.format(source=file.source, reason=(result.error or "").rstrip("."))
        if progress:
            progress(done, len(files))
    if stopped is None:
        for source in stale_sources(documents_dir, store):
            store.delete_file(source)
    return results
