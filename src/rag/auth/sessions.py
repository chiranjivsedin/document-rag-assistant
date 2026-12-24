"""Signing in and out, and finding who a session token belongs to.

A sign-in creates a session: a random token for the browser's cookie, stored only as its SHA-256 hash, valid for
`session_hours` from sign-in. A wrong password, an unknown username and a disabled user all fail the same way and take
about the same time, so a sign-in attempt can't tell which usernames exist.

A temporary password (set by an administrator, see manage.py) that has expired neither signs in nor keeps a session
going. Its own message is given only to someone who typed it correctly.
"""

import hashlib
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Protocol

from rag.auth.passwords import hash_password, needs_rehash, spend_verify_time, verify_password
from rag.auth.store import InvalidUser, User, check_username

SESSION_COOKIE = "da_session"


class TemporaryPasswordExpired(Exception):
    def __init__(self):
        super().__init__("This temporary password has expired. Ask an administrator for a new one.")


class Users(Protocol):
    """What signing in needs from rag.auth.store.UserStore (the tests use an in-memory one)."""

    def get_user(self, username: str) -> User | None: ...
    def set_password_hash(self, user_id: int, password_hash: str, old_hash: str) -> None: ...
    def record_login(self, user_id: int, when: datetime) -> None: ...
    def add_session(self, token_hash: str, user_id: int, created: datetime, expires: datetime) -> None: ...
    def session_user(self, token_hash: str, now: datetime) -> User | None: ...
    def delete_session(self, token_hash: str) -> None: ...
    def delete_expired_sessions(self, now: datetime) -> int: ...


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Authenticator:
    def __init__(self, users: Users, session_hours: int = 8, now: Callable[[], datetime] = _utc_now):
        self.users = users
        self.session_lifetime = timedelta(hours=session_hours)
        self.now = now

    def sign_in(self, username: str, password: str) -> tuple[User, str] | None:
        """The user and a new session token, or None when the username, password or account doesn't allow it.
        TemporaryPasswordExpired when the password is right but was temporary and is too old."""
        try:
            user = self.users.get_user(check_username(username))
        except InvalidUser:
            user = None
        if user is None or not user.active:
            spend_verify_time(password)
            return None
        if not verify_password(user.password_hash, password):
            return None
        now = self.now()
        if user.temporary_password_expired(now):
            raise TemporaryPasswordExpired()
        if needs_rehash(user.password_hash):
            self.users.set_password_hash(user.id, hash_password(password), user.password_hash)
        token = secrets.token_urlsafe(32)
        self.users.delete_expired_sessions(now)
        self.users.add_session(token_hash(token), user.id, now, now + self.session_lifetime)
        self.users.record_login(user.id, now)
        return user, token

    def sign_out(self, token: str | None) -> None:
        if token:
            self.users.delete_session(token_hash(token))

    def user_for(self, token: str | None) -> User | None:
        """The signed-in user a session token belongs to; None if there is no token, or its session has ended, its
        user is disabled or their temporary password has expired."""
        if not token:
            return None
        now = self.now()
        user = self.users.session_user(token_hash(token), now)
        return None if user is None or user.temporary_password_expired(now) else user
