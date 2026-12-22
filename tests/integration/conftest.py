"""Shared for the live API tests: every API request needs a signed-in user, so these tests sign in as a test user kept
in tables of their own (it_signin_users, it_signin_sessions), never in the real users table."""

import os

import psycopg
import pytest
from fastapi.testclient import TestClient

from rag.auth.passwords import hash_password
from rag.auth.sessions import Authenticator
from rag.auth.store import UserStore

LOCAL_DB = "postgresql://rag:rag_local_dev@127.0.0.1:5433/rag"
PREFIX = "it_signin_"
USERNAME, PASSWORD = "live-tester", "integration test password"


@pytest.fixture(scope="session")
def live_auth():
    url = os.environ.get("DATABASE_URL", LOCAL_DB)

    def drop():
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {PREFIX}sessions")
            conn.execute(f"DROP TABLE IF EXISTS {PREFIX}users")

    drop()
    users = UserStore(url, prefix=PREFIX)
    users.create_tables()
    users.add_user(USERNAME, "Live Tester", "admin", hash_password(PASSWORD))
    yield Authenticator(users)
    drop()


@pytest.fixture(scope="session")
def signed_in(live_auth):
    """signed_in(create_app(..., auth=live_auth), **TestClient options): a client signed in as the test user. https:
    the session cookie is Secure, and a client only sends a Secure cookie over HTTPS."""
    def sign_in(app, **options) -> TestClient:
        client = TestClient(app, base_url="https://testserver", **options)
        response = client.post("/auth/login", json={"username": USERNAME, "password": PASSWORD})
        assert response.status_code == 200, response.text
        return client

    return sign_in
