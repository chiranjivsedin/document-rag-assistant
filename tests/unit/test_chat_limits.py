"""Chat limits per user: the rules (ChatLimits), what counts as a Claude call, and /chat's 429."""

import json
import threading
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import anthropic
import httpx2
import psycopg
import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from rag.api import app as api
from rag.auth.store import User
from rag.chat_limits import ChatLimitReached, ChatLimits
from rag.claude import ClaudeChatModel, count_claude_calls
from rag.config import get_settings
from rag.service import Services

USER = User(id=2, username="reader", display_name="Reader", role="user", active=True, password_hash="")
OTHER = User(id=3, username="other", display_name="Other", role="user", active=True, password_hash="")
ADMIN = User(id=1, username="boss", display_name="Boss", role="admin", active=True, password_hash="")
REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


class FakeCounts:
    def __init__(self):
        self.used = {}
        self.error = None

    def take(self, user_id, day, limit):
        if self.error:
            raise self.error
        if self.used.get((user_id, day), 0) >= limit:
            return False
        self.used[user_id, day] = self.used.get((user_id, day), 0) + 1
        return True

    def give_back(self, user_id, day):
        self.used[user_id, day] -= 1


class FakeClaude:
    """Stands in for anthropic.Anthropic(): answers `reply`, or raises / stops as told."""

    def __init__(self, reply="A fact [1].", error=None, stop="end_turn", before=lambda: None):
        self.reply, self.error, self.stop, self.before = reply, error, stop, before
        self.calls = 0
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **request):
        self.calls += 1
        self.before()
        if self.error:
            raise self.error
        return SimpleNamespace(stop_reason=self.stop, stop_details=None, usage=None,
                               content=[SimpleNamespace(type="text", text=self.reply)])


def model(client):
    return ClaudeChatModel(model="claude-opus-5-5", effort="medium", client=client)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def seconds(self):
        return self.now.timestamp()

    def forward(self, **delta):
        self.now += timedelta(**delta)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def counts():
    return FakeCounts()


def limits(counts, clock, daily=50, per_minute=5):
    return ChatLimits(daily, per_minute, lambda: counts, now=clock, clock=clock.seconds)


def ask(chat_limits, user=USER, client=None):
    with chat_limits.question(user):
        model(client or FakeClaude()).invoke("hi")


def refusal(chat_limits, user=USER) -> ChatLimitReached:
    with pytest.raises(ChatLimitReached) as caught:
        ask(chat_limits, user)
    return caught.value


# --- the rules ---------------------------------------------------------------------------------

def test_the_minute_limit_frees_up_as_questions_age(counts, clock):
    chat = limits(counts, clock, per_minute=2)
    ask(chat)
    clock.forward(seconds=20)
    ask(chat)
    reached = refusal(chat)
    assert str(reached) == "You can ask 2 questions a minute. Try again in 40 seconds." and reached.retry_after == 40
    ask(chat, OTHER)  # each user has their own
    clock.forward(seconds=40)
    ask(chat)
    refusal(chat)


def test_the_daily_limit_resets_at_midnight_in_india(counts, clock):
    chat = limits(counts, clock, daily=2, per_minute=0)
    clock.now = datetime(2026, 12, 25, 18, 0, tzinfo=timezone.utc)  # 23:30 in India
    ask(chat)
    ask(chat)
    reached = refusal(chat)
    assert "2 questions a day" in str(reached) and "after midnight, India time" in str(reached)
    assert reached.retry_after == 30 * 60
    clock.forward(minutes=30)
    ask(chat)
    assert counts.used == {(2, date(2026, 12, 25)): 2, (2, date(2026, 12, 26)): 1}


def test_a_question_refused_by_the_daily_limit_uses_no_minute_place(counts, clock):
    chat = limits(counts, clock, daily=1, per_minute=2)
    ask(chat)
    for _ in range(3):
        assert "a day" in str(refusal(chat))


def test_administrators_have_only_the_minute_limit(counts, clock):
    chat = limits(counts, clock, daily=1, per_minute=3)
    for _ in range(3):
        ask(chat, ADMIN)
    assert "a minute" in str(refusal(chat, ADMIN)) and counts.used == {}


def test_zero_turns_a_limit_off(counts, clock):
    chat = limits(counts, clock, daily=0, per_minute=0)
    for _ in range(60):
        ask(chat)
    assert counts.used == {}


def test_one_question_at_a_time(counts, clock):
    chat = limits(counts, clock)
    with chat.question(USER):
        assert str(refusal(chat)) == ("Your previous question is still being answered, even if you cancelled it or "
                                      "reloaded the page. Try again when it has finished.")
        ask(chat, OTHER)
    ask(chat)


def test_a_question_without_a_claude_call_is_given_back(counts, clock):
    chat = limits(counts, clock, daily=1, per_minute=1)
    for _ in range(3):
        with chat.question(USER):
            pass
        with pytest.raises(KeyError), chat.question(USER):
            raise KeyError
    ask(chat)
    refusal(chat)


def test_a_failed_question_counts_once_claude_was_called(counts, clock):
    chat = limits(counts, clock, daily=1, per_minute=0)
    with pytest.raises(KeyError), chat.question(USER):
        model(FakeClaude()).invoke("hi")
        raise KeyError
    refusal(chat)


