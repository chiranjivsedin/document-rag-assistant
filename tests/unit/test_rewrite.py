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
