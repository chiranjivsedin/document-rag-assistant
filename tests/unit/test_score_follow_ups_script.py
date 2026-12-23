"""scripts/score_follow_ups.py: scoring, the call and cost limits, and the shipped test set's shape."""

import importlib.util
import json
from pathlib import Path

from langchain_core.messages import AIMessage

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "score_follow_ups.py"
TEST_SET = ROOT / "tests" / "data" / "follow_ups.json"


def load_script():
    spec = importlib.util.spec_from_file_location("score_follow_ups_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


score = load_script()


class FakeModel:
    """Replies with `reply` and the given token usage; counts its calls."""

    def __init__(self, reply="What is deprecated in Content Management 23.4?", usage=(1000, 100)):
        self.reply, self.usage, self.calls = reply, usage, 0

    def invoke(self, messages):
        self.calls += 1
        return AIMessage(content=self.reply, usage_metadata={"input_tokens": self.usage[0],
                                                             "output_tokens": self.usage[1],
                                                             "total_tokens": sum(self.usage)})


def run(tmp_path, monkeypatch, fake, *args, test_set=None):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("REWRITE_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("LLM_MODEL", "claude-opus-5-5")
    monkeypatch.setattr(score, "get_rewrite_model", lambda settings: fake)
    out = tmp_path / "results.json"
    path = test_set or TEST_SET
    assert score.main([str(path), "--out", str(out), *args]) == 0
    return json.loads(out.read_text(encoding="utf-8"))


def test_the_searched_question_must_hold_every_group_and_none_of_the_excluded_words():
    expect = {"contains": [["23.4"], ["deprecat"]], "excludes": ["24.4"], "rewritten": True}
    assert score.check("What is deprecated in 23.4?", True, expect) == []
    assert score.check("What is deprecated in 23.4 and 24.4?", True, expect) == ["should not contain '24.4'"]
    assert score.check("And in 23.4?", False, expect) == ["missing one of ['deprecat']", "should have been rewritten"]


def test_a_comparison_must_be_one_the_app_recognises():
    versions = ["22.4", "23.4", "24.4"]
    assert score.check("What changed between 22.4 and 24.4?", True, {"comparison": True}, versions) == []
    assert score.check("How does 24.4 stack up against what 22.4 had?", True, {"comparison": True}, versions) == [
        "should be recognised as a version comparison"]
    assert score.check("What changed between 23.4 and 24.4?", True, {"comparison": False}, versions) == [
        "should not become a version comparison"]


def test_a_run_scores_each_expected_turn_with_the_conversation_before_it(tmp_path, monkeypatch):
    results = run(tmp_path, monkeypatch, FakeModel(), "--only", "version-switch")
    assert [r["question"] for r in results] == ["And in 23.4?", "What replaces the HTML editor?"]
    assert results[0]["searched"] == "What is deprecated in Content Management 23.4?"
    assert results[0]["problems"] == []


def test_the_run_stops_at_the_call_limit(tmp_path, monkeypatch):
    fake = FakeModel()
    results = run(tmp_path, monkeypatch, fake, "--max-calls", "3")
    assert fake.calls == 3 and len(results) == 3


def test_the_run_stops_at_the_cost_limit(tmp_path, monkeypatch):
    # Haiku: 1M input tokens cost $0.10, so each call here costs $0.10 and $0.25 allows three.
    fake = FakeModel(usage=(1_000_000, 0))
    run(tmp_path, monkeypatch, fake, "--max-dollars", "0.25")
    assert fake.calls == 3


def test_the_shipped_test_set_is_well_formed():
    data = json.loads(TEST_SET.read_text(encoding="utf-8"))
    ids = [c["id"] for c in data["conversations"]]
    assert len(ids) == len(set(ids)) >= 10
    scored = [t for c in data["conversations"] for t in c["turns"] if "expect" in t]
    assert len(scored) <= 40  # fits the default call limit
    for conversation in data["conversations"]:
        assert "expect" not in conversation["turns"][0]  # a first question has nothing to rewrite
        for turn in conversation["turns"]:
            assert set(turn.get("expect", {})) <= {"contains", "excludes", "rewritten", "comparison"}
