"""Live check: the users and sessions tables and signing in against the local Docker PostgreSQL.

Uses its own tables (it_auth_users, it_auth_sessions); Ollama is not used. Needs `docker compose up -d`.
Run with: pytest -m integration
"""

import os
import threading
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from rag.auth.manage import UserAdmin, WrongCurrentPassword
from rag.auth.passwords import hash_password
from rag.auth.sessions import Authenticator, TemporaryPasswordExpired, token_hash
from rag.auth.store import InvalidUser, LastAdmin, UserExists, UserStore

pytestmark = pytest.mark.integration

LOCAL_DB = "postgresql://rag:rag_local_dev@127.0.0.1:5433/rag"
PREFIX = "it_auth_"
PASSWORD = "correct horse battery"
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def store():
    url = os.environ.get("DATABASE_URL", LOCAL_DB)

    def drop():
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {PREFIX}sessions")
            conn.execute(f"DROP TABLE IF EXISTS {PREFIX}users")

    drop()
    users = UserStore(url, prefix=PREFIX)
    users.create_tables()
    users.create_tables()  # idempotent
    yield users
    drop()


def test_users_are_stored_with_a_hash_and_unique_names(store):
    user = store.add_user(" Asha.Rao ", "Asha  Rao", "admin", hash_password(PASSWORD))
    assert (user.username, user.display_name, user.role, user.active) == ("asha.rao", "Asha Rao", "admin", True)
    assert store.get_user("ASHA.RAO") == user
    assert store.get_user("nobody") is None
    with pytest.raises(UserExists):
        store.add_user("asha.rao", "Another", "user", hash_password(PASSWORD))
    with pytest.raises(InvalidUser):
        store.add_user("asha", "Asha", "owner", hash_password(PASSWORD))


