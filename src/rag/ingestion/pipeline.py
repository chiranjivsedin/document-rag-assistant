"""Ingestion pipeline: load -> chunk -> embed -> store, skipping files that haven't changed.

Works with any embedding model (LangChain's Embeddings interface) and any PassageStore. One file's problem never stops
the others, and a file's earlier passages are only ever replaced by complete new ones.
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path

from langchain_core.embeddings import Embeddings

from rag.config import Settings
from rag.ingestion.chunking import split_documents
from rag.ingestion.loaders import FolderScan, file_metadata, load_file, scan_folder
from rag.ingestion.passages import PassagesRejected, PassageStore

logger = logging.getLogger(__name__)

# Bump when a change to loading or chunking should rebuild every file's chunks: the next ingest run then
# re-processes every file once. Version 2: pages chunked as one text, section headings, no running headers.
# Version 3: table rows such as "24.4 Windows Desktop" are no longer taken for section headings.
# Version 4: table-of-contents pages are not chunked; "Chapter N" + title lines are chapter headings.
CHUNKING_VERSION = 4

# Why a file failed. Shown to administrators; the error itself goes to the server's log.
UNREADABLE = "The file couldn't be read. It may be damaged, password-protected or open in another program."
NOT_EMBEDDED = "The embedding model couldn't process this file's text."
NOT_STORED = "This file's passages couldn't be stored in the database."
EARLIER_KEPT = " Its earlier passages are still searchable."


def index_fingerprint(settings: Settings) -> str:
    """What each chunk stores in its `embedding_model` column: the embedding model plus how the text was cut
    (CHUNKING_VERSION, CHUNK_SIZE, CHUNK_OVERLAP), e.g. "nomic-embed-text;chunks=v2/1000/150".

    A file whose chunks hold another value is re-processed, so changing the model, the chunk settings or the
    chunking code re-indexes everything on the next run. (The column keeps its name, so existing tables work.)
    CHUNK_CONTEXT adds "/context" only when on, so an index built without it keeps its fingerprint.
    """
    context = "/context" if settings.chunk_context else ""
    return (f"{settings.embedding_model};chunks=v{CHUNKING_VERSION}/{settings.chunk_size}/{settings.chunk_overlap}"
            f"{context}")


@dataclass
class IngestReport:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    no_text: list[str] = field(default_factory=list)  # any earlier passages are kept
    failed: dict[str, str] = field(default_factory=dict)  # source -> reason; any earlier passages are kept
    kept: list[str] = field(default_factory=list)  # file not found, but its passages kept: see _prune()
    chunks_stored: int = 0


def ingest(
    documents_dir: Path,
    store: PassageStore,
    indexed: dict[str, tuple[str, str]],
    settings: Settings,
    embeddings: Embeddings,
) -> IngestReport:
    """Bring the store in line with documents_dir.

    `indexed` maps each already-stored source to its (file_hash, embedding_model column). A file is
    re-processed when its content or its index_fingerprint() changed; files no longer on disk are removed (_prune()).

    A file that can't be read, embedded or stored is reported in `failed` and the run goes on. The run itself
    stops, raising the error, only when the documents folder, the embedding model or the database is unavailable.
    """
    report = IngestReport()
    fingerprint = index_fingerprint(settings)
    scan = scan_folder(documents_dir)

    for path in scan.files:
        source = path.relative_to(documents_dir).as_posix()
        previous = indexed.get(source)

        def failed(reason: str, error: Exception) -> None:
            logger.error("Couldn't index %s", source, exc_info=error)
            report.failed[source] = reason + (EARLIER_KEPT if previous else "")

        try:
            if previous == (file_metadata(path, documents_dir)["file_hash"], fingerprint):
                report.unchanged.append(source)
                continue
            chunks = split_documents(load_file(path, documents_dir), settings.chunk_size, settings.chunk_overlap,
                                     settings.chunk_context)
        except Exception as error:  # PDF libraries raise all kinds of errors on a damaged file
            failed(UNREADABLE, error)
            continue
        if not chunks:
            report.no_text.append(source)
            continue
        for chunk in chunks:
            chunk.metadata["embedding_model"] = fingerprint

        try:
            vectors = embeddings.embed_documents([chunk.page_content for chunk in chunks])
            if len(vectors) != len(chunks):
                raise ValueError(f"The embedding model returned {len(vectors)} vectors for {len(chunks)} passages")
        except Exception as error:
            _check_model_works(embeddings, error)
            failed(NOT_EMBEDDED, error)
            continue

        if not path.exists():  # deleted while it was being embedded: don't bring its passages back
            failed(UNREADABLE, FileNotFoundError(path))
            continue
        try:
            store.replace(source, chunks, vectors)
        except PassagesRejected as error:
            failed(NOT_STORED, error)
            continue
        report.chunks_stored += len(chunks)
        (report.updated if previous else report.added).append(source)

    _prune(scan, documents_dir, store, indexed, report)
    return report


def _check_model_works(embeddings: Embeddings, error: Exception) -> None:
    """After a file failed to embed: raise if a few plain words fail too, since every other file would then fail the
    same way. This tells an outage from one file's problem without knowing any provider's errors."""
    try:
        embeddings.embed_query("Is the embedding model working?")
    except Exception as outage:
        raise outage from error


def _prune(scan: FolderScan, documents_dir: Path, store: PassageStore, indexed: dict[str, tuple[str, str]],
           report: IngestReport) -> None:
    """Remove the passages of files that are certainly gone, and report the others that weren't found as `kept`.

    Nothing is removed after an incomplete scan. After a complete one, a file counts as gone only if its folder still
    has other documents: a missing or empty folder is more likely a wrong DOCUMENTS_DIR or a disk that isn't connected
    than a deletion. (Deleting a document on the Documents screen removes its passages itself.) Files the scan
    refused, such as links, are always removed.
    """
    on_disk = {path.relative_to(documents_dir).as_posix() for path in scan.files}
    folders = {_folder(source) for source in on_disk}
    for source in sorted(indexed.keys() - on_disk):
        if not scan.unreadable and (scan.is_refused(source) or _folder(source) in folders):
            store.delete(source)
            report.removed.append(source)
        else:
            report.kept.append(source)
    if report.kept:
        logger.warning("Kept the passages of %d file(s) that weren't found: their folders are missing, empty or "
                       "couldn't be read", len(report.kept))


def _folder(source: str) -> str:
    return source.rpartition("/")[0]
