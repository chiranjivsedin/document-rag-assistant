"""Sign-in over HTTP (rag.api.auth) with the real Authenticator and the users table in memory: every endpoint refuses a
request without a session, the /auth endpoints, the cookie's settings, and what happens when the database fails."""

from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.api import auth as api_auth
from rag.auth.passwords import hash_password
from rag.auth.sessions import SESSION_COOKIE, Authenticator
from rag.config import get_settings

REAL_BUILD_AUTH = api.build_auth  # taken before the signed_in fixture replaces it
REAL_SESSION_TOKEN = api_auth.session_token
PASSWORD = "correct horse battery"
SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag"})
SAMPLE_ID = "00000000-0000-0000-0000-000000000001"
SECRET = "password=hunter2 host=10.1.2.3"


@pytest.fixture(autouse=True)
def real_sign_in(monkeypatch):
    """Undo the conftest's signed_in fixture: these tests are about signing in."""
    monkeypatch.setattr(api, "build_auth", REAL_BUILD_AUTH)
    monkeypatch.setattr(api_auth, "session_token", REAL_SESSION_TOKEN)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


@pytest.fixture
def checks(monkeypatch):
    calls = []
    monkeypatch.setattr(api, "check_services", lambda settings, need_chat_model: calls.append(1) or [])
    return calls


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def users(fake_users):
    fake_users.add_user("asha", "Asha Rao", "user", hash_password(PASSWORD))
    return fake_users


def make_client(users, clock, settings=SETTINGS) -> TestClient:
    app = api.create_app(settings, auth=Authenticator(users, session_hours=8, now=clock))
    # https: the session cookie is marked Secure, and a client only sends a Secure cookie over HTTPS.
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


@pytest.fixture
def client(users, clock):
    return make_client(users, clock)


def sign_in(client, username="asha", password=PASSWORD):
    return client.post("/auth/login", json={"username": username, "password": password})


# --- deny by default ---------------------------------------------------------------------------

def flat_routes(routes, prefix=""):
    """Every route with its full path, also those inside included routers (which this FastAPI keeps wrapped)."""
    for route in routes:
        if hasattr(route, "original_router"):  # an included router: walk into it
            yield from flat_routes(route.original_router.routes, prefix + route.include_context.prefix)
        else:
            assert isinstance(getattr(route, "path", None), str), f"don't know how to walk {route!r}"
            yield route, prefix + route.path


def every_route(app):
    """(method, path) of every route the app has, path parameters filled in."""
    for route, path in flat_routes(app.routes):
        for name in ("document_id", "job_id", "key", "value_id", "user_id"):
            path = path.replace("{" + name + "}", SAMPLE_ID)
        assert "{" not in path, f"fill in the parameter of {path}"
        methods = route.methods if isinstance(route, APIRoute) else getattr(route, "methods", None) or {"GET"}
        for method in sorted(methods):
            yield method, path


def test_every_endpoint_refuses_a_request_without_a_session(client):
    tried = []
    for method, path in every_route(client.app):
        if (method, path) in api_auth.PUBLIC:
            continue
        response = client.request(method, path)
        assert response.status_code == 401, (method, path, response.status_code)
        if method != "HEAD":  # a HEAD response never has a body
            assert response.json() == {"detail": "Sign in required."}
        tried.append((method, path))
    # The walk really covered the API, the interactive docs and the schema (a guard against an empty walk).
    assert {("POST", "/chat"), ("GET", "/documents"), ("DELETE", f"/documents/{SAMPLE_ID}"),
            ("POST", "/comparison/prepare"), ("GET", "/docs"), ("GET", "/openapi.json"),
            ("GET", "/auth/me")} <= set(tried)
    assert len(tried) >= 20


def test_only_the_listed_requests_are_public():
    assert api_auth.PUBLIC == {("POST", "/auth/login"), ("POST", "/auth/logout"), ("GET", "/health"),
                               ("HEAD", "/health")}


