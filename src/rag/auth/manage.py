"""Managing users: what an administrator does on the Users page, and a user changing their own password.

The rules live here, not in the API, so the endpoints stay thin:
- a new user's password, and every new password, must pass rag.auth.passwords.check_password;
- an administrator can't take away their own admin role or disable their own account (they would lock themselves
  out mid-change); the store separately refuses any change that leaves no active administrator (LastAdmin);
- a password set by an administrator ends all of that user's sessions; a user changing their own password keeps
  only the session they changed it from, so a stolen session elsewhere stops working.
"""

from typing import Protocol

from rag.auth.passwords import check_password, hash_password, verify_password
from rag.auth.sessions import token_hash
from rag.auth.store import User, check_username


class UserNotFound(Exception):
    pass


class OwnAccount(Exception):
    """An administrator tried to remove their own admin role or disable themselves."""

    def __init__(self):
        super().__init__("You can't remove your own administrator role or disable your own account. "
                         "Ask another administrator.")


class WrongCurrentPassword(Exception):
    def __init__(self):
        super().__init__("Your current password is wrong.")


class SamePassword(ValueError):
    def __init__(self):
        super().__init__("The new password must be different from the current one.")


class ManagedUsers(Protocol):
    """What managing users needs from rag.auth.store.UserStore (the tests use an in-memory one)."""

    def add_user(self, username: str, display_name: str, role: str, password_hash: str) -> User: ...
    def get_user_by_id(self, user_id: int) -> User | None: ...
    def list_users(self) -> list[User]: ...
    def update_user(self, user_id: int, *, display_name: str | None = None, role: str | None = None,
                    active: bool | None = None) -> User | None: ...
    def replace_password(self, user_id: int, password_hash: str, keep_session: str | None = None) -> bool: ...


class UserAdmin:
    def __init__(self, users: ManagedUsers):
        self.users = users

    def list(self) -> list[User]:
        return self.users.list_users()

    def add(self, username: str, display_name: str, role: str, password: str) -> User:
        """A new active user. InvalidUser / WeakPassword (both ValueError) say what can't be used; UserExists if the
        username is taken."""
        name = check_username(username)
        check_password(password, name)
        return self.users.add_user(name, display_name, role, hash_password(password))

    def change(self, actor: User, user_id: int, *, display_name: str | None = None, role: str | None = None,
               active: bool | None = None) -> User:
        """Rename, change the role of, disable or enable a user. OwnAccount, LastAdmin, UserNotFound, InvalidUser."""
        if user_id == actor.id and (active is False or (role is not None and role != "admin")):
            raise OwnAccount()
        user = self.users.update_user(user_id, display_name=display_name, role=role, active=active)
        if user is None:
            raise UserNotFound()
        return user

    def set_password(self, user_id: int, password: str) -> None:
        """An administrator sets a new password (e.g. a forgotten one): every session of that user ends."""
        user = self.users.get_user_by_id(user_id)
        if user is None:
            raise UserNotFound()
        check_password(password, user.username)
        if not self.users.replace_password(user_id, hash_password(password)):
            raise UserNotFound()

    def change_own_password(self, user: User, current: str, new: str, session_token: str | None) -> None:
        """The signed-in user changes their password: the current one must be right; other sessions end."""
        if not verify_password(user.password_hash, current):
            raise WrongCurrentPassword()
        if new == current:
            raise SamePassword()
        check_password(new, user.username)
        keep = token_hash(session_token) if session_token else None
        if not self.users.replace_password(user.id, hash_password(new), keep_session=keep):
            raise UserNotFound()
