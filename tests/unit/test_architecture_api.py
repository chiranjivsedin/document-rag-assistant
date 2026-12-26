"""GET /architecture: administrators only, and its text agrees with the code."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.api.architecture import ARCHITECTURE
from rag.config import get_settings

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag"})
FLOWS = {flow.id: flow for flow in ARCHITECTURE.flows}
STEPS = [step for flow in ARCHITECTURE.flows for step in flow.steps]
COMPONENTS = [component for layer in ARCHITECTURE.overview.layers for component in layer.components]
TABLES = {table.name: table for group in ARCHITECTURE.database.groups for table in group.tables}


@pytest.fixture
def client():
    return TestClient(api.create_app(SETTINGS), raise_server_exceptions=False)


def test_an_administrator_gets_the_overview(client):
    response = client.get("/architecture")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["overview"]["layers"][0]["components"][0]["id"] == "web-app"
    assert "secret" not in response.text and "127.0.0.1" not in response.text  # nothing from the settings


def test_an_ordinary_user_is_refused(client, as_ordinary_user):
    response = client.get("/architecture")
    assert response.status_code == 403
    assert response.json() == {"detail": "Only an administrator can do this."}


def test_every_menu_entry_has_its_section():
    ids = [section.id for section in ARCHITECTURE.sections]
    assert len(set(ids)) == len(ids)
    assert set(ids) == {"overview", "database", *FLOWS}


def test_everything_is_explained_and_its_files_exist():
    for flow in ARCHITECTURE.flows:
        assert len({step.id for step in flow.steps}) == len(flow.steps) and flow.safeguards
    assert all(step.example for step in STEPS)
    for item in STEPS + COMPONENTS:
        assert all([item.what, item.why, item.how, item.receives, item.produces]), item.id
        assert item.files and all((ROOT / file).is_file() for file in item.files), item.id


def test_every_component_is_connected():
    ids = [component.id for component in COMPONENTS]
    assert len(set(ids)) == len(ids)
    links = [(component.id, link.to) for component in COMPONENTS for link in component.connections]
    assert all(to in ids and to != start for start, to in links)
    assert {end for link in links for end in link} == set(ids)


def test_the_tables_are_the_ones_the_code_creates():
    for table in TABLES.values():
        code = "".join((ROOT / file).read_text(encoding="utf-8") for file in table.files)
        for column in table.columns:
            assert re.search(rf"\b{column.name}\b", code), (table.name, column.name)
        assert all(link.to in TABLES for link in table.links)
    # PostgreSQL's own links are exactly the ones shown as such.
    code = [path.read_text(encoding="utf-8") for path in (ROOT / "src/rag").rglob("*.py")]
    created = sum(len(re.findall(r"\bREFERENCES \{", text)) for text in code)
    assert created == sum(link.kind == "foreign_key" for table in TABLES.values() for link in table.links)
    for group in ARCHITECTURE.database.groups:  # drawn as a chain: each table is linked to the next
        for one, other in zip(group.tables, group.tables[1:]):
            assert other.name in [k.to for k in one.links] or one.name in [k.to for k in other.links]


def test_the_roles_are_the_ones_the_api_applies():
    from rag.api.auth import USER_ROUTES

    routes = {
        "Ask questions": ("POST", "/chat"),
        "Read and download documents": ("GET", "/documents/{document_id}/file"),
        "Change their own password": ("PUT", "/auth/password"),
        "Upload documents": ("POST", "/documents"),
        "Delete documents": ("DELETE", "/documents/{document_id}"),
        "Edit tags": ("PUT", "/documents/{document_id}/tags"),
        "Start indexing": ("POST", "/documents/ingest"),
        "Prepare release notes": ("POST", "/comparison/prepare"),
        "Manage users": ("POST", "/users"),
        "See this page": ("GET", "/architecture"),
    }
    shown = {action: (user, admin) for action, user, admin in FLOWS["security"].grids[0].rows}
    assert shown == {action: ("Yes" if route in USER_ROUTES else "No", "Yes") for action, route in routes.items()}


def test_the_comparison_and_security_numbers_match_the_code():
    from rag.auth.manage import TEMPORARY_PASSWORD_LIFETIME
    from rag.auth import attempts
    from rag.auth.passwords import MAX_PARALLEL, MIN_LENGTH
    from rag.comparison.answer import COMPACT_ABOVE
    from rag.comparison.extract import BATCH_OVERLAP, BATCH_PAGES, MIN_QUOTE_CHARS
    from rag.comparison.question import ComparisonQuery, parse_comparison

    comparison, security = FLOWS["comparison"].model_dump_json(), FLOWS["security"].model_dump_json()
    assert f"{BATCH_PAGES} pages at a time" in comparison and BATCH_OVERLAP == 1
    assert f"shorter than {MIN_QUOTE_CHARS} characters" in comparison and f"Above {COMPACT_ABOVE} items" in comparison
    asked = parse_comparison("What changed between 23.4 and 24.4?", ["22.4", "23.4", "24.4", "25.1"])
    assert asked == ComparisonQuery(low="23.4", high="24.4", topic=asked.topic, only=None)
    assert parse_comparison("What is new since 23.4?", ["23.4", "24.4", "25.1"]).high == "25.1"
    assert f"at least {MIN_LENGTH} characters" in security
    assert f"for {TEMPORARY_PASSWORD_LIFETIME.days} days" in security
    assert f"lasts {get_settings({}).session_hours} hours" in security
    assert f"After {attempts.PER_USERNAME_AND_ADDRESS} wrong passwords" in security
    assert f"{attempts.PER_USERNAME_AND_ADDRESS} wrong tries for a username and {attempts.PER_ADDRESS} in total" in security
    assert f"gets {attempts.PER_USERNAME} from all addresses" in security
    assert security.count(f"ithin {attempts.WINDOW_SECONDS // 60} minutes") == 2
    assert f"Only {MAX_PARALLEL} passwords" in security
    assert len(TABLES) == 11 and "eleven tables" in ARCHITECTURE.database.intro


def test_the_numbers_in_the_text_match_the_code():
    from rag.config import DEFAULT_PASSAGES
    from rag.generation.conversation import MAX_TURNS

    text = ARCHITECTURE.overview.model_dump_json()
    assert f"{DEFAULT_PASSAGES['anthropic']} with Claude or {DEFAULT_PASSAGES['ollama']} with Ollama" in text
    assert f"up to {MAX_TURNS} earlier turns" in text and f"last {MAX_TURNS} answered turns" in text
    assert f"about {get_settings({}).chunk_size:,} characters" in text
    daily, per_minute = get_settings({}).chat_daily_limit, get_settings({}).chat_per_minute_limit
    assert f"{daily} questions a day and {per_minute} a minute" in text
    assert f"{daily} questions a day, {per_minute} a minute" in FLOWS["answering"].model_dump_json()


def test_the_flows_numbers_match_the_code():
    from rag.config import DEFAULT_PASSAGES
    from rag.generation.conversation import MAX_TURNS
    from rag.retrieval.search import CANDIDATES_PER_RESULT

    defaults = get_settings({})
    ingestion, answering = (FLOWS[name].model_dump_json() for name in ("ingestion", "answering"))
    assert f"about {defaults.chunk_size:,} characters" in ingestion and f"up to {defaults.chunk_overlap}" in ingestion
    assert f"{defaults.max_upload_mb} MB" in ingestion
    assert CANDIDATES_PER_RESULT == 4 and "four times" in answering
    passages = DEFAULT_PASSAGES["anthropic"]
    assert f"up to {passages * CANDIDATES_PER_RESULT} passages" in answering
    assert f"[1] to [{passages}]" in answering and f"best {passages} passages" in answering
    assert f"{passages} passages are kept with Claude and {DEFAULT_PASSAGES['ollama']} with Ollama" in answering
    assert f"Up to {MAX_TURNS} earlier turns" in answering


def test_the_folder_example_is_read_as_labelled(tmp_path):
    from rag.ingestion.loaders import file_metadata

    path, notes, files = [], {}, 0
    for entry in FLOWS["ingestion"].folders.tree:
        path[entry.depth:] = [entry.name.rstrip("/")]
        notes[entry.depth] = entry.note
        if entry.name.endswith("/"):
            continue
        files += 1
        file = tmp_path.joinpath(*path)
        file.parent.mkdir(parents=True)
        file.write_text("text")
        labels = file_metadata(file, tmp_path / "documents")
        assert [labels["product"], labels["version"], labels["doc_type"]] == path[1:4]
        assert [notes[1], notes[2], notes[3]] == ["Product", "Version", "Document type"]
    assert files == 2
    higher = tmp_path / "documents" / "content-management" / "other.txt"
    higher.write_text("text")
    labels = file_metadata(higher, tmp_path / "documents")
    assert labels["product"] == "content-management" and labels["version"] is None and labels["doc_type"] is None


def test_the_answering_example_takes_the_route_described():
    from rag.comparison.question import parse_comparison
    from rag.dms.tags import TagCategory, TagValue
    from rag.retrieval.scope import choose_scope
    from rag.retrieval.version import choose_version, depends_on_product

    question = "How do I upgrade Content Management to 24.4?"
    versions = ["23.4", "24.4"]
    products = [TagValue(id=1, category_key="product", code="content-management", label="Content Management",
                         active=True, sort_order=0),
                TagValue(id=2, category_key="product", code="documentum", label="Documentum", active=True,
                         sort_order=1)]
    lists = [TagCategory(key="product", label="Product", builtin=True, multiple=False, values=products)]
    assert question in FLOWS["answering"].intro
    assert parse_comparison(question, versions) is None
    assert parse_comparison("What changed between 23.4 and 24.4?", versions) is not None
    scope = choose_scope(None, question, question, lists,
                         needs_product=depends_on_product(question, question, versions))
    assert (scope.labels, scope.chosen_by) == (("Content Management",), "question")
    assert choose_version(question, question, versions) == "24.4"
