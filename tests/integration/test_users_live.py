"""Live check: the users and sessions tables and signing in against the local Docker PostgreSQL.

Uses its own tables (it_auth_users, it_auth_sessions); Ollama is not used. Needs `docker compose up -d`.
Run with: pytest -m integration
"""

import os
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from rag.auth.passwords import hash_password
from rag.auth.sessions import Authenticator, token_hash
from rag.auth.store import InvalidUser, UserExists, UserStore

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
