"""User management over HTTP (/users for administrators, PUT /auth/password for everyone), with the real
Authenticator and rag.auth.manage, and the users table in memory. Requests are made through real sign-ins."""

import logging
import re
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.auth.manage import UserAdmin, WrongCurrentPassword
from rag.auth.passwords import hash_password, verify_password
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


class Clock:
    def __init__(self):
        self.time = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.time


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def app(users, clock):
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
    assert set(listed[0]) == {"id", "username", "display_name", "role", "active", "created_at", "last_login_at",
                              "temporary_password_expires_at"}
    assert "argon2" not in response.text and "password_hash" not in response.text


def test_an_administrator_adds_a_user_and_gets_a_temporary_password_once(admin, users):
    response = admin.post("/users", json={"username": " Ravi.K ", "display_name": "Ravi  Kumar", "role": "user"})
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert (body["user"]["username"], body["user"]["display_name"]) == ("ravi.k", "Ravi Kumar")
    assert body["user"]["temporary_password_expires_at"] == "2026-12-25T09:00:00Z"
    password = body["temporary_password"]
    assert re.fullmatch(r"[a-km-np-zA-HJ-NP-Z2-9]{4}(-[a-km-np-zA-HJ-NP-Z2-9]{4}){2}", password)
    stored = users.get_user("ravi.k")
    assert stored.password_hash.startswith("$argon2id$") and password not in repr(vars(stored))
    assert password not in admin.get("/users").text  # never given again


@pytest.mark.parametrize("body, status, message", [
    ({"username": "asha", "display_name": "Other Asha", "role": "user"},
     409, "already exists"),
    ({"username": "nu", "display_name": "N U", "role": "user"},
     422, "3 to 64 characters"),
    ({"username": "newbie", "display_name": "   ", "role": "user"},
     422, "display name"),
])
def test_adding_a_user_says_what_to_fix(admin, users, body, status, message):
    before = len(users.users)
    response = admin.post("/users", json=body)
    assert response.status_code == status and message in response.json()["detail"]
    assert len(users.users) == before


