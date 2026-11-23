import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.api import comparison as comparison_api
from rag.comparison.extract import FileResult, PendingFile
from rag.config import get_settings

KEY = "s3cret-admin-key-for-tests"
SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag", "ADMIN_KEY": KEY,
                         "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"})
NO_ADMIN = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag"})
ADMIN = {"X-Admin-Key": KEY}


def pending(version, chars=40_000, reason="new"):
    source = f"content-management/{version}/release-notes/notes.pdf"
    return PendingFile(source=source, path=Path(source), product="content-management", version=version,
                       doc_type="release-notes", reason=reason, chars=chars)


@pytest.fixture
def setup(monkeypatch, fake_tags):
    """Patches the heavy parts; `state` lets a test choose what the extraction does."""
    state = {"pending": [pending("23.4"), pending("24.1", reason="changed")], "problems": [],
             "gate": None, "results": [FileResult("a/16.2/release-notes/n.pdf", 5, 1, 2, None)], "raises": None}
    monkeypatch.setattr(comparison_api, "pending_files", lambda *a, **k: state["pending"])
    monkeypatch.setattr(comparison_api, "check_extraction_services", lambda settings, need_claude: state["problems"])
    monkeypatch.setattr(comparison_api, "get_extractor", lambda settings: object())

    def fake_prepare(settings, store, extractor, versions, progress=None):
        if state["gate"]:
            state["gate"].wait(5)
        if state["raises"]:
            raise state["raises"]
        progress(0, 2)
        progress(2, 2)
        return state["results"]

    monkeypatch.setattr(comparison_api, "prepare_changes", fake_prepare)

    def make(settings=SETTINGS):
        app = api.create_app(settings, tags=fake_tags, change_store=object())
        return TestClient(app, raise_server_exceptions=False)

    return make, state


def wait_for(client, job_id):
    for _ in range(500):
        body = client.get(f"/comparison/prepare/{job_id}").json()
        if body["status"] != "running":
            return body
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_status_lists_pending_with_cost(setup):
    make, state = setup
    body = make().get("/comparison/status").json()
    assert [(p["source"], p["version"], p["reason"]) for p in body["pending"]] == [
        ("content-management/23.4/release-notes/notes.pdf", "23.4", "new"),
        ("content-management/24.1/release-notes/notes.pdf", "24.1", "changed")]
    expected = comparison_api.estimate_cost(40_000, SETTINGS.extraction_model)
    assert body["pending"][0]["estimated_cost"] == pytest.approx(expected) and expected > 0
    assert body["total_estimated_cost"] == pytest.approx(2 * expected)
    assert body["last_job"] is None


def test_prepare_needs_admin_key(setup):
    make, _ = setup
    assert make(NO_ADMIN).post("/comparison/prepare", headers=ADMIN).status_code == 403
    assert make().post("/comparison/prepare").status_code == 401
    assert make().post("/comparison/prepare", headers={"X-Admin-Key": "nope"}).status_code == 401


def test_prepare_starts_job_and_reports_results(setup):
    make, state = setup
    client = make()
    response = client.post("/comparison/prepare", headers=ADMIN)
    assert response.status_code == 202
    body = wait_for(client, response.json()["job_id"])
    assert body["status"] == "succeeded" and (body["done"], body["total"]) == (2, 2) and body["error"] is None
    assert body["results"] == [{"source": "a/16.2/release-notes/n.pdf", "changes": 5, "platforms": 1,
                                "dropped": 2, "error": None}]
    assert client.get("/comparison/status").json()["last_job"]["status"] == "succeeded"


def test_prepare_reports_plain_file_errors_and_failed_job(setup):
    make, state = setup
    state["results"] = [FileResult("a", 0, 0, 0, "ValueError: no table of changes"),
                        FileResult("b", 0, 0, 0, "ClaudeIncomplete: Claude's answer had no text.")]
    client = make()
    body = wait_for(client, client.post("/comparison/prepare", headers=ADMIN).json()["job_id"])
    assert [r["error"] for r in body["results"]] == ["no table of changes", "Claude's answer was cut off"]
    state["raises"] = RuntimeError("secret internals")
    body = wait_for(client, client.post("/comparison/prepare", headers=ADMIN).json()["job_id"])
    assert body["status"] == "failed" and "secret" not in body["error"]


def test_prepare_twice_gives_409(setup):
    make, state = setup
    state["gate"] = threading.Event()
    client = make()
    first = client.post("/comparison/prepare", headers=ADMIN)
    assert first.status_code == 202
    second = client.post("/comparison/prepare", headers=ADMIN)
    assert second.status_code == 409 and second.json()["job_id"] == first.json()["job_id"]
    state["gate"].set()
    wait_for(client, first.json()["job_id"])
    assert client.post("/comparison/prepare", headers=ADMIN).status_code == 202


def test_prepare_during_ingest_gives_409(setup, monkeypatch):
    make, _ = setup
    gate = threading.Event()
    monkeypatch.setattr(api, "check_services", lambda *a, **k: [])
    monkeypatch.setattr(api, "run_ingest", lambda *a, **k: gate.wait(5))
    monkeypatch.setattr(api, "build_services", lambda settings: object())
    client = make(get_settings({"DATABASE_URL": "", "ADMIN_KEY": KEY, "LLM_PROVIDER": "anthropic",
                                "ANTHROPIC_API_KEY": "k", "DOCUMENTS_DIR": str(Path(__file__).parent)}))
    assert client.post("/documents/ingest").status_code == 202
    response = client.post("/comparison/prepare", headers=ADMIN)
    gate.set()
    assert response.status_code == 409
    assert "ingest" in response.json()["detail"].lower()


def test_prepare_without_claude_gives_503(setup):
    make, state = setup
    state["problems"] = ["Preparing comparisons needs LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY"]
    response = make().post("/comparison/prepare", headers=ADMIN)
    assert response.status_code == 503
    assert "ANTHROPIC_API_KEY" in response.json()["detail"]


def test_prepare_job_404_for_unknown_id(setup):
    make, _ = setup
    assert make().get("/comparison/prepare/nope").status_code == 404
