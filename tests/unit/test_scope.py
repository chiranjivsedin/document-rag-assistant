"""Which products an ordinary question is searched in (rag.retrieval.scope)."""

import pytest

from rag.dms.tags import TagCategory, TagValue
from rag.generation.conversation import ConversationTurn
from rag.retrieval.scope import SearchScope, choose_scope, question_replied_to, rewrite_fits

CM, DCTM = "content-management", "documentum"


def categories(*extra, inactive=()):
    values = [(CM, "Content Management"), (DCTM, "Documentum"), *extra]
    return [TagCategory(key="product", label="Product", builtin=True, multiple=False, values=[
        TagValue(id=i, category_key="product", code=code, label=label, active=code not in inactive, sort_order=i)
        for i, (code, label) in enumerate(values)])]


def scope(question, filter_code=None, searched=None, cats=None):
    return choose_scope(filter_code, question, searched or question, cats or categories())


@pytest.mark.parametrize("question, code", [
    ("Which databases does Documentum Server 26.4 support?", DCTM),
    ("how do i upgrade content management?", CM),
    ("How do I install OpenText Documentum Content Management 26.4?", DCTM),
    ("What is new in Documentum CM?", DCTM),
    ("How do I configure Documentum D2?", DCTM),
    ("Where is the Documentum Content Server log?", DCTM),
    ("How do I install Brava for Content Management?", CM),
])
def test_one_listed_product_limits_the_search(question, code):
    found = scope(question)
    assert found.codes == (code,) and found.chosen_by == "question" and found.clarification is None


def test_two_listed_products_are_both_searched():
    found = scope("Do Documentum and Content Management both support PostgreSQL?")
    assert set(found.codes) == {CM, DCTM} and found.clarification is None


def test_three_listed_products_of_four_are_searched():
    cats = categories(("vim", "VIM"), ("exstream", "Exstream"))
    assert scope("Compare Documentum, VIM and Exstream", cats=cats).codes == (DCTM, "vim", "exstream")


@pytest.mark.parametrize("question", ["How do I reset a password?", "How do I configure Brava?",
                                      "What is Intelligent Viewing?", "How do I install Content Server?",
                                      "How do I configure Kerberos on Windows?"])
def test_no_product_named_searches_everything(question):
    assert scope(question) == SearchScope()


def test_an_unlisted_product_gets_a_question_back():
    found = scope("How do I install InfoArchive?")
    assert found.codes == ()
    assert found.clarification == (
        "I don't recognise “InfoArchive” as a product in this library, so I haven't searched for an answer. Products "
        "you can ask about: Content Management, Documentum. To ask “How do I install InfoArchive?” about one of them, "
        "reply with its name or choose it in the Product filter.")


def test_an_unlisted_product_next_to_a_listed_one_is_reported():
    found = scope("How do I move documents from InfoArchive to Documentum?")
    assert found.codes == (DCTM,) and found.unrecognised == ("InfoArchive",)


def test_the_filter_always_wins():
    found = scope("Which databases does Documentum support?", CM)
    assert (found.codes, found.chosen_by, found.overruled) == ((CM,), "filter", ("Documentum",))
    assert scope("How do I install InfoArchive?", CM).clarification is None
    assert scope("Q?", "other").labels == ("other",)


def test_a_follow_up_takes_the_product_of_the_conversation():
    found = scope("How do I upgrade it?", searched="How do I upgrade Documentum?")
    assert found.codes == (DCTM,) and found.chosen_by == "conversation"


def test_the_typed_product_beats_the_rewritten_one():
    assert scope("And for Documentum?", searched="How do I upgrade Content Management?").codes == (DCTM,)


def test_a_retired_product_can_still_be_asked_about_but_is_not_offered():
    cats = categories(inactive=(DCTM,))
    assert scope("How do I upgrade Documentum?", cats=cats).codes == (DCTM,)
    assert "about: Content Management." in scope("What is InfoArchive?", cats=cats).clarification


