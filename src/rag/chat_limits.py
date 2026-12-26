"""Limits on how much each user may ask in Chat, to protect the Claude API budget (POST /chat, only with
LLM_PROVIDER=anthropic: a local model costs nothing).

- One question at a time per user, so parallel requests can't get past the other two.
- CHAT_PER_MINUTE_LIMIT questions in any 60 seconds, for everyone.
- CHAT_DAILY_LIMIT questions a day (midnight to midnight, India time), except for administrators.

A question counts only if Claude was called for it (rag.claude.count_claude_calls): it is counted before it starts, so
nothing slips past, and given back when it ends without a call (a service was down, nothing was found, the app asked
which product was meant). A question the person cancelled still counts: the server finishes it, and it is billed.

The daily count is in the database, so a restart doesn't reset it. The other two are in this process's memory, which is
enough because the API runs as a single process (see rag.api.jobs).
"""

import logging
import math
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Protocol

from psycopg import sql

from rag import database
from rag.auth.store import User
from rag.claude import count_claude_calls

logger = logging.getLogger(__name__)

# When a day starts. India has no daylight saving time, so a fixed offset is right all year (and Windows has no
# time zone names of its own).
INDIA_TIME = timezone(timedelta(hours=5, minutes=30))
WINDOW_SECONDS = 60


class ChatLimitReached(Exception):
    """The question was not started; the message is for the person, `retry_after` in seconds."""

    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


class DailyCounts(Protocol):
    """What the daily limit needs from ChatUsageStore (the tests use an in-memory one)."""

    def take(self, user_id: int, day: date, limit: int) -> bool: ...
    def give_back(self, user_id: int, day: date) -> None: ...


class ChatUsageStore:
    """The chat_usage table: how many questions each user asked on each day. `prefix` as in UserStore, whose users
    table must exist."""

    def __init__(self, database_url: str, prefix: str = ""):
        if prefix and not prefix.isidentifier():
            raise ValueError(f"The table prefix must be a plain name, got {prefix!r}")
        self.database_url = database_url
        self.table = sql.Identifier(f"{prefix}chat_usage")
        self.users = sql.Identifier(f"{prefix}users")

    def create_tables(self) -> None:
        with database.connect(self.database_url) as conn:
            conn.execute(sql.SQL("""
                CREATE TABLE IF NOT EXISTS {table} (
                    user_id bigint NOT NULL REFERENCES {users} (id) ON DELETE CASCADE,
                    day date NOT NULL,
                    questions integer NOT NULL,
                    PRIMARY KEY (user_id, day)
                )""").format(table=self.table, users=self.users))

    def take(self, user_id: int, day: date, limit: int) -> bool:
        """Count one more question, unless the user already has `limit` that day (then False). One statement, so two
        questions at the same moment can't both take the last place."""
        query = sql.SQL("""
            INSERT INTO {table} AS used (user_id, day, questions) VALUES (%s, %s, 1)
            ON CONFLICT (user_id, day) DO UPDATE SET questions = used.questions + 1 WHERE used.questions < %s
            RETURNING questions""").format(table=self.table)
        with database.connect(self.database_url) as conn:
            return conn.execute(query, (user_id, day, limit)).fetchone() is not None

    def give_back(self, user_id: int, day: date) -> None:
        with database.connect(self.database_url) as conn:
            conn.execute(sql.SQL("UPDATE {} SET questions = questions - 1 WHERE user_id = %s AND day = %s "
                                 "AND questions > 0").format(self.table), (user_id, day))


class ChatLimits:
    """`get_counts` is called only when the daily limit applies, so it can connect on first use. A limit of 0 is off."""

    def __init__(self, daily: int, per_minute: int, get_counts: Callable[[], DailyCounts],
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 clock: Callable[[], float] = time.monotonic):
        self.daily = daily
        self.per_minute = per_minute
        self._get_counts = get_counts
        self._now = now
        self._clock = clock
        self._lock = threading.Lock()
        self._asking: set[int] = set()  # users with a question running
        self._recent: dict[int, list[float]] = {}  # when each user's questions of the last minute started

    @contextmanager
    def question(self, user: User) -> Iterator[None]:
        """Hold around answering one question. Raises ChatLimitReached instead of starting it when a limit is reached;
        an error of the database behind the daily count is raised too, so an outage never lifts the limit."""
        started = self._start(user.id)
        day: date | None = None  # the day it was counted on, if it was
        called = False
        try:
            if self.daily and user.role != "admin":
                day = self._take_daily(user.id)
            with count_claude_calls() as calls:
                try:
                    yield
                finally:
                    called = calls.made > 0
        finally:
            try:
                if day is not None and not called:
                    self._give_back(user.id, day)
            finally:
                self._finish(user.id, started, called)

    def _start(self, user_id: int) -> float:
        with self._lock:
            if user_id in self._asking:
                raise ChatLimitReached("Your previous question is still being answered, even if you cancelled it or "
                                       "reloaded the page. Try again when it has finished.", 5)
            now = self._clock()
            recent = [t for t in self._recent.get(user_id, []) if now - t < WINDOW_SECONDS]
            if self.per_minute and len(recent) >= self.per_minute:
                wait = max(1, math.ceil(recent[-self.per_minute] + WINDOW_SECONDS - now))
                raise ChatLimitReached(f"You can ask {_questions(self.per_minute)} a minute. Try again in {wait} "
                                       f"second{'' if wait == 1 else 's'}.", wait)
            self._recent[user_id] = [*recent, now]
            self._asking.add(user_id)
            return now

    def _finish(self, user_id: int, started: float, called: bool) -> None:
        with self._lock:
            self._asking.discard(user_id)
            if not called and started in self._recent[user_id]:
                self._recent[user_id].remove(started)

    def _take_daily(self, user_id: int) -> date:
        now = self._now().astimezone(INDIA_TIME)
        if not self._get_counts().take(user_id, now.date(), self.daily):
            midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), INDIA_TIME)
            raise ChatLimitReached(f"You have reached your limit of {_questions(self.daily)} a day. You can ask again "
                                   "after midnight, India time.", math.ceil((midnight - now).total_seconds()))
        return now.date()

    def _give_back(self, user_id: int, day: date) -> None:
        try:
            self._get_counts().give_back(user_id, day)
        except Exception as error:  # the answer, or its own error, matters more than one count too many
            logger.warning("Couldn't give back an uncounted question", exc_info=error)


def _questions(number: int) -> str:
    return f"{number} question{'' if number == 1 else 's'}"