def test_a_broken_count_stops_the_question_but_does_not_lock_the_user_out(counts, clock):
    chat = limits(counts, clock, per_minute=1)
    counts.error = psycopg.OperationalError("down")
    with pytest.raises(psycopg.OperationalError):
        ask(chat)
    counts.error = None
    ask(chat)


@pytest.mark.parametrize("client, counted", [
    (FakeClaude(), 1),
    (FakeClaude(stop="refusal"), 1),
    (FakeClaude(stop="max_tokens"), 1),
    (FakeClaude(error=anthropic.APITimeoutError(REQUEST)), 1),
    (FakeClaude(error=anthropic.APIConnectionError(request=REQUEST)), 0),
    (FakeClaude(error=anthropic.RateLimitError("slow down", response=httpx2.Response(429, request=REQUEST),
                                               body=None)), 0),
])
def test_which_claude_calls_count(client, counted):
    with count_claude_calls() as calls:
        try:
            model(client).invoke("hi")
        except Exception:
            pass
    assert calls.made == counted


# --- POST /chat --------------------------------------------------------------------------------

class Store:
    def __init__(self, passages=1):
        self.passages = passages

    def similarity_search_with_score(self, query, k, filter):
        return [(Document(page_content="A fact.", metadata={"source": "a.md"}), 0.1)][:self.passages]


@pytest.fixture
def make(monkeypatch, fake_tags, counts, tmp_path):
    monkeypatch.setattr(api, "check_services", lambda settings, need_chat_model: [])
    monkeypatch.setattr(api, "build_tags", lambda settings: fake_tags)

    def make(claude=None, passages=1, **env):
        settings = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:1/rag", "HYBRID_SEARCH": "false",
                                 "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k",
                                 "QUESTION_LOG": str(tmp_path / "log.jsonl"), **env})
        claude = claude or FakeClaude()
        services = Services(settings=settings, store=Store(passages), chat_model=model(claude),
                            rewrite_model=model(FakeClaude(reply="What about the fact in full?")))
        return TestClient(api.create_app(settings, services=services, chat_usage=counts),
                          raise_server_exceptions=False)

    return make


def post(client, **body):
    return client.post("/chat", json={"question": "What is a fact?", **body})


def test_chat_answers_429_when_a_limit_is_reached(make, as_ordinary_user, tmp_path):
    claude = FakeClaude()
    client = make(claude, CHAT_PER_MINUTE_LIMIT="2")
    assert [post(client).status_code for _ in range(3)] == [200, 200, 429]
    response = post(client)
    assert response.json()["detail"].startswith("You can ask 2 questions a minute. Try again in ")
    assert 0 < int(response.headers["retry-after"]) <= 60
    assert claude.calls == 2
    logged = [json.loads(line) for line in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert [(entry["outcome"], entry["status"]) for entry in logged] == [
        ("answered", 200), ("answered", 200), ("limited", 429), ("limited", 429)]


def test_chat_counts_a_question_once_a_day_for_users_only(make, as_ordinary_user, signed_in, counts):
    client = make()
    history = [{"question": "What is a fact?", "answer": "A thing."}]
    assert post(client, question="And in full?", history=history).status_code == 200  # two Claude calls, one question
    assert list(counts.used.values()) == [1]
    signed_in.user = ADMIN
    assert post(client).status_code == 200
    assert list(counts.used.values()) == [1]


def test_chat_does_not_count_a_question_claude_never_saw(make, as_ordinary_user, counts):
    assert post(make(passages=0)).json()["no_answer"] is True
    assert list(counts.used.values()) == [0]


def test_chat_counts_a_declined_answer(make, as_ordinary_user, counts):
    assert post(make(FakeClaude(stop="refusal"))).status_code == 502
    assert list(counts.used.values()) == [1]


def test_chat_refuses_a_second_question_while_one_runs(make, as_ordinary_user):
    running, finish = threading.Event(), threading.Event()

    def wait():
        running.set()
        assert finish.wait(10)

    client = make(FakeClaude(before=wait))
    answers = []
    first = threading.Thread(target=lambda: answers.append(post(client).status_code))
    first.start()
    assert running.wait(10)
    second = post(client)
    finish.set()
    first.join(10)
    assert second.status_code == 429 and "still being answered" in second.json()["detail"]
    assert answers == [200] and post(client).status_code == 200


def test_chat_is_unavailable_when_the_count_cannot_be_read(make, as_ordinary_user, counts):
    claude = FakeClaude()
    counts.error = psycopg.OperationalError("secret address")
    response = post(make(claude))
    assert response.status_code == 503 and "secret" not in response.text and claude.calls == 0


def test_a_local_model_has_no_limits(make, as_ordinary_user, counts):
    client = make(LLM_PROVIDER="ollama", LLM_MODEL="", CHAT_PER_MINUTE_LIMIT="1")
    assert [post(client).status_code for _ in range(3)] == [200] * 3
    assert counts.used == {}


def test_the_settings():
    assert (get_settings({}).chat_daily_limit, get_settings({}).chat_per_minute_limit) == (50, 5)
    with pytest.raises(ValueError, match="CHAT_DAILY_LIMIT must be 0"):
        get_settings({"CHAT_DAILY_LIMIT": "-1"})
