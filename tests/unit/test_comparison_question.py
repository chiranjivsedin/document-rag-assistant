import pytest

from rag.comparison.question import ComparisonQuery, looks_like_comparison, parse_comparison

VERSIONS = ["16.0", "16.2", "16.4", "20.2", "23.1", "24.4", "25.1", "26.4"]


@pytest.mark.parametrize("question", [
    "difference between 16.2 and 24.4",
    "what changed from 16.2 to 24.4?",
    "24.4 vs 16.2",
    "24.4 versus 16.2",
    "how do 16.2 and 24.4 differ",
    "what changed between 16.2 and 24.4.",
    "what changed from 16.2 to 24.4.",
])
def test_two_versions_with_comparison_wording(question):
    query = parse_comparison(question, VERSIONS)
    assert query is not None
    assert (query.low, query.high) == ("16.2", "24.4")


def test_since_runs_to_the_latest_version():
    query = parse_comparison("what's new since 23.1", VERSIONS)
    assert (query.low, query.high) == ("23.1", "26.4")
    assert query.only is None  # "what's new since X" means "what changed since X"


def test_after_runs_to_the_latest_version():
    query = parse_comparison("what changed after 25.1?", VERSIONS)
    assert (query.low, query.high) == ("25.1", "26.4")


def test_since_the_latest_version_is_not_a_comparison():
    assert parse_comparison("what changed since 26.4", VERSIONS) is None


def test_order_uses_numeric_sort_not_string_order():
    query = parse_comparison("difference between 20.2 and 16.4", VERSIONS)
    assert (query.low, query.high) == ("16.4", "20.2")


def test_topic_keeps_the_rest_of_the_question():
    query = parse_comparison("Smart View changes between 23.1 and 24.4", VERSIONS)
    assert "Smart View" in query.topic
    assert "23.1" not in query.topic and "24.4" not in query.topic
    assert query.topic == "Smart View changes"


def test_removed_only():
    query = parse_comparison("what was removed between 16.2 and 24.4", VERSIONS)
    assert query.only == "removed"
    assert parse_comparison("what was discontinued from 16.2 to 24.4", VERSIONS).only == "removed"
    assert parse_comparison("what was dropped from 16.2 to 24.4", VERSIONS).only == "removed"
    assert parse_comparison("what is no longer supported from 16.2 to 24.4", VERSIONS).only == "removed"


def test_new_only_needs_explicit_new_features():
    query = parse_comparison("new features between 16.2 and 24.4", VERSIONS)
    assert query.only == "new"
    assert parse_comparison("what's new between 16.2 and 24.4", VERSIONS).only is None


def test_removed_and_new_together_is_not_only():
    assert parse_comparison("new features and removed ones between 16.2 and 24.4", VERSIONS).only is None


def test_plain_comparison_has_no_only():
    assert parse_comparison("difference between 16.2 and 24.4", VERSIONS).only is None


def test_two_versions_without_comparison_wording_is_not_a_comparison():
    assert parse_comparison("16.2 and 24.4 release notes", VERSIONS) is None


@pytest.mark.parametrize("question", [
    "what is new in 24.4",
    "16.2",
    "compare 116.2 and 24.4",
    "difference between 16.2.4 and 24.4",
    "difference between 24.4 and 24.4",
    "",
])
def test_not_a_comparison(question):
    assert parse_comparison(question, VERSIONS) is None


@pytest.mark.parametrize("question", [
    "How do I upgrade from 16.2 to 24.4?",
    "How do I upgrade Content Management from 16.2 to 24.4?",
    "What are the steps to migrate from 16.2 to 24.4?",
    "Can I upgrade directly from 16.2 to 24.4?",
    "What is the upgrade path from 16.2 to 24.4?",
    "How to upgrade 16.2 to 24.4",
    "How do I upgrade to a new server from 16.2 to 24.4?",
    "upgrade from 16.2 to 24.4",
    "Which Java version is required when upgrading Content Management from 23.4 to 24.4?",
    "Is a direct upgrade of Content Management from 23.4 to 24.4 supported?",
    "Which services must be stopped when upgrading Content Management from 23.4 to 24.4?",
    "How long does the migration from 16.2 to 24.4 take?",
])
def test_upgrade_instructions_are_not_a_comparison(question):
    assert parse_comparison(question, VERSIONS) is None
    assert not looks_like_comparison(question)


@pytest.mark.parametrize("question", [
    "What changed from 16.2 to 24.4?",
    "What changes should I expect when I upgrade from 16.2 to 24.4?",
    "What is no longer supported after upgrading from 16.2 to 24.4?",
    "What new security features do we get when upgrading from 16.2 to 24.4?",
    "How do I find out what's new when I upgrade from 16.2 to 24.4?",
    "Which features are removed if we upgrade from 16.2 to 24.4, and can we keep them?",
    "How do 16.2 and 24.4 differ?",
    "What is deprecated in the upgrade process from 16.2 to 24.4?",
])
def test_asking_what_changed_stays_a_comparison(question):
    query = parse_comparison(question, VERSIONS)
    assert (query.low, query.high) == ("16.2", "24.4")


def test_unknown_version_is_not_a_comparison():
    assert parse_comparison("16.3 vs 24.4", VERSIONS) is None


def test_incidental_numbers_are_ignored():
    for q in ["Difference between 16.2 and 24.4 on Office 2.0", "16.2 vs 24.4 with Java 17.1"]:
        query = parse_comparison(q, VERSIONS)
        assert (query.low, query.high) == ("16.2", "24.4")


def test_since_needs_a_change_cue():
    assert parse_comparison("What happens after 24.4 is installed?", VERSIONS) is None
    assert parse_comparison("what changed after 24.4?", VERSIONS).low == "24.4"


def test_bare_x_to_y_needs_a_change_cue():
    assert parse_comparison("How do I install 24.4 to 16.2 server?", VERSIONS) is None
    query = parse_comparison("what changed 16.2 to 24.4", VERSIONS)
    assert (query.low, query.high) == ("16.2", "24.4")


def test_stray_to_between_versions_is_not_a_comparison():
    assert parse_comparison("move 16.2 data to the 24.4 server", VERSIONS) is None


def test_other_shapes():
    for q in ["compare 16.2 with 24.4", "24.4 compared to 16.2", "differences between v16.2 and v24.4"]:
        query = parse_comparison(q, VERSIONS)
        assert (query.low, query.high) == ("16.2", "24.4"), q


def test_topic_drops_dangling_filler():
    assert parse_comparison("What is new in 24.4 compared to 16.2", VERSIONS).topic == "What is new"
    assert parse_comparison("CE 16.2 vs CE 24.4", VERSIONS).topic == "CE"


def test_result_is_a_frozen_dataclass():
    query = parse_comparison("24.4 vs 16.2", VERSIONS)
    assert isinstance(query, ComparisonQuery)
    with pytest.raises(Exception):
        query.low = "x"


@pytest.mark.parametrize("question", [
    "difference between 16.2 and 24.4", "24.4 vs 16.2", "what's new since 23.1", "what changed 16.2 to 24.4",
    "16.3 vs 24.4",  # the shape, before the versions are checked against the master list
])
def test_looks_like_comparison_without_the_version_list(question):
    assert looks_like_comparison(question)


@pytest.mark.parametrize("question", [
    "What is deprecated?", "What is the release date of 2.0?", "what is new in 24.4",
    "move 16.2 data to the 24.4 server", "What happens after 24.4 is installed?", "",
])
def test_ordinary_questions_do_not_look_like_comparisons(question):
    assert not looks_like_comparison(question)
