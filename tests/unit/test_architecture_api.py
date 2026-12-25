"""GET /architecture: administrators only, and its text points at things that exist."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.api.architecture import FLOWS, OVERVIEW
from rag.config import get_settings

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag"})
COMPONENTS = [component for layer in OVERVIEW.layers for component in layer.components]
STEPS = [step for flow in FLOWS for step in flow.steps]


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


def test_every_component_is_explained_and_its_files_exist():
    for flow in FLOWS:
        assert len({step.id for step in flow.steps}) == len(flow.steps) and flow.safeguards
    assert all(step.example for step in STEPS)
    ids = [component.id for component in COMPONENTS]
    assert len(set(ids)) == len(ids)
    for component in COMPONENTS + STEPS:
        assert all([component.what, component.why, component.how, component.receives, component.produces]), component.id
        assert component.files and all((ROOT / file).is_file() for file in component.files), component.id
    for component in COMPONENTS:
        assert all(connection.to in ids and connection.to != component.id for connection in component.connections)


def test_every_component_is_connected():
    linked = {c.id for c in COMPONENTS if c.connections} | {link.to for c in COMPONENTS for link in c.connections}
    assert linked == {component.id for component in COMPONENTS}


def test_the_numbers_in_the_text_match_the_code():
    from rag.config import DEFAULT_PASSAGES
    from rag.generation.conversation import MAX_TURNS

    text = OVERVIEW.model_dump_json()
    assert f"{DEFAULT_PASSAGES['anthropic']} with Claude or {DEFAULT_PASSAGES['ollama']} with Ollama" in text
    assert f"up to {MAX_TURNS} earlier turns" in text and f"last {MAX_TURNS} answered turns" in text
    assert f"about {get_settings({}).chunk_size:,} characters" in text


def test_the_flows_numbers_match_the_code():
    from rag.config import DEFAULT_PASSAGES
    from rag.generation.conversation import MAX_TURNS
    from rag.retrieval.search import CANDIDATES_PER_RESULT

    defaults = get_settings({})
    ingestion, answering = (flow.model_dump_json() for flow in FLOWS)
    assert f"about {defaults.chunk_size:,} characters" in ingestion and f"up to {defaults.chunk_overlap}" in ingestion
    assert f"{defaults.max_upload_mb} MB" in ingestion
    assert CANDIDATES_PER_RESULT == 4 and "four times" in answering
    passages = DEFAULT_PASSAGES["anthropic"]
    assert f"up to {passages * CANDIDATES_PER_RESULT} passages" in answering
    assert f"[1] to [{passages}]" in answering and f"best {passages} passages" in answering
    assert f"{passages} passages are kept with Claude and {DEFAULT_PASSAGES['ollama']} with Ollama" in answering
    assert f"Up to {MAX_TURNS} earlier turns" in answering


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
    assert question in FLOWS[1].intro
    assert parse_comparison(question, versions) is None
    assert parse_comparison("What changed between 23.4 and 24.4?", versions) is not None
    scope = choose_scope(None, question, question, lists,
                         needs_product=depends_on_product(question, question, versions))
    assert (scope.labels, scope.chosen_by) == (("Content Management",), "question")
    assert choose_version(question, question, versions) == "24.4"
