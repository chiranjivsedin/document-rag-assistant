"""The conversation a question belongs to: its earlier turns, used to understand a follow-up question."""

from dataclasses import dataclass

# How many earlier turns a question may come with (the most recent ones). The API refuses more.
MAX_TURNS = 4


@dataclass(frozen=True)
class ConversationTurn:
    """One earlier question and the answer it got, as the person saw them. Sent by the web app, so not trusted:
    it only helps to understand what a follow-up refers to, never as a source of facts."""

    question: str
    answer: str
    products: tuple[str, ...] = ()  # codes of the products its answer was searched in, unless the filter chose them
