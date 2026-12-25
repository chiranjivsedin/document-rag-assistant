"""Comparison questions in a conversation that are read by rule, without a rewrite (rag.comparison.followup)."""

import pytest

from rag.comparison.followup import keeps_versions, may_be_direct, read_directly, reply_hint
from rag.dms.tags import TagCategory, TagValue
from rag.generation.conversation import ConversationTurn

VERSIONS = ["16.2", "22.4", "23.4", "24.4", "25.4", "26.2", "26.4"]
CATEGORIES = [TagCategory(key="product", label="Product", builtin=True, multiple=False, values=[
    TagValue(id=1, category_key="product", code="content-management", label="Content Management", active=True,
             sort_order=1),
    TagValue(id=2, category_key="product", code="documentum", label="Documentum", active=True, sort_order=2)])]
ASKED = "Which product do you want to compare? " + reply_hint("24.4", "26.4")


def read(question, *history):
    return read_directly(question, [ConversationTurn(question=q, answer=a) for q, a in history], VERSIONS, CATEGORIES)


def test_a_complete_comparison_keeps_its_own_versions_and_product():
    direct = read("What changed in Documentum between 25.4 and 26.4?",
                  ("What changed in Content Management between 26.2 and 26.4?", "Product: Content Management."))
    assert (direct.query.low, direct.query.high, direct.shown) == ("25.4", "26.4", None)
    assert direct.typed == "What changed in Documentum between 25.4 and 26.4?"


def test_a_complete_comparison_without_a_product_is_about_the_last_one_named():
    direct = read("What changed between 22.4 and 23.4?",
                  ("What changed in Content Management since 25.4?", "x"),
                  ("What changed in Documentum since 25.4?", "x"), ("Thanks, and what else?", "x"))
    assert direct.context == "What changed in Documentum since 25.4?"


@pytest.mark.parametrize("question", ["What changed in it between 22.4 and 24.4?",
                                      "Is that new compared with 22.4, or since 24.4?",
                                      "And since 22.4?", "How do I install Documentum?", "Why?"])
def test_a_question_that_needs_the_conversation_is_not_read_directly(question):
    assert read(question, ("What changed in Documentum search since 25.4?", "x")) is None


def test_that_starting_a_clause_does_not_refer_back():
    assert read("Which features that were removed between 22.4 and 24.4 had a replacement?", ("Q", "A"))


@pytest.mark.parametrize("reply", ["Documentum", "documentum.", "For Documentum, please", "I'd like Documentum",
                                   "I meant the Documentum one"])
def test_a_reply_naming_the_product_continues_the_question(reply):
    direct = read(reply, ("What changed in search between 24.4 and 26.4?", ASKED))
    assert (direct.query.low, direct.query.high) == ("24.4", "26.4")
    assert "search" in direct.query.topic
    assert direct.typed == reply
    assert direct.shown.lower() == ("Documentum: What changed in search between 24.4 and 26.4?").lower()


def test_a_reply_may_repeat_one_of_the_versions_compared():
    direct = read("Documentum 26.4", ("What changed in search between 24.4 and 26.4?", ASKED))
    assert (direct.query.low, direct.query.high) == ("24.4", "26.4")
    assert direct.shown == "Documentum: What changed in search between 24.4 and 26.4?"
    # Another version may mean a different range: not decided by rule.
    assert read("Documentum 25.4", ("What changed in search between 24.4 and 26.4?", ASKED)) is None


def test_the_reply_replaces_the_products_first_named():
    direct = read("Documentum", ("What changed in Content Management and InfoArchive between 24.4 and 26.4?", ASKED))
    assert direct.shown == "Documentum: What changed between 24.4 and 26.4?"
    assert "Content Management" not in direct.query.topic


def test_a_reply_after_a_second_clarification_keeps_the_first_question():
    direct = read("Documentum", ("What was removed in search between 24.4 and 26.4?", ASKED), ("InfoArchive", ASKED))
    assert "search" in direct.query.topic and direct.query.only == "removed"


def test_the_versions_come_from_the_clarification_when_the_question_had_none():
    direct = read("Documentum", ("And InfoArchive between those versions?", ASKED))
    assert (direct.query.low, direct.query.high) == ("24.4", "26.4")


def test_a_product_name_alone_is_no_comparison_without_a_clarification():
    assert read("Documentum", ("What is Content Management?", "A document system.")) is None
    assert read("Documentum", ("What changed between 24.4 and 26.4?", ASKED), ("Thanks", "You're welcome.")) is None


def test_another_question_after_a_clarification_is_left_alone():
    assert read("How do I install Documentum on Linux?", ("What changed between 24.4 and 26.4?", ASKED)) is None


def test_ordinary_questions_never_need_the_lists():
    assert not may_be_direct("How do I install Documentum?", [ConversationTurn(question="Hi", answer="Hello")])


def test_a_rewrite_must_keep_the_versions_the_question_states():
    question = "What changed in it between 25.4 and 26.4?"
    assert keeps_versions(question, "What changed in search between 25.4 and 26.4?", VERSIONS)
    assert not keeps_versions(question, "What changed in search between 26.2 and 26.4?", VERSIONS)
    assert not keeps_versions(question, "What changed in search?", VERSIONS)
    assert keeps_versions("And since 22.4?", "What changed since 22.4?", VERSIONS)