def test_the_database_refuses_a_role_outside_the_list(store):
    with psycopg.connect(store.database_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(f"INSERT INTO {PREFIX}users (username, display_name, role, password_hash) "
                     "VALUES ('x1', 'X', 'owner', 'h')")


def test_sessions_end_on_expiry_sign_out_disable_and_user_deletion(store):
    user = store.add_user("asha", "Asha", "user", hash_password(PASSWORD))
    auth = Authenticator(store, session_hours=8, now=lambda: NOW)
    signed_in, token = auth.sign_in("asha", PASSWORD)
    assert signed_in == user
    with psycopg.connect(store.database_url) as conn:
        stored = conn.execute(f"SELECT token_hash, expires_at, last_used_at FROM {PREFIX}sessions").fetchall()
        last_login = conn.execute(f"SELECT last_login_at FROM {PREFIX}users").fetchone()[0]
    assert stored == [(token_hash(token), NOW + timedelta(hours=8), NOW)]  # the token itself is never stored
    assert last_login == NOW

    later = NOW + timedelta(hours=1)
    assert store.session_user(token_hash(token), later) == user
    with psycopg.connect(store.database_url) as conn:
        assert conn.execute(f"SELECT last_used_at FROM {PREFIX}sessions").fetchone()[0] == later
    assert store.session_user(token_hash(token), NOW + timedelta(hours=8)) is None  # expired
    assert store.delete_expired_sessions(NOW + timedelta(hours=8)) == 1

    _, token = auth.sign_in("asha", PASSWORD)
    assert store.set_active(user.id, False)
    assert store.session_user(token_hash(token), NOW) is None
    assert auth.sign_in("asha", PASSWORD) is None
    with psycopg.connect(store.database_url) as conn:
        assert conn.execute(f"SELECT count(*) FROM {PREFIX}sessions").fetchone()[0] == 0  # disabling removed them
    assert store.set_active(999, True) is False

    store.set_active(user.id, True)
    _, token = auth.sign_in("asha", PASSWORD)
    auth.sign_out(token)
    assert store.session_user(token_hash(token), NOW) is None

    _, token = auth.sign_in("asha", PASSWORD)
    with psycopg.connect(store.database_url) as conn:
        conn.execute(f"DELETE FROM {PREFIX}users WHERE id = %s", (user.id,))
        assert conn.execute(f"SELECT count(*) FROM {PREFIX}sessions").fetchone()[0] == 0  # cascade


def test_listing_and_changing_users(store):
    lead = store.add_user("lead", "Team Lead", "admin", hash_password(PASSWORD))
    asha = store.add_user("asha", "Asha", "user", hash_password(PASSWORD))
    store.add_user("old", "Old Account", "user", hash_password(PASSWORD))
    store.update_user(store.get_user("old").id, active=False)
    assert [u.username for u in store.list_users()] == ["asha", "lead", "old"]  # active first, then by name
    assert all(u.created_at is not None for u in store.list_users())
    assert store.get_user_by_id(asha.id) == asha and store.get_user_by_id(999) is None

    changed = store.update_user(asha.id, display_name="  Asha   Rao ", role="admin")
    assert (changed.display_name, changed.role) == ("Asha Rao", "admin")
    assert store.update_user(999, role="user") is None
    with pytest.raises(InvalidUser):
        store.update_user(asha.id, role="owner")
    assert store.get_user_by_id(lead.id).role == "admin"


def test_the_last_active_administrator_cannot_be_demoted_or_disabled(store):
    lead = store.add_user("lead", "Team Lead", "admin", hash_password(PASSWORD))
    asha = store.add_user("asha", "Asha", "user", hash_password(PASSWORD))
    for change in ({"role": "user"}, {"active": False}):
        with pytest.raises(LastAdmin):
            store.update_user(lead.id, **change)
        after = store.get_user_by_id(lead.id)
        assert (after.role, after.active) == ("admin", True)  # rolled back
    assert store.update_user(asha.id, active=False).active is False  # ordinary users are not affected
    store.update_user(asha.id, role="admin", active=True)
    assert store.update_user(lead.id, role="user").role == "user"  # fine once another admin exists


def test_a_change_with_no_administrator_at_all_is_still_allowed(store):
    asha = store.add_user("asha", "Asha", "user", hash_password(PASSWORD))
    assert store.update_user(asha.id, active=False).active is False


def test_two_administrators_demoting_each_other_at_once_leave_one(store):
    a = store.add_user("admin-a", "A", "admin", hash_password(PASSWORD))
    b = store.add_user("admin-b", "B", "admin", hash_password(PASSWORD))
    for _ in range(5):  # a race: try it several times
        store.update_user(a.id, role="admin")
        store.update_user(b.id, role="admin")
        barrier = threading.Barrier(2)
        outcomes = []

        def demote(user_id):
            barrier.wait()
            try:
                store.update_user(user_id, role="user")
                outcomes.append("ok")
            except LastAdmin:
                outcomes.append("refused")

        threads = [threading.Thread(target=demote, args=(user_id,)) for user_id in (a.id, b.id)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        assert sorted(outcomes) == ["ok", "refused"]
        assert sum(u.role == "admin" and u.active for u in store.list_users()) == 1


def test_replacing_a_password_ends_the_sessions_except_the_one_kept(store):
    user = store.add_user("asha", "Asha", "user", hash_password(PASSWORD))
    auth = Authenticator(store, session_hours=8, now=lambda: NOW)
    _, here = auth.sign_in("asha", PASSWORD)
    _, elsewhere = auth.sign_in("asha", PASSWORD)
    assert store.replace_password(user.id, hash_password("a new password 1"), keep_session=token_hash(here))
    assert store.session_user(token_hash(here), NOW) is not None
    assert store.session_user(token_hash(elsewhere), NOW) is None
    assert auth.sign_in("asha", PASSWORD) is None and auth.sign_in("asha", "a new password 1") is not None

    assert store.replace_password(user.id, hash_password("a new password 2"))  # an administrator: none kept
    with psycopg.connect(store.database_url) as conn:
        assert conn.execute(f"SELECT count(*) FROM {PREFIX}sessions").fetchone()[0] == 0
    assert store.replace_password(999, hash_password("a new password 3")) is False


def test_a_temporary_password_from_creation_to_the_users_own(store):
    clock = [NOW]
    auth = Authenticator(store, session_hours=8, now=lambda: clock[0])
    manager = UserAdmin(store, now=lambda: clock[0])
    lead = store.add_user("lead", "Team Lead", "admin", hash_password(PASSWORD))
    user, first = manager.add("asha", "Asha", "user")
    assert user.temporary_password_expires_at == NOW + timedelta(days=3)
    with psycopg.connect(store.database_url) as conn:
        row = conn.execute(f"SELECT u::text FROM {PREFIX}users u WHERE id = %s", (user.id,)).fetchone()[0]
    assert first not in row and "$argon2id$" in row

    _, second = manager.reset_password(lead, user.id)
    assert auth.sign_in("asha", first) is None
    signed_in, token = auth.sign_in("asha", second)
    assert signed_in.must_change_password and auth.user_for(token).must_change_password
    clock[0] = NOW + timedelta(days=3)
    assert auth.user_for(token) is None
    with pytest.raises(TemporaryPasswordExpired):
        auth.sign_in("asha", second)

    _, third = manager.reset_password(lead, user.id)
    signed_in, token = auth.sign_in("asha", third)
    manager.change_own_password(signed_in, third, "asha's own password", token)
    assert auth.user_for(token).must_change_password is False
    assert auth.sign_in("asha", third) is None
    clock[0] += timedelta(days=30)
    assert auth.sign_in("asha", "asha's own password") is not None
    with pytest.raises(WrongCurrentPassword):  # checked against a password that was replaced meanwhile
        manager.change_own_password(signed_in, third, "a late change 123", None)
    stale = store.get_user("asha").password_hash
    store.set_password_hash(user.id, "$argon2id$late-rehash", signed_in.password_hash)
    assert store.get_user("asha").password_hash == stale


def test_a_users_table_from_before_temporary_passwords_is_upgraded(store):
    store.add_user("asha", "Asha", "user", hash_password(PASSWORD))
    with psycopg.connect(store.database_url) as conn:
        conn.execute(f"ALTER TABLE {PREFIX}users DROP COLUMN temporary_password_expires_at")
    store.create_tables()
    assert store.get_user("asha").must_change_password is False
    assert Authenticator(store, now=lambda: NOW).sign_in("asha", PASSWORD) is not None
