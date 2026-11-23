"""Live check: the comparison change store against the local Docker PostgreSQL (own tables it_cmp_*).

Needs `docker compose up -d`. Run with: pytest -m integration
"""

import os

import psycopg
import pytest

from rag.comparison.model import ChangeRow, PlatformRow
from rag.comparison.store import ChangeStore

pytestmark = pytest.mark.integration

LOCAL_DB = "postgresql://rag:rag_local_dev@127.0.0.1:5433/rag"
PREFIX = "it_cmp_"
TABLES = ("release_changes", "platform_support", "prepared_files")


@pytest.fixture
def db_url():
    url = os.environ.get("DATABASE_URL", LOCAL_DB)

    def drop():
        with psycopg.connect(url, autocommit=True) as conn:
            for table in TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {PREFIX}{table}")

    drop()
    yield url
    drop()


@pytest.fixture
def store(db_url):
    s = ChangeStore(db_url, prefix=PREFIX)
    s.create_tables()
    return s


def change(source="documentum/23.4/release-notes/a.pdf", version="23.4", subject="Thing", kind="new", **kw):
    values = dict(source=source, product="documentum", version=version, kind=kind, component="Core",
                  area="Search", subject=subject, summary="Summary", page=3, quote="Quote",
                  deprecated_in=None, removed_in=None)
    values.update(kw)
    return ChangeRow(**values)


def platform(source="documentum/23.4/release-notes/a.pdf", version="23.4", **kw):
    values = dict(source=source, product="documentum", version=version, category="Database",
                  product_name="PostgreSQL", product_version="16", edition="", page=7)
    values.update(kw)
    return PlatformRow(**values)


def test_replace_file_swaps_rows_atomically(store):
    src = "documentum/23.4/release-notes/a.pdf"
    old = [change(subject="Old")]
    store.replace_file(src, "h1", "m1", old, [platform()])
    assert store.changes("documentum") == old
    new = [change(subject="New", deprecated_in="24.2", removed_in="25.1", kind="deprecated"),
           change(subject="Other")]
    store.replace_file(src, "h2", "m2", new, [])
    assert sorted(store.changes("documentum"), key=lambda r: r.subject) == sorted(new, key=lambda r: r.subject)
    assert store.platforms("documentum", "23.4") == []
    assert store.prepared_files() == {src: ("h2", "m2")}


def test_prepared_files_includes_files_without_rows(store):
    store.replace_file("documentum/23.4/release-notes/empty.pdf", "h", "m", [], [])
    assert store.prepared_files() == {"documentum/23.4/release-notes/empty.pdf": ("h", "m")}


def test_a_prepared_file_without_rows_still_counts_as_prepared(store):
    # A note that was prepared but listed no changes is prepared, not "not prepared yet".
    store.replace_file("documentum/23.4/release-notes/empty.pdf", "h", "m", [], [])
    store.replace_file("documentum/16.2/cs-release-notes/cs.pdf", "h", "m", [], [])  # covers 16.2 to 16.7
    store.replace_file("other/1.0/release-notes/c.pdf", "h", "m", [], [])
    store.replace_file("documentum/24.2/release-notes/b.pdf", "h", "m",
                       [change(source="documentum/24.2/release-notes/b.pdf", version="24.2")], [])
    assert store.prepared_versions("documentum") == {"16.2", "16.4", "16.6", "16.7", "23.4", "24.2"}
    assert store.prepared_versions("other") == {"1.0"}
    assert store.prepared_versions("nothing") == set()


def test_delete_file_removes_everything(store):
    src = "documentum/23.4/release-notes/a.pdf"
    other = "documentum/24.2/release-notes/b.pdf"
    store.replace_file(src, "h", "m", [change()], [platform()])
    store.replace_file(other, "h", "m", [change(source=other, version="24.2")], [])
    store.delete_file(src)
    assert store.prepared_files() == {other: ("h", "m")}
    assert store.platforms("documentum", "23.4") == []
    assert [r.version for r in store.changes("documentum")] == ["24.2"]


def test_changes_and_platforms_by_product_and_version(store):
    a = "documentum/23.4/release-notes/a.pdf"
    b = "documentum/24.2/release-notes/b.pdf"
    c = "other/1.0/release-notes/c.pdf"
    p1, p2 = platform(source=a), platform(source=b, version="24.2", product_name="Oracle")
    store.replace_file(a, "h", "m", [change(source=a)], [p1])
    store.replace_file(b, "h", "m", [change(source=b, version="24.2")], [p2])
    store.replace_file(c, "h", "m", [change(source=c, version="1.0", product="other")], [])
    assert {r.version for r in store.changes("documentum")} == {"23.4", "24.2"}
    assert store.platforms("documentum", "24.2") == [p2]
    assert store.platforms("documentum", "23.4") == [p1]
    assert store.prepared_versions("documentum") == {"23.4", "24.2"}
    assert store.prepared_versions("other") == {"1.0"}


def test_create_tables_is_idempotent(store):
    src = "documentum/23.4/release-notes/a.pdf"
    store.replace_file(src, "h", "m", [change()], [])
    store.create_tables()
    assert store.changes("documentum") == [change()]


def test_failed_replace_keeps_previous_rows_and_other_sources(store):
    src = "documentum/23.4/release-notes/a.pdf"
    other = "documentum/24.2/release-notes/b.pdf"
    old_change, old_platform = change(source=src), platform(source=src)
    other_change = change(source=other, version="24.2")
    store.replace_file(src, "h1", "m1", [old_change], [old_platform])
    store.replace_file(other, "ho", "mo", [other_change], [])
    bad = change(source=src, subject="Bad", page=None)
    with pytest.raises(psycopg.Error):
        store.replace_file(src, "h2", "m2", [change(source=src, subject="Fine"), bad], [])
    assert sorted(store.changes("documentum"), key=lambda r: r.version) == [old_change, other_change]
    assert store.platforms("documentum", "23.4") == [old_platform]
    assert store.prepared_files() == {src: ("h1", "m1"), other: ("ho", "mo")}
    store.replace_file(src, "h3", "m3", [], [])
    assert store.changes("documentum") == [other_change]
    assert store.prepared_files()[other] == ("ho", "mo")


def test_one_preparation_lock_at_a_time_across_sessions(store, db_url):
    first = store.try_preparation_lock()
    assert first is not None
    other_process = ChangeStore(db_url, prefix=PREFIX)  # its own connection, like a second process
    assert other_process.try_preparation_lock() is None
    assert ChangeStore(db_url, prefix="it_cmp_other_").try_preparation_lock().release() is None  # other tables
    first.release()
    first.release()  # releasing twice is harmless
    with other_process.try_preparation_lock() as second:
        assert second is not None
        assert store.try_preparation_lock() is None
    again = store.try_preparation_lock()
    assert again is not None
    again.release()
