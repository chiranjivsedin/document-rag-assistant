"""User management over HTTP (/users for administrators, PUT /auth/password for everyone), with the real
Authenticator and rag.auth.manage, and the users table in memory. Requests are made through real sign-ins."""

import logging
from datetime import datetime, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.auth.passwords import hash_password
from rag.auth.sessions import Authenticator
from rag.auth.store import LastAdmin
from rag.config import get_settings

SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag"})
ADMIN_PASSWORD = "admin password one"
USER_PASSWORD = "reader password two"
NEW_PASSWORD = "a brand new password"


@pytest.fixture
def users(fake_users):
    fake_users.add_user("lead", "Team Lead", "admin", hash_password(ADMIN_PASSWORD))   # id 1
    fake_users.add_user("asha", "Asha Rao", "user", hash_password(USER_PASSWORD))      # id 2
    return fake_users


@pytest.fixture
def app(users):
    clock = lambda: datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)  # noqa: E731
    return api.create_app(SETTINGS, auth=Authenticator(users, session_hours=8, now=clock))


def browser(app, username, password) -> TestClient:
    """A separate signed-in browser (its own cookie jar)."""
    client = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    response = client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return client


@pytest.fixture
def admin(app):
    return browser(app, "lead", ADMIN_PASSWORD)


@pytest.fixture
def reader(app):
    return browser(app, "asha", USER_PASSWORD)


def signs_in(app, username, password) -> bool:
    client = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    return client.post("/auth/login", json={"username": username, "password": password}).status_code == 200


# --- listing and adding ------------------------------------------------------------------------

def test_an_administrator_lists_users_without_any_password_data(admin):
    response = admin.get("/users")
    assert response.status_code == 200
    listed = response.json()["users"]
    assert [(u["username"], u["display_name"], u["role"], u["active"]) for u in listed] == [
        ("asha", "Asha Rao", "user", True), ("lead", "Team Lead", "admin", True)]
    assert set(listed[0]) == {"id", "username", "display_name", "role", "active", "created_at", "last_login_at"}
    assert "argon2" not in response.text and "password" not in response.text


def test_an_administrator_adds_a_user_who_can_then_sign_in(admin, app, users):
    response = admin.post("/users", json={"username": " Ravi.K ", "display_name": "Ravi  Kumar", "role": "user",
                                          "password": "ravi's first password"})
    assert response.status_code == 201
    assert response.json()["username"] == "ravi.k" and response.json()["display_name"] == "Ravi Kumar"
    assert "password" not in response.text
    assert users.get_user("ravi.k").password_hash.startswith("$argon2id$")
    assert signs_in(app, "ravi.k", "ravi's first password")


@pytest.mark.parametrize("body, status, message", [
    ({"username": "asha", "display_name": "Other Asha", "role": "user", "password": "long enough password"},
     409, "already exists"),
    ({"username": "nu", "display_name": "N U", "role": "user", "password": "long enough password"},
     422, "3 to 64 characters"),
    ({"username": "newbie", "display_name": "New", "role": "user", "password": "short"}, 422, "at least 12"),
    ({"username": "newbie-user1", "display_name": "New", "role": "user", "password": "Newbie-User1"},
     422, "can't be the username"),
    ({"username": "newbie", "display_name": "   ", "role": "user", "password": "long enough password"},
     422, "display name"),
])
def test_adding_a_user_says_what_to_fix(admin, users, body, status, message):
    before = len(users.users)
    response = admin.post("/users", json=body)
    assert response.status_code == status and message in response.json()["detail"]
    assert len(users.users) == before
    assert body["password"] not in response.text


@pytest.mark.parametrize("body", [
    {"username": "newbie", "display_name": "New", "role": "owner", "password": "long enough password"},
    {"username": "newbie", "display_name": "New", "role": "user", "password": "long enough password", "x": 1},
    {"username": "newbie", "display_name": "New", "role": "user"},
])
def test_a_malformed_new_user_is_422(admin, body):
    assert admin.post("/users", json=body).status_code == 422


# --- changing users ----------------------------------------------------------------------------

def test_an_administrator_renames_and_promotes_a_user(admin, app):
    response = admin.patch("/users/2", json={"display_name": "Asha R.", "role": "admin"})
    assert response.status_code == 200
    assert (response.json()["display_name"], response.json()["role"]) == ("Asha R.", "admin")
    asha = browser(app, "asha", USER_PASSWORD)
    assert asha.get("/users").status_code == 200  # the new role counts at once


def test_a_role_taken_away_counts_from_the_next_request(admin, app):
    admin.patch("/users/2", json={"role": "admin"})
    asha = browser(app, "asha", USER_PASSWORD)
    assert asha.get("/users").status_code == 200
    admin.patch("/users/2", json={"role": "user"})
    assert asha.get("/users").status_code == 403  # same session, role read again on every request


def test_disabling_a_user_ends_their_session_at_once_and_enabling_lets_them_back(admin, reader, app):
    assert reader.get("/auth/me").status_code == 200
    response = admin.patch("/users/2", json={"active": False})
    assert response.status_code == 200 and response.json()["active"] is False
    assert reader.get("/auth/me").status_code == 401
    assert not signs_in(app, "asha", USER_PASSWORD)
    admin.patch("/users/2", json={"active": True})
    assert signs_in(app, "asha", USER_PASSWORD)


