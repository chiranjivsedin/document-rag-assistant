"""Managing users: what an administrator does on the Users page, and a user changing their own password.

The rules live here, not in the API, so the endpoints stay thin:
- an administrator never chooses or learns a user's password: adding a user, or resetting a password, makes a random
  temporary one, returned once and stored only as a hash. It works for TEMPORARY_PASSWORD_LIFETIME and only to choose
  a new password (rag.api.auth refuses everything else until then); a reset replaces the previous one at once;
- a password a user chooses must pass rag.auth.passwords.check_password;
- an administrator can't take away their own admin role or disable their own account (they would lock themselves
  out mid-change); the store separately refuses any change that leaves no active administrator (LastAdmin);
- a reset ends all of that user's sessions; a user changing their own password keeps
  only the session they changed it from, so a stolen session elsewhere stops working.
"""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Protocol

from rag.auth.passwords import check_password, generate_temporary_password, hash_password, verify_password
from rag.auth.sessions import token_hash
from rag.auth.store import User, check_username


TEMPORARY_PASSWORD_LIFETIME = timedelta(days=3)


class UserNotFound(Exception):
    pass


class OwnAccount(Exception):
    """An administrator tried to remove their own admin role or disable themselves."""

    def __init__(self):
        super().__init__("You can't remove your own administrator role or disable your own account. "
                         "Ask another administrator.")


class OwnPassword(Exception):
    """An administrator tried to reset their own password: it would sign them out before they could read it."""

    def __init__(self):
        super().__init__("Use Change password in the account menu for your own password.")


class WrongCurrentPassword(Exception):
    def __init__(self):
        super().__init__("Your current password is wrong.")


class SamePassword(ValueError):
    def __init__(self):
        super().__init__("The new password must be different from the current one.")


class ManagedUsers(Protocol):
    """What managing users needs from rag.auth.store.UserStore (the tests use an in-memory one)."""

    def add_user(self, username: str, display_name: str, role: str, password_hash: str,
                 temporary_until: datetime | None = None) -> User: ...
    def get_user_by_id(self, user_id: int) -> User | None: ...
    def list_users(self) -> list[User]: ...
    def update_user(self, user_id: int, *, display_name: str | None = None, role: str | None = None,
                    active: bool | None = None) -> User | None: ...
    def replace_password(self, user_id: int, password_hash: str, keep_session: str | None = None,
                         temporary_until: datetime | None = None, old_hash: str | None = None) -> bool: ...


class UserAdmin:
    def __init__(self, users: ManagedUsers, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.users = users
        self.now = now

    def list(self) -> list[User]:
        return self.users.list_users()

    def add(self, username: str, display_name: str, role: str) -> tuple[User, str]:
        """A new active user and their temporary password (the only time it is available). InvalidUser (a ValueError)
        says what can't be used; UserExists if the username is taken."""
        password = generate_temporary_password()
        user = self.users.add_user(check_username(username), display_name, role, hash_password(password),
                                   temporary_until=self.now() + TEMPORARY_PASSWORD_LIFETIME)
        return user, password

    def change(self, actor: User, user_id: int, *, display_name: str | None = None, role: str | None = None,
               active: bool | None = None) -> User:
        """Rename, change the role of, disable or enable a user. OwnAccount, LastAdmin, UserNotFound, InvalidUser."""
        if user_id == actor.id and (active is False or (role is not None and role != "admin")):
            raise OwnAccount()
        user = self.users.update_user(user_id, display_name=display_name, role=role, active=active)
        if user is None:
            raise UserNotFound()
        return user

    def reset_password(self, actor: User, user_id: int) -> tuple[User, str]:
        """A new temporary password for a user (e.g. a forgotten one), returned once. Their previous password,
        temporary or not, stops working and every session of theirs ends."""
        if user_id == actor.id:
            raise OwnPassword()
        user = self.users.get_user_by_id(user_id)
        if user is None:
            raise UserNotFound()
        password = generate_temporary_password()
        until = self.now() + TEMPORARY_PASSWORD_LIFETIME
        if not self.users.replace_password(user_id, hash_password(password), temporary_until=until):
            raise UserNotFound()
        return replace(user, temporary_password_expires_at=until), password

    def change_own_password(self, user: User, current: str, new: str, session_token: str | None) -> None:
        """The signed-in user changes their password: the current one must be right; other sessions end. This
        also replaces a temporary password by the user's own."""
        if not verify_password(user.password_hash, current):
            raise WrongCurrentPassword()
        if new == current:
            raise SamePassword()
        check_password(new, user.username)
        keep = token_hash(session_token) if session_token else None
        if not self.users.replace_password(user.id, hash_password(new), keep_session=keep,
                                           old_hash=user.password_hash):
            raise WrongCurrentPassword()  # an administrator reset it at the same moment: the reset stands
