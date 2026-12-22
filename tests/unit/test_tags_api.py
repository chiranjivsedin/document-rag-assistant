import psycopg
import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.config import get_settings

SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag"})

ADMIN_CALLS = [
    ("post", "/tags/categories", {"key": "module", "label": "Module", "multiple": True}),
    ("post", "/tags/categories/doc_type/values", {"code": "faq", "label": "FAQ"}),
    ("patch", "/tags/values/1", {"label": "Content Mgmt"}),
    ("delete", "/tags/values/1", None),
]


def make_client(fake_tags, settings=SETTINGS):
    return TestClient(api.create_app(settings, tags=fake_tags), raise_server_exceptions=False)


def call(client, method, path, body, headers=None, params=None):
    kwargs = {"headers": headers or {}, "params": params}
    if body is not None:
        kwargs["json"] = body
    return client.request(method, path, **kwargs)


def test_get_tags_lists_everything(fake_tags):
    fake_tags.update_value(fake_tags.value("version", "16.2").id, active=False)
    response = make_client(fake_tags).get("/tags")
    assert response.status_code == 200
    categories = response.json()["categories"]
    assert [(c["key"], c["label"], c["builtin"], c["multiple"]) for c in categories] == [
        ("product", "Product", True, False), ("version", "Version", True, False),
        ("doc_type", "Document type", True, False)]
    assert categories[0]["values"] == [
        {"id": fake_tags.value("product", "content-management").id, "code": "content-management",
         "label": "Content Management", "active": True}]
    assert len(categories[1]["values"]) == 31
    assert [(v["code"], v["active"]) for v in categories[1]["values"][:2]] == [("16.0", True), ("16.2", False)]


@pytest.mark.parametrize("method, path, body", ADMIN_CALLS)
def test_only_administrators_change_the_lists(fake_tags, as_ordinary_user, method, path, body):
    response = call(make_client(fake_tags), method, path, body)
    assert response.status_code == 403
    assert response.json() == {"detail": "Only an administrator can do this."}
    assert fake_tags.calls == []


def test_an_ordinary_user_reads_the_lists(fake_tags, as_ordinary_user):
    assert make_client(fake_tags).get("/tags").status_code == 200


def test_an_old_admin_key_gives_an_ordinary_user_nothing(fake_tags, as_ordinary_user):
    # ADMIN_KEY and its X-Admin-Key header are gone: a server whose .env still has the key ignores both.
    old = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag", "ADMIN_KEY": "old-key"})
    response = make_client(fake_tags, old).post(
        "/tags/categories", json={"key": "module", "label": "Module"}, headers={"X-Admin-Key": "old-key"})
    assert response.status_code == 403
    assert fake_tags.calls == []


def test_admin_endpoints_for_an_administrator(fake_tags):
    client = make_client(fake_tags)

    response = client.post("/tags/categories", json={"key": "module", "label": "Module", "multiple": True})
    assert response.status_code == 201
    assert response.json() == {"key": "module", "label": "Module", "builtin": False, "multiple": True, "values": []}

    response = client.post("/tags/categories/module/values", json={"code": "workflow", "label": "Workflow"})
    assert response.status_code == 201
    workflow = response.json()
    assert workflow == {"id": workflow["id"], "code": "workflow", "label": "Workflow", "active": True}

    response = client.patch(f"/tags/values/{workflow['id']}", json={"label": "Workflows", "active": False})
    assert response.status_code == 200
    assert response.json() == {**workflow, "label": "Workflows", "active": False}

    assert client.patch(f"/tags/values/{workflow['id']}", json={"sort_order": 5}).status_code == 200
    assert client.delete(f"/tags/values/{workflow['id']}").status_code == 204

    assert fake_tags.calls == [
        ("add_category", "module", "Module", True),
        ("add_value", "module", "workflow", "Workflow"),
        ("update_value", workflow["id"], "Workflows", False, None),
        ("update_value", workflow["id"], None, None, 5),
        ("delete_value", workflow["id"]),
    ]


def test_a_category_is_single_value_unless_asked(fake_tags):
    response = make_client(fake_tags).post("/tags/categories", json={"key": "module", "label": "Module"})
    assert response.status_code == 201 and response.json()["multiple"] is False


def test_conflict_is_409_and_in_use_is_409(fake_tags, fake_repository):
    client = make_client(fake_tags)
    response = client.post("/tags/categories/doc_type/values", json={"code": "Release-Notes", "label": "x"})
    assert response.status_code == 409 and "already has" in response.json()["detail"]
    response = client.post("/tags/categories", json={"key": "version", "label": "Versions"})
    assert response.status_code == 409

    fake_tags.used_in_index.add(("version", "24.4"))
    response = client.delete(f"/tags/values/{fake_tags.value('version', '24.4').id}")
    assert response.status_code == 409
    assert response.json() == {"detail": "'24.4' is in use, so it can only be retired."}


def test_not_found_is_404(fake_tags):
    client = make_client(fake_tags)
    assert client.post("/tags/categories/nope/values", json={"code": "a", "label": "A"}).status_code == 404
    assert client.patch("/tags/values/99999", json={"label": "x"}).status_code == 404
    assert client.delete("/tags/values/99999").status_code == 404


@pytest.mark.parametrize("path, body", [
    ("/tags/categories", {"key": "Bad Key", "label": "Module"}),
    ("/tags/categories", {"key": "module", "label": "   "}),
    ("/tags/categories", {"key": "module", "label": "Module", "extra": 1}),
    ("/tags/categories/doc_type/values", {"code": "../up", "label": "Up"}),
    ("/tags/categories/doc_type/values", {"code": "faq"}),
])
def test_invalid_input_is_422(fake_tags, path, body):
    response = make_client(fake_tags).post(path, json=body)
    assert response.status_code == 422


def test_patch_rejects_unknown_fields_and_a_code_change(fake_tags):
    response = make_client(fake_tags).patch("/tags/values/1", json={"code": "other"})
    assert response.status_code == 422


def test_database_outage_is_503(fake_tags):
    fake_tags.fail_on["categories"] = psycopg.OperationalError("connection refused")
    response = make_client(fake_tags).get("/tags")
    assert response.status_code == 503


def test_tags_without_a_database_url_is_503():
    client = TestClient(api.create_app(get_settings({})), raise_server_exceptions=False)
    response = client.get("/tags")
    assert response.status_code == 503 and "DATABASE_URL" in response.json()["detail"]


def test_tags_are_built_on_first_use_and_a_failure_is_retried(fake_tags, monkeypatch):
    calls = []

    def build(settings):
        calls.append(settings)
        if len(calls) == 1:
            raise psycopg.OperationalError("database starting")
        return fake_tags

    monkeypatch.setattr(api, "build_tags", build)
    client = TestClient(api.create_app(SETTINGS), raise_server_exceptions=False)
    assert calls == []
    assert client.get("/tags").status_code == 503
    assert client.get("/tags").status_code == 200
    assert client.get("/tags").status_code == 200
    assert len(calls) == 2


def test_cors_preflight_allows_patch(fake_tags):
    response = make_client(fake_tags).options("/tags/values/1", headers={
        "Origin": "http://localhost:5173", "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "content-type"})
    assert response.status_code == 200
    assert "PATCH" in response.headers["access-control-allow-methods"]
