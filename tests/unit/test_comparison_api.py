import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.api import comparison as comparison_api
from rag.comparison import extract
from rag.comparison.extract import FileResult, PendingFile
from rag.config import get_settings

SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag",
                         "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"})


class FakeLock:
    def __init__(self):
        self.released = False

    def release(self):
        self.released = True


class LockingStore:
    """Stands in for ChangeStore where only the preparation lock is used (prepare_changes is faked)."""

    def __init__(self):
        self.held_elsewhere = False  # another process holds the lock
        self.locks: list[FakeLock] = []

    def try_preparation_lock(self):
        if self.held_elsewhere:
            return None
        self.locks.append(FakeLock())
        return self.locks[-1]


def pending(version, chars=40_000, reason="new"):
    source = f"content-management/{version}/release-notes/notes.pdf"
    return PendingFile(source=source, path=Path(source), product="content-management", version=version,
                       doc_type="release-notes", reason=reason, chars=chars)


@pytest.fixture
def setup(monkeypatch, fake_tags):
    """Patches the heavy parts; `state` lets a test choose what the extraction does."""
    state = {"pending": [pending("23.4"), pending("24.1", reason="changed")], "problems": [],
             "gate": None, "results": [FileResult("a/16.2/release-notes/n.pdf", 5, 1, 2, None, 12_000, 3_000)],
             "raises": None, "store": LockingStore()}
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
        app = api.create_app(settings, tags=fake_tags, change_store=state["store"])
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


def test_comparison_is_for_administrators_only(setup, as_ordinary_user):
    make, _ = setup
    client = make()
    for response in (client.post("/comparison/prepare"), client.get("/comparison/status"),
                     client.get("/comparison/prepare/some-job")):
        assert response.status_code == 403
        assert response.json() == {"detail": "Only an administrator can do this."}


def test_prepare_starts_job_and_reports_results(setup):
    make, state = setup
    client = make()
    response = client.post("/comparison/prepare")
    assert response.status_code == 202
    body = wait_for(client, response.json()["job_id"])
    assert body["status"] == "succeeded" and (body["done"], body["total"]) == (2, 2) and body["error"] is None
    assert body["results"] == [{"source": "a/16.2/release-notes/n.pdf", "changes": 5, "platforms": 1,
                                "dropped": 2, "error": None, "input_tokens": 12_000, "output_tokens": 3_000}]
    assert client.get("/comparison/status").json()["last_job"]["status"] == "succeeded"


def test_prepare_reports_file_errors_as_given_and_failed_job(setup):
    make, state = setup
    state["results"] = [FileResult("a", 0, 0, 0, extract.CUT_OFF), FileResult("b", 0, 0, 0, extract.FAILED)]
    client = make()
    body = wait_for(client, client.post("/comparison/prepare").json()["job_id"])
    assert [r["error"] for r in body["results"]] == [extract.CUT_OFF, extract.FAILED]
    state["raises"] = RuntimeError("secret internals")
    body = wait_for(client, client.post("/comparison/prepare").json()["job_id"])
    assert body["status"] == "failed" and "secret" not in body["error"]
    assert [lock.released for lock in state["store"].locks] == [True, True]  # released after success and failure


def test_prepare_while_another_process_prepares_gives_409(setup):
    make, state = setup
    state["store"].held_elsewhere = True
    response = make().post("/comparison/prepare")
    assert response.status_code == 409
    assert response.json() == {"detail": "A preparation is already running (another process)."}


def test_internal_error_text_never_reaches_the_open_endpoints(monkeypatch, fake_tags, tmp_path):
    secret = r"password=hunter2 at C:\Users\admin\notes.pdf via 10.1.2.3:5432"

    class SecretFailure:
        def extract(self, system, user, schema):
            raise RuntimeError(secret)

    class Store(LockingStore):
        def prepared_files(self):
            return {}

        def replace_file(self, *args):
            raise AssertionError("nothing is stored")

        def delete_file(self, source):
            pass

    folder = tmp_path / "content-management" / "24.4" / "release-notes"
    folder.mkdir(parents=True)
    (folder / "notes.md").write_text("# Notes\n\nSmart View has a new navigation menu.", encoding="utf-8")
    settings = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag",
                             "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k", "DOCUMENTS_DIR": str(tmp_path)})
    monkeypatch.setattr(comparison_api, "check_extraction_services", lambda settings, need_claude: [])
    monkeypatch.setattr(comparison_api, "get_extractor", lambda settings: SecretFailure())
    client = TestClient(api.create_app(settings, tags=fake_tags, change_store=Store()),
                        raise_server_exceptions=False)
    body = wait_for(client, client.post("/comparison/prepare").json()["job_id"])
    assert [r["error"] for r in body["results"]] == [extract.FAILED]
    status = client.get("/comparison/status").text
    for text in (str(body), status):
        assert "hunter2" not in text and "10.1.2.3" not in text and "admin" not in text


def test_prepare_twice_gives_409(setup):
    make, state = setup
    state["gate"] = threading.Event()
    client = make()
    first = client.post("/comparison/prepare")
    assert first.status_code == 202
    second = client.post("/comparison/prepare")
    assert second.status_code == 409 and second.json()["job_id"] == first.json()["job_id"]
    state["gate"].set()
    wait_for(client, first.json()["job_id"])
    assert client.post("/comparison/prepare").status_code == 202


def test_prepare_during_ingest_gives_409(setup, monkeypatch):
    make, _ = setup
    gate = threading.Event()
    monkeypatch.setattr(api, "check_services", lambda *a, **k: [])
    monkeypatch.setattr(api, "run_ingest", lambda *a, **k: gate.wait(5))
    monkeypatch.setattr(api, "build_services", lambda settings: object())
    client = make(get_settings({"DATABASE_URL": "", "LLM_PROVIDER": "anthropic",
                                "ANTHROPIC_API_KEY": "k", "DOCUMENTS_DIR": str(Path(__file__).parent)}))
    assert client.post("/documents/ingest").status_code == 202
    response = client.post("/comparison/prepare")
    gate.set()
    assert response.status_code == 409
    assert "ingest" in response.json()["detail"].lower()


def test_prepare_without_claude_gives_503(setup):
    make, state = setup
    state["problems"] = ["Preparing comparisons needs LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY"]
    response = make().post("/comparison/prepare")
    assert response.status_code == 503
    assert "ANTHROPIC_API_KEY" in response.json()["detail"]


def test_prepare_job_404_for_unknown_id(setup):
    make, _ = setup
    assert make().get("/comparison/prepare/nope").status_code == 404