@pytest.mark.parametrize("body", [
    {"username": "newbie", "display_name": "New", "role": "owner"},
    {"username": "newbie", "display_name": "New", "role": "user", "x": 1},
    {"username": "newbie", "display_name": "New"},
    {"username": "newbie", "display_name": "New", "role": "user", "password": "chosen by the admin"},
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
    assert admin.post("/users/999/temporary-password").status_code == 404


# --- passwords ---------------------------------------------------------------------------------

def add_ravi(admin) -> str:
    return admin.post("/users", json={"username": "ravi", "display_name": "Ravi", "role": "user"}
                      ).json()["temporary_password"]


def login(app, username, password):
    return TestClient(app, base_url="https://testserver").post(
        "/auth/login", json={"username": username, "password": password})


def test_with_a_temporary_password_only_choosing_a_new_one_is_possible(admin, app):
    temporary = add_ravi(admin)
    ravi = browser(app, "ravi", temporary)
    assert ravi.get("/auth/me").json()["must_change_password"] is True
    for method, path in [("GET", "/documents"), ("GET", "/tags"), ("POST", "/chat"), ("GET", "/users"),
                         ("GET", "/docs"), ("GET", "/openapi.json"), ("GET", "/no-such-path"), ("DELETE", "/auth/me")]:
        response = ravi.request(method, path)
        assert (response.status_code, response.json()) == (403, {"detail": "Choose a new password first."}), path

    for new, message in [(temporary, "must be different"), ("short", "at least 12")]:
        refused = ravi.put("/auth/password", json={"current_password": temporary, "new_password": new})
        assert refused.status_code == 422 and message in refused.json()["detail"]
        assert ravi.get("/tags").status_code == 403
    assert ravi.put("/auth/password", json={"current_password": "not it", "new_password": NEW_PASSWORD}
                    ).status_code == 400

    assert ravi.put("/auth/password", json={"current_password": temporary, "new_password": NEW_PASSWORD}
                    ).status_code == 204
    me = ravi.get("/auth/me")  # still signed in, now without the limit
    assert me.status_code == 200 and me.json()["must_change_password"] is False
    assert ravi.get("/users").json() == {"detail": "Only an administrator can do this."}  # an ordinary user again
    assert not signs_in(app, "ravi", temporary)
    assert signs_in(app, "ravi", NEW_PASSWORD)
    listed = next(u for u in admin.get("/users").json()["users"] if u["username"] == "ravi")
    assert listed["temporary_password_expires_at"] is None


def test_an_administrator_with_a_temporary_password_is_limited_too(admin, app):
    admin.patch("/users/2", json={"role": "admin"})
    temporary = admin.post("/users/2/temporary-password").json()["temporary_password"]
    asha = browser(app, "asha", temporary)
    assert asha.get("/users").status_code == 403
    assert asha.post("/users/1/temporary-password").status_code == 403


def test_health_gives_no_details_with_a_temporary_password(admin, app, monkeypatch):
    monkeypatch.setattr(api, "check_services", lambda *args, **kwargs: ["secret address 10.1.2.3"])
    ravi = browser(app, "ravi", add_ravi(admin))
    assert ravi.get("/health").json() == {"status": "unavailable"}
    assert ravi.post("/auth/logout").status_code == 204
    assert ravi.get("/auth/me").status_code == 401


def test_a_temporary_password_expires_after_three_days(admin, app, clock):
    temporary = add_ravi(admin)
    clock.time += timedelta(days=3) - timedelta(seconds=1)
    ravi = browser(app, "ravi", temporary)
    clock.time += timedelta(seconds=1)
    response = login(app, "ravi", temporary)
    assert response.status_code == 401 and "set-cookie" not in response.headers
    assert response.json() == {"detail": "This temporary password has expired. Ask an administrator for a new one."}
    # A wrong password learns nothing about it, and a session begun just before can't go on with it.
    assert login(app, "ravi", "wrong password").json() == {"detail": "Wrong username or password."}
    assert ravi.put("/auth/password", json={"current_password": temporary, "new_password": NEW_PASSWORD}
                    ).status_code == 401
    assert not signs_in(app, "ravi", NEW_PASSWORD)


def test_a_chosen_password_does_not_expire(admin, app, clock):
    temporary = add_ravi(admin)
    browser(app, "ravi", temporary).put(
        "/auth/password", json={"current_password": temporary, "new_password": NEW_PASSWORD})
    clock.time += timedelta(days=400)
    assert signs_in(app, "ravi", NEW_PASSWORD)


def test_a_reset_ends_the_old_password_and_the_sessions_at_once(admin, reader, app):
    response = admin.post("/users/2/temporary-password")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert reader.get("/auth/me").status_code == 401
    assert not signs_in(app, "asha", USER_PASSWORD)
    assert signs_in(app, "asha", response.json()["temporary_password"])
    assert admin.get("/auth/me").status_code == 200  # the administrator's own session is untouched


def test_a_second_reset_ends_the_first_temporary_password(admin, app, clock):
    first = admin.post("/users/2/temporary-password").json()["temporary_password"]
    clock.time += timedelta(days=2)
    admin = browser(app, "lead", ADMIN_PASSWORD)  # their 8-hour session is long over
    asha = browser(app, "asha", first)
    second = admin.post("/users/2/temporary-password").json()
    assert second["temporary_password"] != first
    assert second["user"]["temporary_password_expires_at"] == "2026-12-27T09:00:00Z"  # a fresh three days
    assert asha.put("/auth/password", json={"current_password": first, "new_password": NEW_PASSWORD}
                    ).status_code == 401  # its session ended too
    assert not signs_in(app, "asha", first)
    assert signs_in(app, "asha", second["temporary_password"])


def test_a_reset_wins_over_a_change_made_at_the_same_moment(users):
    """The user's change was checked against the old password; the reset lands before it is stored."""
    manager = UserAdmin(users)
    before = users.get_user("asha")
    _, temporary = manager.reset_password(users.get_user("lead"), before.id)
    with pytest.raises(WrongCurrentPassword):
        manager.change_own_password(before, USER_PASSWORD, NEW_PASSWORD, None)
    assert verify_password(users.get_user("asha").password_hash, temporary)


def test_an_administrator_does_not_reset_their_own_password(admin, app):
    response = admin.post("/users/1/temporary-password")
    assert response.status_code == 409 and "Change password" in response.json()["detail"]
    assert signs_in(app, "lead", ADMIN_PASSWORD)


def test_the_old_way_to_set_a_password_is_gone(admin, app):
    assert admin.put("/users/2/password", json={"password": NEW_PASSWORD}).status_code in (404, 405)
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
                     reader.post("/users/1/temporary-password")):
        assert response.status_code == 403
        assert response.json() == {"detail": "Only an administrator can do this."}
    assert users.users == before


def test_the_database_down_is_503_without_details(admin, users):
    users.fail_on["list_users"] = psycopg.OperationalError("password=hunter2 host=10.1.2.3")
    response = admin.get("/users")
    assert response.status_code == 503
    assert "hunter2" not in response.text and "10.1.2.3" not in response.text


def test_passwords_never_reach_the_log(admin, reader, app, caplog):
    caplog.set_level(logging.DEBUG)
    first = add_ravi(admin)
    login(app, "ravi", first)
    second = admin.post("/users/3/temporary-password").json()["temporary_password"]
    browser(app, "ravi", second).put("/auth/password", json={"current_password": second, "new_password": NEW_PASSWORD})
    assert "lead added user ravi (user)" in caplog.text and "lead reset the password of ravi" in caplog.text
    for secret in (first, second, NEW_PASSWORD, USER_PASSWORD, ADMIN_PASSWORD):
        assert secret not in caplog.text
