"""Roles over HTTP (rag.api.auth.require_role): a user with the role "user" may use only USER_ROUTES, an administrator
every route. Walks every route of the app, so a new endpoint is checked without anyone adding a test for it."""

import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.api import auth as api_auth
from rag.config import get_settings

SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag"})
ADMIN_ONLY = {"detail": "Only an administrator can do this."}


SAMPLE_ID = "00000000-0000-0000-0000-000000000001"


def flat_routes(routes, prefix=""):
    """Every route with its full path, also those inside included routers (as in test_auth_api.py)."""
    for route in routes:
        if hasattr(route, "original_router"):
            yield from flat_routes(route.original_router.routes, prefix + route.include_context.prefix)
        else:
            assert isinstance(getattr(route, "path", None), str), f"don't know how to walk {route!r}"
            yield route, prefix + route.path


def every_route(app):
    """(method, path) of every route, path parameters filled in."""
    for route, path in flat_routes(app.routes):
        for name in ("document_id", "job_id", "key", "value_id", "user_id"):
            path = path.replace("{" + name + "}", SAMPLE_ID)
        assert "{" not in path, f"fill in the parameter of {path}"
        for method in sorted(getattr(route, "methods", None) or {"GET"}):
            yield method, path


class Untouchable:
    """Stands in for every backend: any use of it fails the test, so a refused request provably did nothing."""

    def __getattr__(self, name):
        raise AssertionError(f"a refused request reached the backend ({name})")


@pytest.fixture
def client():
    app = api.create_app(SETTINGS, services=Untouchable(), library=Untouchable(), tags=Untouchable(),
                         change_store=Untouchable())
    return TestClient(app, raise_server_exceptions=False)


def templates(app):
    """(method, route template) of every API route; HEAD is checked as GET, like require_role does."""
    for route, path in flat_routes(app.routes):
        for method in getattr(route, "methods", None) or ():
            yield ("GET" if method == "HEAD" else method), path


def test_every_route_outside_the_user_list_is_refused_to_an_ordinary_user(client, as_ordinary_user):
    refused = []
    for method, path in every_route(client.app):
        template_allowed = any(
            method in ("GET" if m == "HEAD" else m, m) and _matches(t, path)
            for m, t in api_auth.USER_ROUTES)
        if template_allowed or path in ("/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc"):
            continue
        response = client.request(method, path)
        assert response.status_code == 403, (method, path, response.status_code, response.text[:200])
        if method != "HEAD":
            assert response.json() == ADMIN_ONLY
        refused.append((method, path))
    # A guard against an empty walk: the library's changes, indexing, tags, comparison and users were all tried.
    sample = SAMPLE_ID
    assert {("POST", "/documents"), ("DELETE", f"/documents/{sample}"), ("PUT", f"/documents/{sample}/tags"),
            ("POST", "/documents/ingest"), ("POST", "/tags/categories"), ("POST", "/comparison/prepare"),
            ("GET", "/comparison/status"), ("GET", "/users"), ("POST", "/users"),
            ("PATCH", f"/users/{sample}")} <= set(refused)


def test_the_refusal_comes_before_the_request_body_is_checked(client, as_ordinary_user):
    # A malformed body would be a 422; the role check answers first, so nothing about the endpoint is revealed.
    response = client.post("/users", content=b"not json", headers={"Content-Type": "application/json"})
    assert response.status_code == 403
    response = client.post("/documents", files={"file": ("a.pdf", b"%PDF-1.4")})
    assert response.status_code == 403


def test_every_listed_user_route_exists(client):
    # A typo in USER_ROUTES would silently refuse a route users need; every entry must be a real route.
    existing = set(templates(client.app))
    assert api_auth.USER_ROUTES <= existing, api_auth.USER_ROUTES - existing


def test_the_user_list_is_exactly_what_ordinary_users_need():
    assert api_auth.USER_ROUTES == {
        ("POST", "/auth/login"), ("POST", "/auth/logout"), ("GET", "/auth/me"), ("PUT", "/auth/password"),
        ("GET", "/health"), ("POST", "/chat"),
        ("GET", "/documents"), ("GET", "/documents/{document_id}"), ("GET", "/documents/{document_id}/file"),
        ("GET", "/tags"),
    }


def test_an_administrator_is_never_refused_by_role(client):
    for method, path in every_route(client.app):
        response = client.request(method, path)
        assert response.status_code != 403, (method, path, response.text[:200])


def _matches(template: str, path: str) -> bool:
    parts, given = template.split("/"), path.split("/")
    return len(parts) == len(given) and all(p == g or (p.startswith("{") and p.endswith("}"))
                                            for p, g in zip(parts, given))


def test_an_admin_route_that_looks_like_a_user_route_is_still_refused(client, as_ordinary_user):
    # GET /documents/stats fits the user template /documents/{document_id}, so the first filter lets it pass; placed
    # before that route, it is what answers. The check on the matched route must refuse it.
    reached = []

    @client.app.get("/documents/stats")
    def stats():
        reached.append(1)
        return {"secret": "admin numbers"}

    client.app.router.routes.insert(0, client.app.router.routes.pop())  # matched before /documents/{document_id}
    response = client.get("/documents/stats")
    assert response.status_code == 403 and response.json() == ADMIN_ONLY
    assert reached == []


def test_an_ordinary_user_gets_past_both_role_checks_on_every_listed_route(client, as_ordinary_user):
    # The backends are Untouchable, so reaching an endpoint ends in a 500 (or a 4xx from its own checks): anything
    # but the role's 403 shows the request got through both layers.
    for method, template in sorted(api_auth.USER_ROUTES):
        path = template.replace("{document_id}", SAMPLE_ID)
        response = client.request(method, path)
        assert response.status_code != 403 or response.json() != ADMIN_ONLY, (method, path)
