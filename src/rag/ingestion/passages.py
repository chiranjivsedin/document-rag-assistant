"""Where an ingestion run stores its passages: one run at a time per table, and each document all or nothing.

The vector store library commits passages one by one, so a run that stopped half-way left a document with some of its
passages, which the next run took for complete. Here a document's old passages are replaced by its new ones in a single
transaction. The table is the one rag.providers creates; searching still goes through the vector store.
"""

import json
import logging
import uuid
import zlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Protocol

import psycopg
from langchain_core.documents import Document
from psycopg import sql

from rag import database

logger = logging.getLogger(__name__)

# The high half of the advisory lock key; the low half is a checksum of the table's name, so runs that fill different
# tables don't wait for each other.
_INGEST_LOCK_CLASS = 0x52414749  # "RAGI"


class IngestionRunning(RuntimeError):
    """Another run, possibly in another process, is indexing into the same table. The message is safe to show."""

    def __init__(self):
        super().__init__("Another indexing run is already in progress (for example scripts/ingest.py). "
                         "Try again when it has finished.")


class PassagesRejected(ValueError):
    """The database refused this document's passages because of what they contain; other documents aren't affected."""


class PassageStore(Protocol):
    def replace(self, source: str, passages: Sequence[Document], vectors: Sequence[Sequence[float]]) -> None:
        """Store these as the document's only passages, or change nothing. Raises PassagesRejected."""

    def delete(self, source: str) -> None: ...


class PgPassageStore:
    """Use through open_passage_store(). Everything is written on the connection that holds the lock, so a run that
    lost its lock with that connection can't write any more."""

    def __init__(self, conn: psycopg.Connection, table: str, metadata_columns: Sequence[str]):
        self._conn = conn
        self._columns = list(metadata_columns)
        names = ["langchain_id", "content", "embedding", *self._columns, "langchain_metadata"]
        self._delete = sql.SQL("DELETE FROM {} WHERE source = %s").format(sql.Identifier(table))
        self._insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, names)),
            sql.SQL(", ").join([sql.Placeholder()] * len(names)))

    def replace(self, source: str, passages: Sequence[Document], vectors: Sequence[Sequence[float]]) -> None:
        rows = [self._row(passage, vector) for passage, vector in zip(passages, vectors, strict=True)]
        try:
            with self._conn.transaction():
                self._conn.execute(self._delete, (source,))
                with self._conn.cursor() as cursor:
                    cursor.executemany(self._insert, rows)
        except (psycopg.DataError, psycopg.IntegrityError, UnicodeEncodeError) as error:
            raise PassagesRejected(f"The passages of {source} can't be stored: {error}") from error

    def delete(self, source: str) -> None:
        self._conn.execute(self._delete, (source,))

    def _row(self, passage: Document, vector: Sequence[float]) -> tuple:
        extra = {key: value for key, value in passage.metadata.items() if key not in self._columns}
        return (uuid.uuid4(), passage.page_content, "[" + ",".join(repr(float(x)) for x in vector) + "]",
                *(passage.metadata.get(column) for column in self._columns), json.dumps(extra))


@contextmanager
def open_passage_store(database_url: str, table: str, metadata_columns: Sequence[str]) -> Iterator[PgPassageStore]:
    """The passage store of `table`, held by one run at a time across processes (a PostgreSQL session lock, which
    ends with the connection, so a crashed run never leaves it behind). Raises IngestionRunning."""
    key = (_INGEST_LOCK_CLASS << 32) | zlib.crc32(table.encode("utf-8"))
    conn = database.connect(database_url)
    try:
        conn.autocommit = True
        if not conn.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]:
            raise IngestionRunning()
        try:
            yield PgPassageStore(conn, table, metadata_columns)
        finally:
            try:  # at once, so a run that follows directly isn't refused
                conn.execute("SELECT pg_advisory_unlock(%s)", (key,))
            except psycopg.Error as error:
                logger.warning("Couldn't release the ingestion lock; it ends with the connection", exc_info=error)
    finally:
        conn.close()
