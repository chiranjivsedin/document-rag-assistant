"""PostgreSQL store for the extracted release changes and platform support (raw SQL, like dms/tags.py)."""

import logging
import zlib
from dataclasses import astuple, fields

from psycopg import sql

from rag.comparison.model import ChangeRow, PlatformRow, covered_versions
from rag.database import connect

logger = logging.getLogger(__name__)

_CHANGE_COLUMNS = [f.name for f in fields(ChangeRow)]
_PLATFORM_COLUMNS = [f.name for f in fields(PlatformRow)]

# The high half of the advisory lock key that lets one preparation run at a time across processes (the API and
# scripts/extract_changes.py); the low half is a checksum of the table prefix, so test tables lock separately.
_PREPARE_LOCK_CLASS = 0x52414743  # "RAGC"


class PreparationLock:
    """A held PostgreSQL session advisory lock on its own connection; release() unlocks it and closes the
    connection (closing alone would also release it). Usable as a context manager."""

    def __init__(self, conn, key: int):
        self._conn = conn
        self._key = key

    def release(self) -> None:
        if self._conn is None:
            return
        conn, self._conn = self._conn, None
        try:
            conn.execute("SELECT pg_advisory_unlock(%s)", (self._key,))
        except Exception as error:  # the lock ends with the session anyway
            logger.warning("Couldn't release the preparation lock cleanly", exc_info=error)
        finally:
            conn.close()

    def __enter__(self) -> "PreparationLock":
        return self

    def __exit__(self, *exc) -> None:
        self.release()


