"""Rewriting a follow-up question into a complete one (rag.generation.rewrite)."""

from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from rag.generation.conversation import ConversationTurn
from rag.generation.rewrite import condense

HISTORY = [ConversationTurn(question="What is deprecated in Documentum 24.4?",
                            answer="The Classic Desktop client is deprecated in 24.4 [1]. Use Smart View [2].")]
PRODUCTS = ["Documentum", "InfoArchive", "Content Management", "content-management"]


class Recording(BaseChatModel):
    """Replies with `reply` (or raises `error`) and keeps every prompt it was sent."""

    reply: str = ""
    error: Exception | None = None
    prompts: list[list[BaseMessage]] = []

    @property
    def _llm_type(self) -> str:
        return "recording"

    def _generate(self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None,
                  **kwargs: Any) -> ChatResult:
        self.prompts.append(messages)
        if self.error is not None:
            raise self.error
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.reply))])


def model(reply: str = "", error: Exception | None = None) -> Recording:
    return Recording(reply=reply, error=error, prompts=[])


def test_a_follow_up_becomes_a_complete_question():
    result = condense("And in 23.4?", HISTORY, model("What is deprecated in Documentum 23.4?"), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == ("What is deprecated in Documentum 23.4?", True, None)


def test_a_first_question_is_never_sent_to_the_model():
    chat = model("should not be used")
    result = condense("What is deprecated?", [], chat, PRODUCTS)
    assert (result.question, result.rewritten) == ("What is deprecated?", False)
    assert chat.prompts == []


def test_the_prompt_holds_the_conversation_without_citations_and_the_question():
    chat = model("What replaces the Classic Desktop client in Documentum 24.4?")
    condense("What replaces it?", HISTORY, chat, PRODUCTS)
    [messages] = chat.prompts
    text = "\n".join(str(m.content) for m in messages)
    assert "What is deprecated in Documentum 24.4?" in text
    assert "The Classic Desktop client is deprecated in 24.4. Use Smart View." in text  # [1], [2] taken out
    assert "What replaces it?" in text
    assert "Do not answer" in text


def test_the_prompt_asks_for_comparisons_in_the_wording_the_app_recognises():
    # "How does that compare with 22.4?" must come back as a comparison rag.comparison.question recognises, or it
    # is searched as an ordinary question instead of answered from the prepared release-note changes.
    chat = model("What changed between 22.4 and 24.4?")
    condense("How does that compare with 22.4?", HISTORY, chat, PRODUCTS)
    system = str(chat.prompts[0][0].content)
    assert "What changed between" in system


@pytest.mark.parametrize("reply, expected", [
    ('"What is deprecated in Documentum 23.4?"', "What is deprecated in Documentum 23.4?"),
    ("Standalone question: What is deprecated in Documentum 23.4?", "What is deprecated in Documentum 23.4?"),
    ("  What is deprecated in Documentum 23.4?  \n", "What is deprecated in Documentum 23.4?"),
])
def test_quotes_labels_and_spaces_around_the_rewrite_are_removed(reply, expected):
    assert condense("And in 23.4?", HISTORY, model(reply), PRODUCTS).question == expected


@pytest.mark.parametrize("reply", ["How do I install InfoArchive?", "how do i install infoarchive", "  How do I install InfoArchive? "])
def test_a_complete_question_coming_back_unchanged_is_not_a_rewrite(reply):
    result = condense("How do I install InfoArchive?", HISTORY, model(reply), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == ("How do I install InfoArchive?", False, "unchanged")


@pytest.mark.parametrize("chat, reason", [
    (model(error=TimeoutError("slow")), "failed"),
    (model(error=RuntimeError("model gone")), "failed"),
    (model(""), "empty"),
    (model("   "), "empty"),
    (model("What is deprecated in Documentum 23.4?\nThe user wants the 23.4 list."), "not one line"),
    (model("What is deprecated in Documentum 23.4 " + "and more " * 60 + "?"), "too long"),
])
def test_any_problem_keeps_the_original_question(chat, reason):
    result = condense("And in 23.4?", HISTORY, chat, PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == ("And in 23.4?", False, reason)


def test_a_version_from_nowhere_rejects_the_rewrite():
    # 25.2 is in neither the question nor the conversation: the model made it up.
    result = condense("And the one after?", HISTORY, model("What is deprecated in Documentum 25.2?"), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == ("And the one after?", False, "invented version")


def test_a_product_from_nowhere_rejects_the_rewrite():
    result = condense("What replaces it?", HISTORY, model("What replaces Classic Desktop in InfoArchive 24.4?"),
                      PRODUCTS)
    assert (result.rewritten, result.reason) == (False, "invented product")


def test_a_rewrite_never_replaces_the_product_the_question_names():
    question = "What changed in InfoArchive between 24.4 and 25.2?"  # "between" lets the conversation in
    result = condense(question, HISTORY, model("What changed in Documentum between 24.4 and 25.2?"), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == (question, False, "replaced the question's product")


def test_a_product_named_in_the_question_wins_over_the_conversation():
    # A new topic: the question names InfoArchive, so Documentum (and its version) must not be attached to it.
    result = condense("How do I install InfoArchive?", HISTORY,
                      model("How do I install InfoArchive with Documentum 24.4?"), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == (
        "How do I install InfoArchive?", False, "kept the question's product")


def test_a_version_named_in_the_question_wins_over_the_conversation():
    result = condense("What is new in 26.4?", HISTORY, model("What is new in Documentum 24.4 and 26.4?"), PRODUCTS)
    assert (result.rewritten, result.reason) == (False, "kept the question's version")


def test_asking_whether_it_is_the_same_elsewhere_may_name_both_products():
    # "the same" relates the question to the conversation, like "compared with": both products belong in it.
    history = [ConversationTurn(question="What is the default session timeout in Content Management 24.4?",
                                answer="The default session timeout is 30 minutes [1].")]
    rewrite = "Is the default session timeout in Documentum the same as in Content Management 24.4?"
    result = condense("Is it the same in Documentum?", history, model(rewrite), PRODUCTS)
    assert (result.question, result.rewritten) == (rewrite, True)


def test_product_names_match_whole_words_only_and_ignore_case():
    # "documentum" in lower case is the same product; "VIM" must not match inside "vimeo".
    products = ["Documentum", "VIM"]
    result = condense("And in 23.4?", HISTORY, model("what is deprecated in documentum 23.4 (see the vimeo demo)?"),
                      products)
    assert result.rewritten is True


def test_versions_compare_as_written_numbers():
    # "24.4" in the conversation also allows "24.4.1"? No: a more precise version is still new information.
    result = condense("And the patch?", HISTORY, model("What is deprecated in Documentum 24.4.1?"), PRODUCTS)
    assert (result.rewritten, result.reason) == (False, "invented version")


def test_works_with_any_langchain_chat_model():
    result = condense("And in 23.4?", HISTORY, FakeListChatModel(responses=["What is deprecated in Documentum 23.4?"]))
    assert result.rewritten is True


# --- replies that are no question, and what is searched instead ----------------------------------

INSTALL = ConversationTurn(
    question="How do I install Content Management 26.2?",
    answer="To install Content Management 26.2, you must follow the steps in the installation guide [1].")
# What gemma3:4b replied to "What are the prerequisites?" after INSTALL: the earlier answer, not a question.
ANSWER_REPEATED = (
    "To install Content Management 26.2, you must stop all Content Server services, create a backup of the system "
    "before applying the patch, unpack the patch and place the package in OTHOME, copy the directories and files "
    "listed after unpacking to OTHOME, replacing any existing files.")
WITH_CONTEXT = "What are the prerequisites? (about: How do I install Content Management 26.2?)"


def test_an_answer_instead_of_a_question_is_refused_and_the_earlier_question_added():
    result = condense("What are the prerequisites?", [INSTALL], model(ANSWER_REPEATED), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == (WITH_CONTEXT, True, "not a question")


@pytest.mark.parametrize("chat, reason", [
    (model(error=TimeoutError("slow")), "failed"),
    (model(""), "empty"),
    (model("What are the prerequisites?\nHere it is."), "not one line"),
    (model("The prerequisites are a backup and stopped services."), "not a question"),
    (model("How do I install Content Management 26.2?"), "lost the question's words"),
])
def test_a_short_question_gets_the_earlier_one_whenever_the_reply_is_unusable(chat, reason):
    result = condense("What are the prerequisites?", [INSTALL], chat, PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == (WITH_CONTEXT, True, reason)


@pytest.mark.parametrize("question, rewrite", [
    ("What are the prerequisites?", "What are the prerequisites for installing Content Management 26.2?"),
    ("what are the prerequisites", "What is the prerequisite for installing Content Management 26.2"),
    ("Does it need a backup?", "Does installing Content Management 26.2 require backups?"),
    ("Where do I find that setting?", "Where is the installation path of Content Management 26.2 configured?"),
    ("And on Linux?", "How do I install Content Management 26.2 on Linux?"),
    ("Can you explain that in more detail?", "How exactly is Content Management 26.2 installed?"),
    ("Why?", "Why must I follow the installation guide to install Content Management 26.2?"),
    ("prerequisites", "Prerequisites for installing Content Management 26.2"),  # not typed as a question either
])
def test_good_rewrites_pass_the_checks(question, rewrite):
    result = condense(question, [INSTALL], model(rewrite), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == (rewrite, True, None)


@pytest.mark.parametrize("question, reply", [
    ("How do I reserve an item in Smart View?", "Open the item's menu and choose Reserve."),  # says enough itself
    ("How do I install InfoArchive?", "Run the installer."),  # its own product
    ("And in 23.4?", "The same steps apply."),  # its own version
])
def test_a_question_that_says_enough_never_gets_the_earlier_one(question, reply):
    result = condense(question, [INSTALL], model(reply), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == (question, False, "not a question")


def test_an_invented_version_does_not_bring_in_the_earlier_one():
    result = condense("And the patch?", [INSTALL], model("How do I install the patch 26.4?"), PRODUCTS)
    assert (result.question, result.rewritten, result.reason) == ("And the patch?", False, "invented version")


def test_the_earlier_question_brings_the_one_it_followed_when_it_says_little_itself():
    history = [ConversationTurn("How do I install InfoArchive?", "Run it."), INSTALL,
               ConversationTurn("What are the prerequisites?", "A backup [1].")]
    result = condense("How long does it take?", history, model("It takes an hour."), PRODUCTS)
    assert result.question == ("How long does it take? (about: How do I install Content Management 26.2? "
                               "What are the prerequisites?)")


def test_a_reply_that_was_only_a_products_name_brings_the_question_before_it():
    history = [ConversationTurn("How do I upgrade?", "Which product is your question about?"),
               ConversationTurn("Documentum", "Run the installer [1].")]
    result = condense("What are the prerequisites?", history, model(""), PRODUCTS)
    assert result.question == "What are the prerequisites? (about: How do I upgrade? Documentum)"


def test_a_very_long_earlier_question_is_cut():
    history = [ConversationTurn("How do I install Content Management 26.2 " + "with many words " * 100, "Run it.")]
    result = condense("What are the prerequisites?", history, model(""), PRODUCTS)
    assert len(result.question) < 350 and result.question.endswith(" ...)")


def test_the_log_says_why_a_rewrite_was_refused_but_not_what_was_asked(caplog):
    with caplog.at_level("INFO", logger="rag.generation.rewrite"):
        condense("What are the prerequisites?", [INSTALL], model(ANSWER_REPEATED), PRODUCTS)
    assert "not a question" in caplog.text
    assert "prerequisites" not in caplog.text and "OTHOME" not in caplog.text