@pytest.mark.parametrize("body", [{"role": "user"}, {"active": False}, {"role": "user", "active": True}])
def test_an_administrator_cannot_demote_or_disable_themselves(admin, users, body):
    response = admin.patch("/users/1", json=body)
    assert response.status_code == 409 and "your own" in response.json()["detail"]
    assert users.users[1].role == "admin" and users.users[1].active
    assert admin.get("/users").status_code == 200  # still signed in, still an administrator


def test_an_administrator_can_rename_themselves(admin):
    assert admin.patch("/users/1", json={"display_name": "The Lead", "role": "admin"}).status_code == 200


def test_the_last_administrator_is_kept(admin, users):
    users.fail_on["update_user"] = LastAdmin()  # e.g. another admin was demoted at the same moment
    response = admin.patch("/users/2", json={"active": False})
    assert response.status_code == 409
    assert response.json() == {"detail": "At least one active administrator must remain."}


@pytest.mark.parametrize("body", [{}, {"username": "other"}, {"role": "owner"}, {"active": "maybe"}])
def test_a_malformed_change_is_422(admin, body):
    assert admin.patch("/users/2", json=body).status_code == 422


def test_unknown_users_are_404(admin):
    assert admin.patch("/users/999", json={"active": False}).status_code == 404
    assert admin.put("/users/999/password", json={"password": NEW_PASSWORD}).status_code == 404


# --- passwords ---------------------------------------------------------------------------------

def test_an_administrator_sets_a_new_password_and_the_users_sessions_end(admin, reader, app):
    response = admin.put("/users/2/password", json={"password": NEW_PASSWORD})
    assert response.status_code == 204
    assert reader.get("/auth/me").status_code == 401
    assert not signs_in(app, "asha", USER_PASSWORD)
    assert signs_in(app, "asha", NEW_PASSWORD)
    assert admin.get("/auth/me").status_code == 200  # the administrator's own session is untouched


def test_a_weak_password_set_by_an_administrator_is_refused(admin, app):
    response = admin.put("/users/2/password", json={"password": "asha"})
    assert response.status_code == 422
    assert signs_in(app, "asha", USER_PASSWORD)


def test_a_user_changes_their_own_password_and_their_other_sessions_end(app, reader):
    other_browser = browser(app, "asha", USER_PASSWORD)
    response = reader.put("/auth/password", json={"current_password": USER_PASSWORD, "new_password": NEW_PASSWORD})
    assert response.status_code == 204
    assert reader.get("/auth/me").status_code == 200  # this browser stays signed in
    assert other_browser.get("/auth/me").status_code == 401
    assert not signs_in(app, "asha", USER_PASSWORD)
    assert signs_in(app, "asha", NEW_PASSWORD)


@pytest.mark.parametrize("current, new, status, message", [
    ("wrong current password", NEW_PASSWORD, 400, "current password is wrong"),
    (USER_PASSWORD, USER_PASSWORD, 422, "must be different"),
    (USER_PASSWORD, "short", 422, "at least 12"),
])
def test_changing_your_own_password_says_what_is_wrong(app, reader, current, new, status, message):
    response = reader.put("/auth/password", json={"current_password": current, "new_password": new})
    assert response.status_code == status and message in response.json()["detail"]
    assert signs_in(app, "asha", USER_PASSWORD)
    assert reader.get("/auth/me").status_code == 200


def test_changing_a_password_needs_a_session(app):
    client = TestClient(app, base_url="https://testserver")
    body = {"current_password": USER_PASSWORD, "new_password": NEW_PASSWORD}
    assert client.put("/auth/password", json=body).status_code == 401


# --- who may, failures, logs -------------------------------------------------------------------

def test_an_ordinary_user_cannot_manage_users(reader, users):
    before = dict(users.users)
    for response in (reader.get("/users"), reader.post("/users", json={"username": "x"}),
                     reader.patch("/users/2", json={"role": "admin"}),
                     reader.put("/users/1/password", json={"password": NEW_PASSWORD})):
        assert response.status_code == 403
        assert response.json() == {"detail": "Only an administrator can do this."}
    assert users.users == before


def test_the_database_down_is_503_without_details(admin, users):
    users.fail_on["list_users"] = psycopg.OperationalError("password=hunter2 host=10.1.2.3")
    response = admin.get("/users")
    assert response.status_code == 503
    assert "hunter2" not in response.text and "10.1.2.3" not in response.text


def test_passwords_never_reach_the_log(admin, reader, caplog):
    caplog.set_level(logging.DEBUG)
    admin.post("/users", json={"username": "ravi", "display_name": "Ravi", "role": "user",
                               "password": "ravi's first password"})
    admin.put("/users/2/password", json={"password": NEW_PASSWORD})
    admin.patch("/users/3", json={"role": "admin"})
    assert "lead added user ravi (user)" in caplog.text
    for secret in ("ravi's first password", NEW_PASSWORD, USER_PASSWORD, ADMIN_PASSWORD):
        assert secret not in caplog.text