class ChangeStore:
    def __init__(self, database_url: str, prefix: str = ""):
        names = [f"{prefix}{name}" for name in ("release_changes", "platform_support", "prepared_files")]
        for name in names:
            if not name.isidentifier():
                raise ValueError(f"table names must be plain names, got {name!r}")
        self._url = database_url
        self._changes, self._platforms, self._files = (sql.Identifier(n) for n in names)
        self._prefix = prefix
        self._lock_key = (_PREPARE_LOCK_CLASS << 32) | zlib.crc32(prefix.encode("utf-8"))

    def try_preparation_lock(self) -> PreparationLock | None:
        """Take the lock that lets one preparation run at a time, across processes, or None when another session
        holds it. The lock lives on a dedicated connection until released."""
        conn = connect(self._url)
        try:
            conn.autocommit = True
            taken = conn.execute("SELECT pg_try_advisory_lock(%s)", (self._lock_key,)).fetchone()[0]
        except BaseException:
            conn.close()
            raise
        if not taken:
            conn.close()
            return None
        return PreparationLock(conn, self._lock_key)

    def create_tables(self) -> None:
        index = lambda table, cols: sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} ({})").format(  # noqa: E731
            sql.Identifier(f"{self._prefix}{table}_{cols.replace(', ', '_')}_idx"),
            sql.Identifier(f"{self._prefix}{table}"), sql.SQL(cols))
        statements = [
            sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                id BIGSERIAL PRIMARY KEY, source TEXT NOT NULL, product TEXT NOT NULL, version TEXT NOT NULL,
                kind TEXT NOT NULL, component TEXT NOT NULL, area TEXT NOT NULL, subject TEXT NOT NULL,
                summary TEXT NOT NULL, page INTEGER NOT NULL, quote TEXT NOT NULL,
                deprecated_in TEXT, removed_in TEXT,
                file_hash TEXT NOT NULL, extracted_with TEXT NOT NULL)""").format(self._changes),
            sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                id BIGSERIAL PRIMARY KEY, source TEXT NOT NULL, product TEXT NOT NULL, version TEXT NOT NULL,
                category TEXT NOT NULL, product_name TEXT NOT NULL, product_version TEXT NOT NULL,
                edition TEXT NOT NULL, page INTEGER NOT NULL,
                file_hash TEXT NOT NULL, extracted_with TEXT NOT NULL)""").format(self._platforms),
            sql.SQL("""CREATE TABLE IF NOT EXISTS {} (
                source TEXT PRIMARY KEY, file_hash TEXT NOT NULL, extracted_with TEXT NOT NULL,
                prepared_at TIMESTAMPTZ NOT NULL DEFAULT now())""").format(self._files),
            index("release_changes", "product, version"), index("release_changes", "source"),
            index("platform_support", "product, version"), index("platform_support", "source"),
        ]
        with connect(self._url) as conn:
            for statement in statements:
                conn.execute(statement)

    def prepared_files(self) -> dict[str, tuple[str, str]]:
        with connect(self._url) as conn:
            rows = conn.execute(
                sql.SQL("SELECT source, file_hash, extracted_with FROM {}").format(self._files)).fetchall()
        return {source: (file_hash, extracted_with) for source, file_hash, extracted_with in rows}

    def replace_file(self, source: str, file_hash: str, extracted_with: str,
                     changes: list[ChangeRow], platforms: list[PlatformRow]) -> None:
        with connect(self._url) as conn:  # one transaction: committed on leaving the block
            self._delete(conn, source)
            conn.execute(
                sql.SQL("INSERT INTO {} (source, file_hash, extracted_with) VALUES (%s, %s, %s)").format(self._files),
                (source, file_hash, extracted_with))
            self._insert(conn, self._changes, _CHANGE_COLUMNS, changes, (file_hash, extracted_with))
            self._insert(conn, self._platforms, _PLATFORM_COLUMNS, platforms, (file_hash, extracted_with))

    def delete_file(self, source: str) -> None:
        with connect(self._url) as conn:
            self._delete(conn, source)

    def changes(self, product: str) -> list[ChangeRow]:
        query = sql.SQL("SELECT {} FROM {} WHERE product = %s ORDER BY id").format(
            sql.SQL(", ").join(map(sql.Identifier, _CHANGE_COLUMNS)), self._changes)
        with connect(self._url) as conn:
            return [ChangeRow(*row) for row in conn.execute(query, (product,)).fetchall()]

    def platforms(self, product: str, version: str) -> list[PlatformRow]:
        query = sql.SQL("SELECT {} FROM {} WHERE product = %s AND version = %s ORDER BY id").format(
            sql.SQL(", ").join(map(sql.Identifier, _PLATFORM_COLUMNS)), self._platforms)
        with connect(self._url) as conn:
            return [PlatformRow(*row) for row in conn.execute(query, (product, version)).fetchall()]

    def prepared_versions(self, product: str) -> set[str]:
        """The product's versions with extracted rows or a prepared file: a note prepared without finding any change
        still counts (its versions come from its path, product/version/doc_type/file, as in covered_versions)."""
        query = sql.SQL(
            "SELECT version FROM {} WHERE product = %s UNION SELECT version FROM {} WHERE product = %s"
        ).format(self._changes, self._platforms)
        with connect(self._url) as conn:
            versions = {row[0] for row in conn.execute(query, (product, product)).fetchall()}
            sources = [row[0] for row in conn.execute(sql.SQL("SELECT source FROM {}").format(self._files))]
        for source in sources:
            folders = source.replace("\\", "/").split("/")
            if len(folders) >= 4 and folders[0] == product:
                versions.update(covered_versions(folders[1], folders[2]))
        return versions

    def _delete(self, conn, source: str) -> None:
        for table in (self._changes, self._platforms, self._files):
            conn.execute(sql.SQL("DELETE FROM {} WHERE source = %s").format(table), (source,))

    @staticmethod
    def _insert(conn, table, columns: list[str], rows: list, extra: tuple) -> None:
        if not rows:
            return
        columns = [*columns, "file_hash", "extracted_with"]
        query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
            table, sql.SQL(", ").join(map(sql.Identifier, columns)), sql.SQL(", ").join([sql.Placeholder()] * len(columns)))
        with conn.cursor() as cur:
            cur.executemany(query, [(*astuple(row), *extra) for row in rows])
