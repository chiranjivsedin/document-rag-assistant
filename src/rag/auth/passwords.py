"""Passwords: hashed with Argon2id (argon2-cffi's recommended settings, never stored or logged as typed), and the
rules a new password must meet."""

import secrets
from functools import cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_LENGTH = 12
MAX_LENGTH = 256  # hashing is slow on purpose; an enormous password would only make it slower

# No characters that are easily mistaken for each other when read out or typed (0/O, 1/l/I, o).
_TEMPORARY_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"

_hasher = PasswordHasher()


class WeakPassword(ValueError):
    """A new password breaks a rule; the message says which, in plain words."""


def check_password(password: str, username: str | None = None) -> None:
    """Raise WeakPassword unless `password` may be used for an account."""
    if len(password) < MIN_LENGTH:
        raise WeakPassword(f"The password must be at least {MIN_LENGTH} characters long.")
    if len(password) > MAX_LENGTH:
        raise WeakPassword(f"The password must be at most {MAX_LENGTH} characters long.")
    if not password.strip():
        raise WeakPassword("The password can't be only spaces.")
    if username and password.strip().casefold() == username.strip().casefold():
        raise WeakPassword("The password can't be the username.")


def generate_temporary_password() -> str:
    """A random password to hand to a user, e.g. "Kp7m-Tq4x-Wn9c" (12 random characters, about 69 bits)."""
    groups = ("".join(secrets.choice(_TEMPORARY_ALPHABET) for _ in range(4)) for _ in range(3))
    return "-".join(groups)


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """Whether `password` matches the stored hash. A damaged or unknown hash is a non-match, never an error."""
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """True when the hash was made with older settings and should be replaced after a successful sign-in."""
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def spend_verify_time(password: str) -> None:
    """Take as long as checking a real password, for sign-ins with an unknown or disabled username, so the response
    time doesn't tell which usernames exist."""
    verify_password(_dummy_hash(), password)


@cache
def _dummy_hash() -> str:
    return _hasher.hash("no account has this password; it only costs the same time")
