"""Which product a version comparison is about (rag.comparison.product)."""

import pytest

from rag.comparison.product import choose_product
from rag.dms.tags import TagCategory, TagValue

CM, DCTM = ("content-management", "Content Management"), ("documentum", "Documentum")
OWN_WORDS = {"smart", "view", "facets", "oracle", "integration"}


def products(*values, retired=()):
    listed = [TagValue(id=i, category_key="product", code=code, label=label, active=code not in retired, sort_order=i)
              for i, (code, label) in enumerate(values, 1)]
    return [TagCategory(key="product", label="Product", builtin=True, multiple=False, values=listed)]


def choose(typed, values=(CM, DCTM), filter_code=None, searched=None, own=OWN_WORDS, retired=()):
    return choose_product(filter_code, typed, searched or typed, products(*values, retired=retired), lambda code: own)


@pytest.mark.parametrize("question", [
    "What changed in Documentum between 22.4 and 24.4?",
    "WHAT CHANGED IN DOCUMENTUM SINCE 22.4?",
    "documentum's changes from 22.4 to 24.4",
])
def test_the_product_named_in_the_question(question):
    assert choose(question).code == "documentum"


@pytest.mark.parametrize("name", ["Content Management", "content-management", "content  management"])
def test_a_label_or_code_is_found_whatever_its_case_and_hyphens(name):
    assert choose(f"What changed in {name} since 22.4?").code == "content-management"


def test_the_longest_name_wins_where_names_overlap():
    question = "What changed in Documentum D2 since 22.4?"
    assert choose(question, values=(CM, DCTM, ("d2", "Documentum D2"))).code == "d2"
    unlisted = choose(question)  # D2 isn't listed here: it is not Documentum
    assert unlisted.code is None and "\u201cDocumentum D2\u201d" in unlisted.clarification


def test_the_filter_wins_and_says_what_it_overrules():
    choice = choose("What changed in Documentum and InfoArchive since 22.4?", filter_code="content-management")
    assert (choice.code, choice.label) == CM
    assert choice.overrides == ("Documentum", "InfoArchive")
    assert choose("What changed in Documentum since 22.4?", filter_code="documentum").overrides == ()


@pytest.mark.parametrize("question", ["What changed in Content Management and Documentum since 22.4?",
                                      "What changed in Documentum and InfoArchive since 22.4?"])
def test_two_products_ask_which_one(question):
    choice = choose(question)
    assert choice.code is None and choice.reason == "several"
    assert "Documentum" in choice.clarification


def test_no_product_asks_when_several_are_active():
    choice = choose("What changed between 22.4 and 24.4?")
    assert choice.reason == "none"
    assert "Content Management, Documentum" in choice.clarification


def test_no_product_uses_the_only_active_one():
    question = "What changed between 22.4 and 24.4?"
    assert choose(question, values=(CM,)).code == "content-management"
    assert choose(question, retired=("content-management",)).code == "documentum"


def test_no_product_and_none_active_asks():
    assert choose("What changed since 22.4?", values=(CM,), retired=("content-management",)).clarification


@pytest.mark.parametrize("question, name", [
    ("What changed in InfoArchive between 22.4 and 24.4?", "InfoArchive"),
    ("what changed in infoarchive since 22.4?", "InfoArchive"),
    ("What changed in xECM since 22.4?", "xECM"),
    ("What changed in Foobar between 22.4 and 24.4?", "Foobar"),
    ("what changed in the foobar since 22.4?", "foobar"),
    ("Foobar changes from 22.4 to 24.4", "Foobar"),
    ("differences in search for foobar 22.4 to 24.4", "foobar"),
])
def test_an_unrecognised_product_never_gets_the_only_active_one(question, name):
    choice = choose(question, values=(CM,), own=OWN_WORDS | {"search"})
    assert choice.code is None and choice.reason == "unrecognised"
    assert f"\u201c{name}\u201d" in choice.clarification


@pytest.mark.parametrize("question", [
    "What changed in Smart View between 22.4 and 24.4?",
    "Which Oracle versions were dropped since 22.4?",
    "What's new in Facet since 22.4?",  # singular of a word in the notes
    "Upgrading from CE 22.4 to CE 24.4: is anything removed?",
    "WHAT CHANGED BETWEEN 22.4 AND 24.4?",
    "What changed in the REST API since 22.4?",  # an area's name
])
def test_parts_of_the_product_are_not_taken_for_another_product(question):
    assert choose(question, values=(CM,)).code == "content-management"


def test_a_former_name_beside_its_product_is_part_of_it():
    assert choose("What changed in Content Server for Content Management since 22.4?").code == "content-management"


def test_the_typed_product_beats_the_rewritten_one():
    rewritten = "What changed in Content Management between 22.4 and 24.4?"
    assert choose("What changed in Documentum between 22.4 and 24.4?", searched=rewritten).code == "documentum"
    assert choose("And InfoArchive since 22.4?", searched=rewritten).reason == "unrecognised"
    assert choose("And in Foobar since 22.4?", searched=rewritten).reason == "unrecognised"


def test_the_rewritten_product_counts_when_the_typed_question_names_none():
    assert choose("And since 22.4?", searched="What changed in Documentum since 22.4?").code == "documentum"


def test_the_changes_are_read_only_to_check_a_name():
    def fail(code):
        raise AssertionError("not needed")
    for question in ("What changed between 22.4 and 24.4?", "What changed in Content Management since 22.4?"):
        assert choose_product(None, question, question, products(CM), fail).code == "content-management"