@pytest.mark.parametrize("cookie", ["never-issued", "", "x" * 500])
def test_an_unknown_session_cookie_is_refused(client, cookie):
    client.cookies.set(SESSION_COOKIE, cookie)
    assert client.get("/documents").status_code == 401
    assert client.post("/chat", json={"question": "Anything?"}).status_code == 401


def test_unknown_paths_need_a_session_too(client):
    assert client.get("/nope").status_code == 401  # no hint about which paths exist


def test_an_upload_without_a_session_is_refused_before_it_is_read(client):
    response = client.post("/documents", files={"file": ("a.pdf", b"x" * 2_000_000)}, data={"product": "acme"})
    assert response.status_code == 401


def test_the_chat_never_runs_without_a_session(client, checks):
    assert client.post("/chat", json={"question": "What is new?"}).status_code == 401
    assert checks == []  # refused before any service check or model call


# --- health ------------------------------------------------------------------------------------

def test_health_signed_out_says_only_ok(client, checks):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}  # no model names, no problem details


def test_health_signed_out_reports_unavailable_without_details(users, clock, monkeypatch):
    monkeypatch.setattr(api, "check_services", lambda settings, need_chat_model: [SECRET])
    response = make_client(users, clock).get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert "hunter2" not in response.text


def test_health_signed_in_gives_the_details(client, checks):
    sign_in(client)
    assert client.get("/health").json() == {
        "status": "ok", "llm_model": SETTINGS.llm_model, "embedding_model": SETTINGS.embedding_model,
        "passages_per_question": 3, "problems": [],
    }


# --- signing in and out ------------------------------------------------------------------------

def test_sign_in_sets_a_protected_session_cookie(client, users):
    response = sign_in(client)
    assert response.status_code == 200
    assert response.json() == {"username": "asha", "display_name": "Asha Rao", "role": "user",
                               "must_change_password": False}
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{SESSION_COOKIE}=")
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/", "Max-Age=28800"):
        assert flag in cookie, flag
    token = client.cookies.get(SESSION_COOKIE)
    assert token and token not in str(users.sessions)  # only its hash is stored
    assert "hash" not in response.text and PASSWORD not in response.text


def test_signed_in_requests_reach_the_endpoints(client):
    sign_in(client)
    assert client.get("/auth/me").json() == {"username": "asha", "display_name": "Asha Rao", "role": "user",
                               "must_change_password": False}
    # The interactive API docs are for administrators: an ordinary user gets 403.
    assert client.get("/openapi.json").status_code == 403
    assert client.get("/docs").status_code == 403


def test_an_administrator_reaches_the_api_docs(users, clock):
    users.add_user("lead", "Team Lead", "admin", hash_password(PASSWORD))
    client = make_client(users, clock)
    sign_in(client, "lead")
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200


@pytest.mark.parametrize("username, password", [("asha", "wrong password!"), ("nobody", PASSWORD),
                                                ("ASHA", "correct horse batter"), ("not valid!", PASSWORD)])
def test_wrong_details_get_one_message_and_no_cookie(client, users, username, password):
    response = sign_in(client, username, password)
    assert response.status_code == 401
    assert response.json() == {"detail": "Wrong username or password."}
    assert "set-cookie" not in response.headers
    assert users.sessions == {}


@pytest.mark.parametrize("body", [{}, {"username": "asha"}, {"username": "", "password": "x"},
                                  {"username": "asha", "password": PASSWORD, "role": "admin"}])
def test_a_malformed_sign_in_is_422(client, body):
    assert client.post("/auth/login", json=body).status_code == 422


def test_sign_out_ends_the_session_and_removes_the_cookie(client, users):
    sign_in(client)
    token = client.cookies.get(SESSION_COOKIE)
    response = client.post("/auth/logout")
    assert response.status_code == 204
    assert f'{SESSION_COOKIE}=""' in response.headers["set-cookie"] or "Max-Age=0" in response.headers["set-cookie"]
    assert users.sessions == {}
    client.cookies.set(SESSION_COOKIE, token)  # the old cookie, kept or copied, no longer works
    assert client.get("/auth/me").status_code == 401


def test_sign_out_without_a_session_is_fine(client):
    assert client.post("/auth/logout").status_code == 204


