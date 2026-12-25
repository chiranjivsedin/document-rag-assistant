"""Which version an ordinary question is searched in (rag.retrieval.version)."""

import pytest

from rag.retrieval.version import choose_version, depends_on_product

VERSIONS = ["16.2", "20.2", "21.3", "22.3", "22.4", "24.4", "26.2", "26.4"]


def version(question, searched=None):
    return choose_version(question, searched or question, VERSIONS)


@pytest.mark.parametrize("question, expected", [
    ("What is deprecated in Content Management 24.4?", "24.4"),
    ("what is new in v22.3", "22.3"),
    ("How do I install OpenText Content Management CE 24.4?", "24.4"),
    ("Is 24.4 supported on Windows? I run 24.4.", "24.4"),
    ("How do I install Capture for SAP 26.4?", "26.4"),
    ("How do I install Content Management 24.4 on Oracle 21.3?", "24.4"),
    ("What should I check after upgrading to 24.4?", "24.4"),
])
def test_the_one_version_named(question, expected):
    assert version(question) == expected


@pytest.mark.parametrize("question", [
    "How do I install Content Management?",
    "What is new in 19.4?",  # not in the list
    "How do I apply update 24.4.1?",
    "Do 22.4 and 24.4 both support PostgreSQL?",
    "Does Content Management support PostgreSQL 16.2?",
    "Is Oracle Database 21.3 supported?",
    "What does section 20.2 say?",
    "Is this available since 22.4?",
    "Which databases are supported before Content Management 22.4?",
    "Is this supported in 22.4 or later?",
    "Is this supported in 22.4+?",
])
def test_no_single_version_searches_all(question):
    assert version(question) is None


@pytest.mark.parametrize("question, expected", [
    ("How do I upgrade Content Management from 24.4 to 26.4?", "26.4"),
    ("How do I upgrade Content Management 24.4 to Content Management 26.4?", "26.4"),
    ("How to migrate to 26.4 from 22.4?", "26.4"),
    ("What are the steps to upgrade to 26.4?", "26.4"),
    ("How do I upgrade from 24.4?", None),  # its target isn't said: 24.4's own guides are the wrong ones
    ("Can I upgrade both 22.4 and 24.4?", None),
])
def test_an_upgrade_is_about_the_version_it_goes_to(question, expected):
    assert version(question) == expected


def test_a_follow_up_uses_its_complete_question_only_without_a_version_of_its_own():
    assert version("How do I configure it?", "How do I configure Smart View in 24.4?") == "24.4"
    assert version("And in 22.3?", "What is deprecated in 22.3 compared with 24.4?") == "22.3"


@pytest.mark.parametrize("question, expected", [
    ("What is new in 24.4?", True),
    ("Do 22.4 and 24.4 both support PostgreSQL?", True),
    ("How do I upgrade?", True),
    ("How do I configure SSO?", False),
    ("How do I connect to PostgreSQL 16.2?", False),
])
def test_a_version_or_an_upgrade_depends_on_the_product(question, expected):
    assert depends_on_product(question, question, VERSIONS) is expected


def test_no_list_means_no_version():
    assert choose_version("What is new in 24.4?", "What is new in 24.4?", []) is None