def test_a_reply_naming_a_product_asks_the_question_again():
    asked = scope("And that one?", searched="How do I install InfoArchive\non “Linux”?").clarification
    history = [ConversationTurn(question="And that one?", answer=asked)]
    assert question_replied_to("Documentum please", history, categories())[0] == "How do I install Documentum\non “Linux”?"
    both = question_replied_to("Documentum and Content Management", history, categories())[0]
    assert both == "How do I install Documentum and Content Management\non “Linux”?"
    assert question_replied_to("How do I install Documentum?", history, categories()) is None
    later = [*history, ConversationTurn(question="Thanks", answer="Welcome")]
    assert question_replied_to("Documentum", later, categories()) is None
    assert question_replied_to("Documentum", [], categories()) is None


def test_replying_with_another_unlisted_product_asks_back_about_that_one():
    asked = scope("How do I install InfoArchive?").clarification
    question = question_replied_to("Exstream", [ConversationTurn(question="Q", answer=asked)], categories())[0]
    assert question == "How do I install Exstream?"
    again = scope("Exstream", searched=question).clarification
    assert "“Exstream”" in again and "To ask “How do I install Exstream?”" in again


def test_with_two_unlisted_products_the_question_stays_as_it_was():
    asked = scope("How do I connect InfoArchive to Exstream?").clarification
    history = [ConversationTurn(question="Q", answer=asked)]
    assert question_replied_to("Documentum", history, categories())[0] == "How do I connect InfoArchive to Exstream?"


# --- follow-ups stay with the conversation's product ---------------------------------------------

BACKUP = "What should I back up before I do it?"


def turn(question, *products):
    return ConversationTurn(question=question, answer="An answer.", products=products)


def follow_up(question, *history, searched=None, filter_code=None):
    return choose_scope(filter_code, question, searched or question, categories(), history)


def test_a_follow_up_naming_no_product_stays_with_the_conversations():
    found = follow_up(BACKUP, turn("What are the backup requirements for Documentum?"))
    assert (found.codes, found.labels, found.chosen_by) == ((DCTM,), ("Documentum",), "conversation")


def test_the_product_named_last_counts():
    history = [turn("How do I upgrade Content Management?", CM), turn("How do I upgrade Documentum?", DCTM)]
    assert follow_up(BACKUP, *history).codes == (DCTM,)
    assert follow_up(BACKUP, *reversed(history)).codes == (CM,)


def test_a_long_conversation_keeps_its_product():
    # Only the last turns are sent: none of them names the product any more, but each says where it was searched.
    assert follow_up("And after that?", *[turn(f"Question {i}?", DCTM) for i in range(4)]).codes == (DCTM,)


def test_both_products_of_the_conversation_are_kept():
    history = turn("Do Documentum and Content Management support PostgreSQL?", DCTM, CM)
    assert follow_up("And Oracle?", history).codes == (DCTM, CM)


def test_naming_another_product_changes_it():
    history = turn("How do I upgrade Documentum?", DCTM)
    found = follow_up("How do I upgrade Content Management?", history)
    assert (found.codes, found.chosen_by) == ((CM,), "question")
    assert "InfoArchive" in follow_up("And for InfoArchive?", history).clarification


def test_the_filter_beats_the_conversation():
    found = follow_up(BACKUP, turn("How do I upgrade Documentum?", DCTM), filter_code=CM)
    assert (found.codes, found.chosen_by, found.overruled) == ((CM,), "filter", ())


def test_a_rewrite_cannot_change_the_conversations_product():
    history = turn("How do I upgrade Documentum?", DCTM)
    wrong = "What should I back up before I upgrade Content Management?"
    found = follow_up(BACKUP, history, searched=wrong)
    assert found.codes == (DCTM,)
    assert not rewrite_fits(BACKUP, wrong, found, categories())
    assert rewrite_fits(BACKUP, "What should I back up before I upgrade Documentum?", found, categories())
    assert rewrite_fits(BACKUP, "What should I back up before an upgrade?", found, categories())


def test_a_rewrite_must_keep_the_product_typed():
    typed = "How do I back up Content Management?"
    found = follow_up(typed, turn("What are the backup requirements for Documentum?", DCTM))
    assert not rewrite_fits(typed, "You must wait before backing up the full-text index.", found, categories())
    assert rewrite_fits(typed, "How do I back up Content Management 26.4?", found, categories())


