"""scripts/score_retrieval.py: what counts as the right passage, and its command-line options."""

import importlib.util
from pathlib import Path

from langchain_core.documents import Document

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "score_retrieval.py"


def load_script():
    spec = importlib.util.spec_from_file_location("score_retrieval_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


score = load_script()
ITEM = {"id": "q1", "question": "How long until a session ends?", "guide": "Security Hardening",
        "markers": ["session ends after 30 minutes"]}


def passage(text, source="acme/1.0/security-guide/Security Hardening Guide.pdf"):
    return Document(page_content=text, metadata={"source": source})


def test_the_right_passage_is_from_the_guide_and_holds_a_marker():
    assert score.is_right(passage("Section: 3\nThe session ends after 30 minutes."), ITEM)


def test_spacing_case_and_curly_quotes_are_ignored():
    item = {**ITEM, "markers": ["Don't include user names"]}
    assert score.is_right(passage("Select  DON’T include\nuser names here."), item)


def test_the_marker_in_another_guide_does_not_count():
    assert not score.is_right(passage("The session ends after 30 minutes.", "acme/1.0/admin-guide/Admin.pdf"), ITEM)


def test_the_guide_without_the_marker_does_not_count():
    assert not score.is_right(passage("Sessions are configured on the server."), ITEM)


def test_options():
    args = score.parse_args(["set.json", "--set", "HYBRID_SEARCH=false", "--set", "VECTOR_TABLE=t", "--no-version",
                             "--label", "x"])
    assert args.overrides == {"HYBRID_SEARCH": "false", "VECTOR_TABLE": "t"}
    assert args.no_version and args.label == "x"
    assert score.parse_args(["set.json"]).overrides == {}
