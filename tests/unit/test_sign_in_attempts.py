"""Limits on wrong passwords (rag.auth.attempts), on their own, through POST /auth/login and PUT /auth/password."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi.testclient import TestClient

from rag.api import app as api
from rag.api import auth as api_auth
from rag.auth import attempts as limits
from rag.auth import passwords
from rag.auth.attempts import SignInAttempts, TooManyAttempts, client_address
from rag.auth.passwords import hash_password
from rag.auth.sessions import Authenticator
from rag.config import get_settings

PASSWORD = "correct horse battery"
WRONG = "wrong password!"
REAL_SESSION_TOKEN = api_auth.session_token
HOME, ELSEWHERE = "203.0.113.7", "198.51.100.9"


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def attempts(clock):
    return SignInAttempts(clock)


def fail(attempts, times, username="asha", address=HOME):
    for _ in range(times):
        attempts.start(username, address)


def refused(attempts, username="asha", address=HOME) -> bool:
    try:
        attempts.start(username, address).not_a_failure()
    except TooManyAttempts:
        return True
    return False


# --- the counting ------------------------------------------------------------------------------

def test_the_sixth_try_is_refused_until_the_first_failure_is_15_minutes_old(attempts, clock):
    fail(attempts, 1)
    clock.now += 60
    fail(attempts, 4)
    with pytest.raises(TooManyAttempts, match=r"Try again in 14 minutes\.") as error:
        attempts.start("asha", HOME)
    assert error.value.retry_after == 14 * 60
    clock.now += 14 * 60 - 1
    with pytest.raises(TooManyAttempts, match=r"Try again in 1 minute\."):
        attempts.start("asha", HOME)
    clock.now += 1
    assert not refused(attempts)


def test_the_same_username_written_differently_is_one_username(attempts):
    fail(attempts, 5, " ASHA ")
    assert refused(attempts, "asha")


def test_other_people_and_other_places_are_not_affected(attempts):
    fail(attempts, 5)
    assert not refused(attempts, "ravi", HOME)
    assert not refused(attempts, "asha", ELSEWHERE)  # a stranger's guesses don't lock the owner out


def test_many_usernames_from_one_address_are_refused(attempts):
    for number in range(limits.PER_ADDRESS):
        fail(attempts, 1, f"user{number}")
    assert refused(attempts, "ravi", HOME)
    assert not refused(attempts, "ravi", ELSEWHERE)


def test_guesses_spread_over_many_addresses_are_refused(attempts):
    for number in range(limits.PER_USERNAME):
        fail(attempts, 1, address=f"198.51.100.{number}")
    assert refused(attempts, "asha", HOME)
    assert not refused(attempts, "ravi", HOME)


def test_signing_in_clears_only_that_persons_failures(attempts):
    fail(attempts, 4)
    for number in range(limits.PER_ADDRESS - 5):
        fail(attempts, 1, f"user{number}")
    attempts.start("asha", HOME).succeeded()
    fail(attempts, 1)  # asha's own count started again, the address's did not
    assert refused(attempts, "ravi", HOME)


def test_a_reset_password_can_be_used_at_once(attempts):
    fail(attempts, 5)
    attempts.forget_username("Asha")
    assert not refused(attempts)


def test_old_failures_are_forgotten(attempts, clock):
    fail(attempts, 3)
    clock.now += limits.WINDOW_SECONDS
    attempts.start("ravi", ELSEWHERE)
    assert all("asha" != username for username, _ in attempts._failures)


# --- whose address -----------------------------------------------------------------------------

@pytest.mark.parametrize("peer, headers, proxies, expected", [
    (HOME, [], 0, HOME),
    (HOME, [ELSEWHERE], 0, HOME),  # no proxy: the header is the visitor's own claim
    ("10.0.0.1", [HOME], 1, HOME),
    ("10.0.0.1", [f"{HOME}:51234"], 1, HOME),  # Azure App Service adds the port
    ("10.0.0.1", [f"1.1.1.1, {HOME}"], 1, HOME),  # a faked entry comes before the proxy's
    ("10.0.0.1", ["1.1.1.1", HOME], 1, HOME),  # the same as two headers
    ("10.0.0.1", [f"1.1.1.1, {HOME}, 10.0.0.2"], 2, HOME),
    ("10.0.0.1", [], 1, "10.0.0.1"),
    ("10.0.0.1", ["nonsense"], 1, "10.0.0.1"),
    ("10.0.0.1", ["2001:db8:1:2:aaaa::1"], 1, "2001:db8:1:2::/64"),
    ("10.0.0.1", ["[2001:db8:1:2:bbbb::1]:443"], 1, "2001:db8:1:2::/64"),
    (f"::ffff:{HOME}", [], 0, HOME),
    (None, [], 0, "unknown"),
])
def test_the_visitors_address(peer, headers, proxies, expected):
    assert client_address(peer, headers, proxies) == expected


# --- through the API ---------------------------------------------------------------------------

@pytest.fixture
def users(fake_users):
    fake_users.add_user("asha", "Asha Rao", "user", hash_password(PASSWORD))
    fake_users.add_user("lead", "Team Lead", "admin", hash_password(PASSWORD))
    return fake_users


@pytest.fixture
def make_client(users, monkeypatch):
    monkeypatch.setattr(api_auth, "session_token", REAL_SESSION_TOKEN)

    def make(**env) -> TestClient:
        settings = get_settings({"DATABASE_URL": "postgresql://rag:secret@127.0.0.1:5433/rag", **env})
        return TestClient(api.create_app(settings, auth=Authenticator(users)), base_url="https://testserver",
                          raise_server_exceptions=False)
    return make


def sign_in(client, username="asha", password=PASSWORD, **headers):
    return client.post("/auth/login", json={"username": username, "password": password}, headers=headers)


def test_after_five_wrong_passwords_even_the_right_one_is_refused(make_client, users):
    client = make_client()
    assert [sign_in(client, password=WRONG).status_code for _ in range(5)] == [401] * 5
    response = sign_in(client)
    assert response.status_code == 429
    assert response.json() == {"detail": "Too many failed sign-in attempts. Try again in 15 minutes."}
    assert 890 <= int(response.headers["retry-after"]) <= 900
    assert users.sessions == {}


def test_an_unknown_username_is_refused_the_same_way(make_client):
    client = make_client()
    answers = [sign_in(client, "nobody", WRONG) for _ in range(6)]
    assert [a.status_code for a in answers] == [401] * 5 + [429]
    assert answers[-1].json() == {"detail": "Too many failed sign-in attempts. Try again in 15 minutes."}


def test_300_wrong_passwords_at_once_reach_only_five_password_checks(make_client, monkeypatch):
    checks = []
    monkeypatch.setattr("rag.auth.sessions.verify_password", lambda *args: checks.append(1) or time.sleep(0.05))
    client = make_client()
    with ThreadPoolExecutor(40) as pool:
        codes = list(pool.map(lambda _: sign_in(client, password=WRONG).status_code, range(300)))
    assert (codes.count(401), codes.count(429), len(checks)) == (5, 295, 5)


def test_right_passwords_and_failures_of_ours_are_not_counted(make_client, users):
    client = make_client()
    for _ in range(limits.PER_ADDRESS + 1):
        assert sign_in(client).status_code == 200
    users.fail_on["get_user"] = psycopg.OperationalError("down")
    for _ in range(6):
        assert sign_in(client).status_code == 503
    users.fail_on.clear()
    assert sign_in(client).status_code == 200


def test_behind_a_proxy_visitors_are_counted_apart(make_client):
    client = make_client(TRUSTED_PROXY_COUNT="1")
    for port in range(5):
        sign_in(client, password=WRONG, **{"X-Forwarded-For": f"9.9.9.{port}, {HOME}:{50000 + port}"})
    assert sign_in(client, **{"X-Forwarded-For": f"8.8.8.8, {HOME}:50009"}).status_code == 429
    assert sign_in(client, **{"X-Forwarded-For": f"{ELSEWHERE}:50000"}).status_code == 200


def test_a_reset_by_an_administrator_lifts_the_refusal(make_client, users):
    client = make_client()
    for _ in range(5):
        sign_in(client, password=WRONG)
    assert sign_in(client).status_code == 429
    admin = TestClient(client.app, base_url="https://testserver")
    assert sign_in(admin, "lead").status_code == 200
    user_id = users.get_user("asha").id
    temporary = admin.post(f"/users/{user_id}/temporary-password").json()["temporary_password"]
    assert sign_in(client, password=temporary).status_code == 200


# --- Change password ---------------------------------------------------------------------------

NEW_PASSWORD = "a brand new password"


def change(client, current, new=NEW_PASSWORD):
    return client.put("/auth/password", json={"current_password": current, "new_password": new})


def test_after_five_wrong_current_passwords_even_the_right_one_is_refused(make_client):
    client = make_client()
    sign_in(client)
    assert [change(client, WRONG).status_code for _ in range(5)] == [400] * 5
    response = change(client, PASSWORD)
    assert response.status_code == 429
    assert response.json() == {"detail": "Too many wrong passwords. Try again in 15 minutes."}
    assert 890 <= int(response.headers["retry-after"]) <= 900
    assert client.get("/auth/me").status_code == 200  # still signed in
    # Guesses at a computer left signed in don't stop the owner from signing in, there or anywhere.
    assert sign_in(TestClient(client.app, base_url="https://testserver")).status_code == 200


def test_failed_sign_ins_do_not_block_a_password_change(make_client):
    client = make_client()
    sign_in(client)
    other = TestClient(client.app, base_url="https://testserver")
    for _ in range(6):
        sign_in(other, password=WRONG)
    assert change(client, PASSWORD).status_code == 204


def test_only_wrong_current_passwords_count(make_client, users):
    client = make_client()
    sign_in(client)
    for _ in range(6):
        assert change(client, PASSWORD, "short").status_code == 422
        assert change(client, PASSWORD, PASSWORD).status_code == 422
    users.fail_on["replace_password"] = psycopg.OperationalError("down")
    for _ in range(6):
        assert change(client, PASSWORD).status_code == 503
    users.fail_on.clear()
    for _ in range(4):
        change(client, WRONG)
    assert change(client, PASSWORD).status_code == 204
    assert [change(client, WRONG).status_code for _ in range(5)] == [400] * 5  # a success started the count again


def test_a_reset_by_an_administrator_also_lifts_it_for_change_password(make_client, users):
    client = make_client()
    sign_in(client)
    for _ in range(6):
        change(client, WRONG)
    admin = TestClient(client.app, base_url="https://testserver")
    sign_in(admin, "lead")
    temporary = admin.post(f"/users/{users.get_user('asha').id}/temporary-password").json()["temporary_password"]
    assert sign_in(client, password=temporary).status_code == 200
    assert change(client, temporary).status_code == 204


# --- memory ------------------------------------------------------------------------------------

def test_only_two_passwords_are_hashed_at_once(monkeypatch):
    lock, running, most = threading.Lock(), 0, 0

    class SlowHasher:
        def verify(self, *args):
            nonlocal running, most
            with lock:
                running += 1
                most = max(most, running)
            time.sleep(0.02)
            with lock:
                running -= 1
            return True
        hash = verify

    monkeypatch.setattr(passwords, "_hasher", SlowHasher())
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(lambda n: passwords.hash_password("x") if n % 2 else passwords.verify_password("h", "x"),
                      range(20)))
    assert most == passwords.MAX_PARALLEL == 2
