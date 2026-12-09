"""scripts/extract_changes.py with its services faked: the preview, --only / --limit, usage output, the lock and
client-safe errors. Nothing paid is ever called."""

import importlib.util
from pathlib import Path

import pytest
from langchain_core.documents import Document

from rag.claude import JsonReply
from rag.comparison import extract
from rag.config import get_settings
from rag.ingestion.loaders import file_metadata

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "extract_changes.py"
SECRET = r"password=hunter2 at C:\Users\admin\secret.pdf via 10.1.2.3:5432"


def load_script():
    spec = importlib.util.spec_from_file_location("extract_changes_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeLock:
    def __init__(self):
        self.released = False

    def release(self):
        self.released = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


class FakeStore:
    def __init__(self):
        self.files = {}
        self.locked_elsewhere = False
        self.locks = []

    def prepared_files(self):
        return dict(self.files)

    def replace_file(self, source, file_hash, extracted_with, changes, platforms):
        self.files[source] = (file_hash, extracted_with)

    def delete_file(self, source):
        self.files.pop(source, None)

    def try_preparation_lock(self):
        if self.locked_elsewhere:
            return None
        self.locks.append(FakeLock())
        return self.locks[-1]


class FakeExtractor:
    """One change per page (quoting it), 10,000 input and 2,000 output tokens per call; `fail` = file names whose
    calls raise an exception with a secret-looking message."""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = 0

    def extract(self, system, user, schema):
        self.calls += 1
        if any(name in user for name in self.fail):
            raise RuntimeError(SECRET)
        text = user.split("=== page 1 ===\n", 1)[1].strip()
        return JsonReply({"changes": [{"kind": "new", "component": "", "area": "Search", "subject": "Facets",
                                       "summary": "Facets were added.", "page": 1, "quote": text, "update": "",
                                       "deprecated_in": "", "removed_in": ""}], "platforms": []}, 10_000, 2_000)


class FakeTags:
    def __init__(self, *args, **kwargs):
        pass

    def create_tables(self):
        pass

    def seed(self):
        pass

    def categories(self):
        return []


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """Runs the script's main() with arguments; returns (exit code, stdout, stderr, store, extractor)."""
    for version, name in (("23.4", "a.pdf"), ("24.1", "b.pdf"), ("24.4", "c.pdf")):
        folder = tmp_path / "content-management" / version / "release-notes"
        folder.mkdir(parents=True)
        (folder / name).write_text(f"{name} in {version}", encoding="utf-8")

    def fake_load(path, documents_dir):
        meta = file_metadata(path, documents_dir)
        return [Document(page_content=f"In {meta['version']} the search adds facets ({path.name}).",
                         metadata={**meta, "page": 1})]

    monkeypatch.setattr(extract, "load_file", fake_load)
    script = load_script()
    settings = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag",
                             "DOCUMENTS_DIR": str(tmp_path), "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k",
                             "EXTRACTION_MODEL": "claude-opus-5-5"})
    store = FakeStore()
    state = {"extractor": FakeExtractor()}
    monkeypatch.setattr(script, "get_settings", lambda: settings)
    monkeypatch.setattr(script, "check_extraction_services", lambda settings, need_claude: [])
    monkeypatch.setattr(script, "build_change_store", lambda settings: store)
    monkeypatch.setattr(script, "get_extractor", lambda settings: state["extractor"])
    monkeypatch.setattr(script, "TagRepository", FakeTags)

    def go(*args, extractor=None):
        if extractor is not None:
            state["extractor"] = extractor
        monkeypatch.setattr("sys.argv", ["extract_changes.py", *args])
        code = script.main()
        out = capsys.readouterr()
        return code, out.out, out.err, store, state["extractor"]

    return go


A = "content-management/23.4/release-notes/a.pdf"
B = "content-management/24.1/release-notes/b.pdf"
C = "content-management/24.4/release-notes/c.pdf"


def test_preview_sends_nothing(run):
    code, out, _, store, extractor = run()
    assert code == 0 and extractor.calls == 0 and store.files == {} and store.locks == []
    assert all(source in out for source in (A, B, C))
    assert "3 file(s) to extract" in out and "Nothing was sent" in out


def test_only_and_limit_choose_the_files_for_preview_and_run(run):
    code, out, _, _, _ = run("--only", "24.", "--limit", "1")
    assert code == 0 and B in out and A not in out and C not in out
    code, out, _, store, extractor = run("--only", "c.pdf", "--only", "content-management\\23.4", "--yes")
    assert code == 0 and set(store.files) == {A, C} and extractor.calls == 2
    code, out, _, store, _ = run("--limit", "1", "--yes")
    assert set(store.files) == {A, B, C}  # B was the first pending one left


def test_only_without_a_match_says_so(run):
    code, out, err, store, extractor = run("--only", "nothing-like-this", "--yes")
    assert code == 0 and extractor.calls == 0
    assert "No pending release note matches" in out + err
    assert store.locks == []  # stopped there: no lock taken, nothing touched


def test_nothing_pending_with_yes_stops_without_taking_the_lock(run):
    run("--yes")  # prepares all three
    code, out, _, store, _ = run("--yes")
    assert code == 0 and "Nothing to prepare." in out
    assert len(store.locks) == 1  # only the first run's


def test_run_prints_rows_usage_and_cost_per_file_and_in_total(run):
    code, out, _, store, _ = run("--yes")
    assert code == 0 and set(store.files) == {A, B, C}
    cost = extract.usage_cost(10_000, 2_000, "claude-opus-5-5")  # $0.08
    for source in (A, B, C):
        assert f"{source}: 1 changes, 0 platform rows, 0 dropped; 10,000 input / 2,000 output tokens, " \
               f"${cost:.2f}" in out
    assert f"Total: 30,000 input / 6,000 output tokens, ${3 * cost:.2f}" in out
    assert store.locks[0].released


def test_failures_print_fixed_sentences_never_the_exception(run):
    code, out, err, store, _ = run("--yes", extractor=FakeExtractor(fail={"b.pdf"}))
    assert code == 1
    assert f"{B}: FAILED: {extract.FAILED}" in out
    assert "hunter2" not in out + err and "10.1.2.3" not in out + err
    assert set(store.files) == {A, C}


def test_a_preparation_running_elsewhere_stops_the_script(run):
    _, _, _, store, _ = run()  # a preview, to reach the store
    store.locked_elsewhere = True
    code, out, err, store, extractor = run("--yes")
    assert code == 1 and extractor.calls == 0 and store.files == {}
    assert "A preparation is already running (another process)." in err