def test_signing_in_again_replaces_the_old_session(client, users):
    sign_in(client)
    first = client.cookies.get(SESSION_COOKIE)
    sign_in(client)
    assert client.cookies.get(SESSION_COOKIE) != first
    assert len(users.sessions) == 1


def test_a_session_ends_after_its_hours(client, clock):
    sign_in(client)
    clock.now += timedelta(hours=8)
    assert client.get("/auth/me").status_code == 401


def test_disabling_a_user_ends_their_access_at_once(client, users):
    sign_in(client)
    users.set_active(users.get_user("asha").id, False)
    assert client.get("/auth/me").status_code == 401
    assert sign_in(client).status_code == 401


def test_the_cookie_can_drop_secure_for_plain_http_by_setting(users, clock):
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "SESSION_COOKIE_SECURE": "false"})
    client = TestClient(api.create_app(settings, auth=Authenticator(users, now=clock)), raise_server_exceptions=False)
    response = sign_in(client)
    assert response.status_code == 200
    assert "Secure" not in response.headers["set-cookie"]
    assert client.get("/auth/me").status_code == 200


# --- when the database fails -------------------------------------------------------------------

def test_sign_in_with_the_database_down_is_503_without_details(client, users):
    users.fail_on["get_user"] = psycopg.OperationalError(SECRET)
    response = sign_in(client)
    assert response.status_code == 503
    assert response.json() == {"detail": "Sign-in is unavailable right now. Try again shortly."}


def test_a_failing_session_check_refuses_with_503_but_public_requests_still_work(client, users, checks):
    sign_in(client)
    users.fail_on["session_user"] = psycopg.OperationalError(SECRET)
    response = client.get("/documents")
    assert response.status_code == 503
    assert "hunter2" not in response.text
    health = client.get("/health")
    assert health.status_code == 200 and health.json() == {"status": "ok"}  # treated as signed out


def test_sign_out_removes_the_cookie_even_with_the_database_down(client, users):
    sign_in(client)
    users.fail_on["delete_session"] = psycopg.OperationalError(SECRET)
    response = client.post("/auth/logout")
    assert response.status_code == 204
    assert client.cookies.get(SESSION_COOKIE) is None


def test_without_a_database_sign_in_is_unavailable_and_everything_stays_closed(checks):
    settings = get_settings({})  # no DATABASE_URL: the real build_auth can't work
    client = TestClient(api.create_app(settings), base_url="https://testserver", raise_server_exceptions=False)
    assert sign_in(client).status_code == 503
    assert client.get("/documents").status_code == 401
    client.cookies.set(SESSION_COOKIE, "anything")
    assert client.get("/documents").status_code == 503
    assert client.get("/health").json() == {"status": "ok"}


# --- the web app's own files -------------------------------------------------------------------

@pytest.fixture
def web_client(tmp_path, users, clock):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (tmp_path / "assets" / "app-1234.js").write_text("console.log(1)", encoding="utf-8")
    settings = get_settings({"DATABASE_URL": SETTINGS.database_url, "FRONTEND_DIST": str(tmp_path)})
    app = api.create_app(settings, auth=Authenticator(users, now=clock))
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


def test_the_web_app_loads_signed_out_but_its_data_does_not(web_client):
    assert web_client.get("/").text == "<html>app</html>"
    assert web_client.get("/library").text == "<html>app</html>"  # the page opens at any of its paths
    assert web_client.get("/assets/app-1234.js").status_code == 200
    assert web_client.head("/").status_code == 200
    for path in ("/documents", "/tags", "/comparison/status", "/docs", "/openapi.json", "/auth/me", "/DOCUMENTS"):
        assert web_client.get(path).status_code == 401, path
    assert web_client.post("/").status_code == 401  # only reading the page's files is public


def test_every_endpoint_is_still_refused_with_the_web_app_served(web_client):
    for method, path in every_route(web_client.app):
        if (method, path) in api_auth.PUBLIC or path.startswith("/assets") or path == "/":
            continue
        assert web_client.request(method, path).status_code == 401, (method, path)