def test_after_an_unlisted_product_a_follow_up_does_not_fall_back_to_an_earlier_one():
    history = [turn("How do I upgrade Documentum?", DCTM), turn("Which databases does InfoArchive support?")]
    assert "InfoArchive" in follow_up(BACKUP, *history).clarification


def test_a_conversation_without_a_product_still_searches_everything():
    assert follow_up("And on Linux?", turn("How do I reset a password?")) == SearchScope()


def test_unknown_product_codes_sent_with_the_history_are_ignored():
    assert follow_up("And on Linux?", turn("How do I reset a password?", "made-up")) == SearchScope()


# --- needs_product: the answer depends on the product, and the question names none ---

def needing(question, cats=None, **more):
    return choose_scope(None, question, question, cats or categories(), needs_product=True, **more)


def test_several_products_and_none_named_gets_a_question_back():
    found = needing("How do I upgrade to 26.4?")
    assert found.codes == () and found.clarification == (
        "Which product is your question about? Products you can ask about: Content Management, Documentum. To ask "
        "\u201cHow do I upgrade to 26.4?\u201d about one of them, reply with its name or choose it in the Product filter.")
    history = [ConversationTurn(question="How do I upgrade to 26.4?", answer=found.clarification)]
    assert question_replied_to("Documentum", history, categories())[0] == "How do I upgrade to 26.4?"


@pytest.mark.parametrize("question", ["How do I upgrade Content Server to 26.4?", "How do I upgrade Brava to 26.4?"])
def test_an_older_name_or_a_component_is_enough_not_to_ask(question):
    assert needing(question) == SearchScope()


def test_a_named_product_is_searched_without_asking():
    assert needing("How do I upgrade Documentum to 26.4?").codes == (DCTM,)


def test_with_one_active_product_nothing_is_asked():
    assert needing("How do I upgrade to 26.4?", categories(inactive=(DCTM,))) == SearchScope()


@pytest.mark.parametrize("name", ["VIM", "Vendor Invoice Management", "Capture for SAP"])
def test_the_names_of_vim_are_recognised(name):
    cats = categories(("vim", "VIM / Capture for SAP"))
    assert needing(f"How do I install {name} 26.4?", cats).codes == ("vim",)


def test_vendor_invoice_management_is_unlisted_without_vim_in_the_list():
    assert "Vendor Invoice Management" in scope("How do I install Vendor Invoice Management?").clarification


# --- a reply with a product and a version ---

VERSION_LIST = TagCategory(key="version", label="Version", builtin=True, multiple=False, values=[
    TagValue(id=100 + i, category_key="version", code=code, label=code, active=True, sort_order=i)
    for i, code in enumerate(["16.2", "22.4", "24.4", "26.4"])])


def replied(question, reply):
    cats = [*categories(), VERSION_LIST]
    asked = choose_scope(None, question, question, cats, needs_product=True).clarification
    return question_replied_to(reply, [ConversationTurn(question=question, answer=asked)], cats)


@pytest.mark.parametrize("question, reply, expected", [
    ("How do I upgrade?", "Documentum 26.4", ("How do I upgrade?", "26.4")),
    ("How do I upgrade from 16.2 to 24.4?", "Documentum 26.4", ("How do I upgrade from 16.2 to 26.4?", "26.4")),
    ("What is new in 24.4?", "Documentum version 26.4, please", ("What is new in 26.4?", "26.4")),
    ("What is new in 24.4?", "I meant Content Management CE 26.4", ("What is new in 26.4?", "26.4")),
    ("What is new in 24.4?", "Documentum 24.4", ("What is new in 24.4?", None)),
    # the version it comes from: the question's target stays
    ("How do I upgrade from 16.2 to 24.4?", "Documentum 16.2", ("How do I upgrade from 16.2 to 24.4?", None)),
    ("How do I upgrade from 16.2 to 24.4?", "Documentum", ("How do I upgrade from 16.2 to 24.4?", None)),
])
def test_a_reply_may_choose_the_version_too(question, reply, expected):
    assert replied(question, reply) == expected


@pytest.mark.parametrize("reply", ["26.4", "Documentum 26.4 on Linux", "What is new in Documentum 26.4?",
                                   "Documentum 19.4", "Documentum 24.4 and 26.4"])
def test_anything_else_is_not_read_as_a_reply(reply):
    assert replied("How do I upgrade?", reply) is None
