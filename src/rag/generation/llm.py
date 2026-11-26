"""Generate an answer from retrieved chunks with the chat model."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from langchain_core.documents import Document
from langchain_core.language_models import BaseChatModel
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import Runnable

from rag.generation.citations import has_no_words, only_says_not_stated, tidy_citations
from rag.generation.prompts import ANSWER_PROMPT, NO_ANSWER, format_context


@dataclass
class Answer:
    text: str
    sources: list[Document]  # the passages given to the model, in citation order ([1] = sources[0])
    # Every passage given to the model, also when `sources` is emptied for an "I don't know" reply (service.ask);
    # kept for the question log (rag.question_log), never shown to users.
    retrieved: list[Document] = field(default_factory=list)
    # False when no model wrote the text: a version comparison listed from its prepared changes, or its fixed reply.
    model_used: bool = True


def answer_chain(chat_model: BaseChatModel) -> Runnable:
    """LCEL chain: {"context", "question"} -> prompt -> chat model -> plain text."""
    return ANSWER_PROMPT | chat_model | StrOutputParser()


def answer(question: str, docs: list[Document], chat_model: BaseChatModel) -> Answer:
    """Answer from the given passages only; with no passages, say so without calling the model."""
    if not docs:
        return Answer(text=NO_ANSWER, sources=[])
    text = tidy_citations(answer_chain(chat_model).invoke(_inputs(question, docs)), len(docs)).strip()
    # gemma3:4b sometimes ends a real answer with the fixed reply ("... [2]. I don't know based on the available
    # documents."). Left in, the API would report no_answer and hide the sources, so it goes; a reply that is
    # only the fixed reply ends up empty and comes back below.
    text = re.sub(rf"[ \t]*{re.escape(NO_ANSWER)}", "", text).strip()
    if has_no_words(text) or only_says_not_stated(text):  # just "[1]", or "X is not stated in the passages [1]."
        text = NO_ANSWER
    return Answer(text=text, sources=docs)


def stream_answer(question: str, docs: list[Document], chat_model: BaseChatModel) -> Iterator[str]:
    """Same as answer(), but yields the text piece by piece as the model writes it."""
    if not docs:
        yield NO_ANSWER
        return
    yield from answer_chain(chat_model).stream(_inputs(question, docs))


def _inputs(question: str, docs: list[Document]) -> dict:
    return {"context": format_context(docs), "question": question}
