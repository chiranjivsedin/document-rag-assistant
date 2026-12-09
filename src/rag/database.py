"""PostgreSQL helpers (psycopg): connections, the URL form the async vector store needs, and small queries."""

import psycopg
from psycopg import sql


def connect(database_url: str) -> psycopg.Connection:
    """Open a psycopg connection; fails after 10 s instead of hanging on a bad address."""
    return psycopg.connect(plain_database_url(database_url), connect_timeout=10)


def plain_database_url(url: str) -> str:
    """postgresql+asyncpg://… → postgresql://… (psycopg takes no "+driver" suffix)."""
    scheme, sep, rest = _split(url)
    return f"{scheme.split('+')[0]}{sep}{rest}"


def async_database_url(url: str) -> str:
    """postgresql://… → postgresql+asyncpg://… (PGEngine needs an async driver; asyncpg works on Windows)."""
    scheme, sep, rest = _split(url)
    return f"postgresql+asyncpg{sep}{rest}" if scheme in ("postgresql", "postgres") else url


def _split(url: str) -> tuple[str, str, str]:
    scheme, sep, rest = url.partition("://")
    if not sep:
        raise ValueError("DATABASE_URL must look like postgresql://user:password@host:port/database")
    return scheme, sep, rest


def table_exists(database_url: str, table: str) -> bool:
    with connect(database_url) as conn:
        return conn.execute("SELECT to_regclass(%s) IS NOT NULL", (table,)).fetchone()[0]


def vector_dimensions(database_url: str, table: str, column: str = "embedding") -> int | None:
    """The declared size of a pgvector column (pgvector keeps it in the column's type modifier), or None when the
    table or column doesn't exist or has no fixed size."""
    with connect(database_url) as conn:
        row = conn.execute(
            "SELECT atttypmod FROM pg_attribute WHERE attrelid = to_regclass(%s) AND attname = %s AND NOT attisdropped",
            (table, column),
        ).fetchone()
    return row[0] if row and row[0] > 0 else None


def delete_chunks(database_url: str, table: str, source: str) -> int:
    """Remove one source file's chunks; returns how many were removed (0 if none, or no table yet)."""
    if not table_exists(database_url, table):
        return 0
    query = sql.SQL("DELETE FROM {} WHERE source = %s").format(sql.Identifier(table))
    with connect(database_url) as conn:
        return conn.execute(query, (source,)).rowcount


def chunk_counts(database_url: str, table: str, sources: list[str]) -> dict[str, int]:
    """How many chunks each of these source files has (sources without chunks are left out)."""
    if not sources or not table_exists(database_url, table):
        return {}
    query = sql.SQL("SELECT source, count(*) FROM {} WHERE source = ANY(%s) GROUP BY source").format(
        sql.Identifier(table)
    )
    with connect(database_url) as conn:
        return dict(conn.execute(query, (sources,)).fetchall())


def indexed_files(database_url: str, table: str) -> dict[str, tuple[str, str]]:
    """Each indexed source file → (file_hash, embedding_model) of its stored chunks. The embedding_model column
    holds ingestion's index_fingerprint(): the model plus the chunking it used."""
    if not table_exists(database_url, table):
        return {}
    query = sql.SQL("SELECT source, min(file_hash), min(embedding_model) FROM {} GROUP BY source").format(
        sql.Identifier(table)
    )
    with connect(database_url) as conn:
        return {source: (file_hash, model) for source, file_hash, model in conn.execute(query)}


def column_has_value(database_url: str, table: str, column: str, value: str) -> bool:
    """Whether any chunk's `column` (product, version or doc_type) equals `value`, ignoring case (False if no table yet).
    Used before a master-data value is deleted."""
    if not table_exists(database_url, table):
        return False
    query = sql.SQL("SELECT EXISTS (SELECT 1 FROM {} WHERE lower({}) = lower(%s))").format(
        sql.Identifier(table), sql.Identifier(column)
    )
    with connect(database_url) as conn:
        return conn.execute(query, (value,)).fetchone()[0]
