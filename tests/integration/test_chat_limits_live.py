"""Live check: the daily question counts against the local Docker PostgreSQL, in tables of their own (it_usage_*).
Run with: pytest -m integration
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import psycopg
import pytest

from rag.auth.store import UserStore
from rag.chat_limits import ChatUsageStore

pytestmark = pytest.mark.integration

LOCAL_DB = "postgresql://rag:rag_local_dev@127.0.0.1:5433/rag"
PREFIX = "it_usage_"
TODAY, TOMORROW = date(2026, 12, 25), date(2026, 12, 26)


@pytest.fixture
def usage():
    url = os.environ.get("DATABASE_URL", LOCAL_DB)

    def drop():
        with psycopg.connect(url, autocommit=True) as conn:
            for table in ("chat_usage", "sessions", "users"):
                conn.execute(f"DROP TABLE IF EXISTS {PREFIX}{table}")

    drop()
    users = UserStore(url, prefix=PREFIX)
    users.create_tables()
    store = ChatUsageStore(url, prefix=PREFIX)
    store.create_tables()
    store.create_tables()  # idempotent
    yield store, users.add_user("reader", "Reader", "user", "hash").id
    drop()


def test_simultaneous_questions_never_pass_the_limit(usage):
    store, user = usage
    with ThreadPoolExecutor(10) as pool:
        taken = list(pool.map(lambda _: store.take(user, TODAY, 7), range(20)))
    assert taken.count(True) == 7


def test_each_day_has_its_own_count_and_a_question_can_be_given_back(usage):
    store, user = usage
    assert store.take(user, TODAY, 1) and not store.take(user, TODAY, 1)
    assert store.take(user, TOMORROW, 1)
    store.give_back(user, TODAY)
    store.give_back(user, TODAY)  # never below zero
    assert store.take(user, TODAY, 1) and not store.take(user, TODAY, 1)
