"""The users and sessions tables (PostgreSQL).

A session is stored only as the SHA-256 hash of its token: someone who reads the table can't sign in with it. Like
the documents and tag tables, these are created by the application (`create_tables()`, idempotent), and each call
uses its own short connection (rag.database).
"""

import re
from dataclasses import dataclass, field
from datetime import datetime

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from rag import database

ROLES = ("user", "admin")
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}")
DISPLAY_NAME_MAX = 100


class UserExists(Exception):
    pass


class InvalidUser(ValueError):
    """A username, display name or role that can't be used; the message says why."""


@dataclass(frozen=True)
class User:
    id: int
    username: str
    display_name: str
    role: str
    active: bool
    password_hash: str = field(repr=False, compare=False)


def check_username(username: str) -> str:
    """The username in its stored form (trimmed, lower case); InvalidUser if it can't be one."""
    name = username.strip().lower()
    if not _USERNAME.fullmatch(name):
        raise InvalidUser("A username has 3 to 64 characters: letters, digits, dots, dashes or underscores, "
                          "starting with a letter or digit.")
    return name


def check_display_name(display_name: str) -> str:
    name = " ".join(display_name.split())
    if not name or len(name) > DISPLAY_NAME_MAX:
        raise InvalidUser(f"The display name must have 1 to {DISPLAY_NAME_MAX} characters.")
    return name


def check_role(role: str) -> str:
    if role not in ROLES:
        raise InvalidUser(f"The role must be one of: {', '.join(ROLES)}.")
    return role


class UserStore:
    """Users and their sessions. `prefix` names a separate pair of tables (tests use their own)."""

    def __init__(self, database_url: str, prefix: str = ""):
        if prefix and not prefix.isidentifier():
            raise ValueError(f"The table prefix must be a plain name, got {prefix!r}")
        self.database_url = database_url
        self.users = sql.Identifier(f"{prefix}users")
        self.sessions = sql.Identifier(f"{prefix}sessions")
        self._sessions_user = sql.Identifier(f"{prefix}sessions_user_idx")
        self._sessions_expiry = sql.Identifier(f"{prefix}sessions_expiry_idx")

    def _connect(self) -> psycopg.Connection:
        return database.connect(self.database_url)

    def create_tables(self) -> None:
        with self._connect() as conn:
            conn.execute(sql.SQL("""
                CREATE TABLE IF NOT EXISTS {users} (
                    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    username text NOT NULL UNIQUE,
                    display_name text NOT NULL,
                    role text NOT NULL CHECK (role IN ('user', 'admin')),
                    password_hash text NOT NULL,
                    active boolean NOT NULL DEFAULT true,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    last_login_at timestamptz
                )""").format(users=self.users))
            conn.execute(sql.SQL("""
                CREATE TABLE IF NOT EXISTS {sessions} (
                    token_hash text PRIMARY KEY,
                    user_id bigint NOT NULL REFERENCES {users} (id) ON DELETE CASCADE,
                    created_at timestamptz NOT NULL,
                    expires_at timestamptz NOT NULL,
                    last_used_at timestamptz NOT NULL
                )""").format(sessions=self.sessions, users=self.users))
            conn.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (user_id)").format(
                self._sessions_user, self.sessions))
            conn.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} (expires_at)").format(
                self._sessions_expiry, self.sessions))

    def add_user(self, username: str, display_name: str, role: str, password_hash: str) -> User:
        """Add an active user; UserExists if the username is taken, InvalidUser if a field can't be used."""
        username, display_name, role = check_username(username), check_display_name(display_name), check_role(role)
        query = sql.SQL("INSERT INTO {} (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s) "
                        "RETURNING *").format(self.users)
        try:
            with self._connect() as conn, conn.cursor(row_factory=dict_row) as cur:
                return _user(cur.execute(query, (username, display_name, role, password_hash)).fetchone())
        except psycopg.errors.UniqueViolation:
            raise UserExists(f"A user named '{username}' already exists.") from None

    def get_user(self, username: str) -> User | None:
        query = sql.SQL("SELECT * FROM {} WHERE username = %s").format(self.users)
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(query, (username.strip().lower(),)).fetchone()
        return _user(row) if row else None

    def set_active(self, user_id: int, active: bool) -> bool:
        """Enable or disable a user; disabling also ends all their sessions. False if there is no such user."""
        with self._connect() as conn:
            changed = conn.execute(sql.SQL("UPDATE {} SET active = %s WHERE id = %s").format(self.users),
                                   (active, user_id)).rowcount
            if changed and not active:
                conn.execute(sql.SQL("DELETE FROM {} WHERE user_id = %s").format(self.sessions), (user_id,))
        return bool(changed)

    def set_password_hash(self, user_id: int, password_hash: str) -> None:
        with self._connect() as conn:
            conn.execute(sql.SQL("UPDATE {} SET password_hash = %s WHERE id = %s").format(self.users),
                         (password_hash, user_id))

    def record_login(self, user_id: int, when: datetime) -> None:
        with self._connect() as conn:
            conn.execute(sql.SQL("UPDATE {} SET last_login_at = %s WHERE id = %s").format(self.users),
                         (when, user_id))

    def add_session(self, token_hash: str, user_id: int, created: datetime, expires: datetime) -> None:
        query = sql.SQL("INSERT INTO {} (token_hash, user_id, created_at, expires_at, last_used_at) "
                        "VALUES (%s, %s, %s, %s, %s)").format(self.sessions)
        with self._connect() as conn:
            conn.execute(query, (token_hash, user_id, created, expires, created))

    def session_user(self, token_hash: str, now: datetime) -> User | None:
        """The active user of an unexpired session (recording that it was used now), or None."""
        query = sql.SQL("""
            UPDATE {sessions} AS s SET last_used_at = %(now)s
            FROM {users} AS u
            WHERE s.token_hash = %(hash)s AND s.expires_at > %(now)s AND u.id = s.user_id AND u.active
            RETURNING u.*""").format(sessions=self.sessions, users=self.users)
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            row = cur.execute(query, {"now": now, "hash": token_hash}).fetchone()
        return _user(row) if row else None

    def delete_session(self, token_hash: str) -> None:
        with self._connect() as conn:
            conn.execute(sql.SQL("DELETE FROM {} WHERE token_hash = %s").format(self.sessions), (token_hash,))

    def delete_expired_sessions(self, now: datetime) -> int:
        with self._connect() as conn:
            return conn.execute(sql.SQL("DELETE FROM {} WHERE expires_at <= %s").format(self.sessions),
                                (now,)).rowcount


def _user(row: dict) -> User:
    return User(id=row["id"], username=row["username"], display_name=row["display_name"], role=row["role"],
                active=row["active"], password_hash=row["password_hash"])
