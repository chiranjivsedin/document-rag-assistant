"""Passwords, user fields and signing in/out (rag.auth), with the users table in memory (FakeUserStore)."""

from datetime import datetime, timedelta, timezone

import pytest

from rag.auth import passwords
from rag.auth.passwords import WeakPassword, check_password, hash_password, needs_rehash, verify_password
from rag.auth.sessions import Authenticator, token_hash
from rag.auth.store import InvalidUser, check_display_name, check_role, check_username

PASSWORD = "correct horse battery"
START = datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def auth(fake_users, clock):
    fake_users.add_user("asha", "Asha Rao", "user", hash_password(PASSWORD))
    return Authenticator(fake_users, session_hours=8, now=clock)


# --- passwords ---------------------------------------------------------------------------------

def test_a_password_is_stored_only_as_an_argon2id_hash():
    stored = hash_password(PASSWORD)
    assert stored.startswith("$argon2id$") and PASSWORD not in stored
    assert hash_password(PASSWORD) != stored  # salted: the same password never gives the same hash
    assert verify_password(stored, PASSWORD)
    assert not verify_password(stored, PASSWORD + "!")
    assert not needs_rehash(stored)


@pytest.mark.parametrize("damaged", ["", "not a hash", "$argon2id$v=19$broken"])
def test_a_damaged_hash_is_a_non_match_not_an_error(damaged):
    assert verify_password(damaged, PASSWORD) is False
    assert needs_rehash(damaged) is False


@pytest.mark.parametrize("password, message", [
    ("short", "at least 12"),
    ("x" * 257, "at most 256"),
    (" " * 12, "only spaces"),
    ("Asha.Rao.2026", None),
])
def test_password_rules(password, message):
    if message is None:
        check_password(password, "asha")
    else:
        with pytest.raises(WeakPassword, match=message):
            check_password(password, "asha")


def test_the_username_is_not_a_password():
    with pytest.raises(WeakPassword, match="can't be the username"):
        check_password("Chiranjiv.Sedin", "chiranjiv.sedin")


# --- user fields -------------------------------------------------------------------------------

@pytest.mark.parametrize("given, stored", [(" Asha.Rao ", "asha.rao"), ("dev_01", "dev_01"), ("a-b", "a-b")])
def test_usernames_are_trimmed_and_lower_case(given, stored):
    assert check_username(given) == stored


@pytest.mark.parametrize("bad", ["ab", "", ".asha", "asha rao", "asha@example.com", "x" * 65, "ÄSHA"])
def test_unusable_usernames(bad):
    with pytest.raises(InvalidUser):
        check_username(bad)


def test_display_names_and_roles():
    assert check_display_name("  Asha   Rao ") == "Asha Rao"
    for bad in ("", "   ", "x" * 101):
        with pytest.raises(InvalidUser):
            check_display_name(bad)
    assert check_role("admin") == "admin"
    with pytest.raises(InvalidUser):
        check_role("superuser")


# --- signing in and out ------------------------------------------------------------------------

def test_sign_in_creates_a_session_stored_only_as_a_hash(auth, fake_users):
    user, token = auth.sign_in(" ASHA ", PASSWORD)
    assert user.username == "asha"
    assert len(token) >= 40
    assert list(fake_users.sessions) == [token_hash(token)]  # the token itself is never stored
    session = fake_users.sessions[token_hash(token)]
    assert session["expires"] == START + timedelta(hours=8)
    assert fake_users.logins == [(user.id, START)]
    assert auth.user_for(token) == user


def test_each_sign_in_gets_its_own_token(auth):
    first, second = auth.sign_in("asha", PASSWORD)[1], auth.sign_in("asha", PASSWORD)[1]
    assert first != second
    assert auth.user_for(first) and auth.user_for(second)


@pytest.mark.parametrize("username, password", [
    ("asha", "wrong password!"), ("nobody", PASSWORD), ("asha", ""), ("not a valid name", PASSWORD),
])
def test_wrong_details_fail_the_same_way(auth, fake_users, username, password):
    assert auth.sign_in(username, password) is None
    assert fake_users.sessions == {} and fake_users.logins == []


def test_an_unknown_user_still_costs_a_password_check(auth, monkeypatch):
    checked = []
    real = passwords.verify_password
    monkeypatch.setattr(passwords, "verify_password", lambda h, p: checked.append(p) or real(h, p))
    assert auth.sign_in("nobody", PASSWORD) is None
    assert checked == [PASSWORD]  # same work as for a real user, so timing doesn't reveal which names exist


def test_a_disabled_user_can_neither_sign_in_nor_keep_a_session(auth, fake_users):
    user, token = auth.sign_in("asha", PASSWORD)
    fake_users.set_active(user.id, False)
    assert auth.user_for(token) is None
    assert auth.sign_in("asha", PASSWORD) is None
    fake_users.set_active(user.id, True)
    assert auth.user_for(token) is None  # disabling ended the session for good


def test_a_session_ends_after_its_hours(auth, clock):
    _, token = auth.sign_in("asha", PASSWORD)
    clock.now = START + timedelta(hours=8) - timedelta(seconds=1)
    assert auth.user_for(token) is not None
    clock.now = START + timedelta(hours=8)
    assert auth.user_for(token) is None


def test_signing_in_clears_expired_sessions(auth, fake_users, clock):
    _, old = auth.sign_in("asha", PASSWORD)
    clock.now = START + timedelta(hours=9)
    _, new = auth.sign_in("asha", PASSWORD)
    assert list(fake_users.sessions) == [token_hash(new)]


def test_sign_out_ends_only_that_session(auth):
    _, first = auth.sign_in("asha", PASSWORD)
    _, second = auth.sign_in("asha", PASSWORD)
    auth.sign_out(first)
    assert auth.user_for(first) is None
    assert auth.user_for(second) is not None
    auth.sign_out(None)  # no cookie: nothing to do
    auth.sign_out("never-issued")


@pytest.mark.parametrize("token", [None, "", "never-issued"])
def test_no_or_unknown_token_is_nobody(auth, token):
    assert auth.user_for(token) is None


def test_an_old_hash_is_upgraded_after_a_successful_sign_in(auth, fake_users, monkeypatch):
    monkeypatch.setattr("rag.auth.sessions.needs_rehash", lambda stored: True)
    before = fake_users.get_user("asha").password_hash
    auth.sign_in("asha", PASSWORD)
    after = fake_users.get_user("asha").password_hash
    assert after != before and verify_password(after, PASSWORD)
