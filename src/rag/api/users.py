"""User management for administrators: GET/POST /users, PATCH /users/{id}, PUT /users/{id}/password.

Only administrators reach these (rag.api.auth.require_role: /users is not in USER_ROUTES). The rules are in
rag.auth.manage; here they become HTTP answers. Passwords are never returned, echoed or logged.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal, TypeVar

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from rag.api.auth import current_user
from rag.api.errors import backend_failure
from rag.api.schemas import ErrorResponse
from rag.auth.manage import OwnAccount, UserAdmin, UserNotFound
from rag.auth.store import LastAdmin, User, UserExists

logger = logging.getLogger(__name__)

T = TypeVar("T")
NOT_FOUND = "No such user."
Password = Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class UserBody(BaseModel):
    id: int
    username: str
    display_name: str
    role: str
    active: bool
    created_at: datetime | None
    last_login_at: datetime | None


class UserListResponse(BaseModel):
    users: list[UserBody]


class NewUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    display_name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    role: Literal["user", "admin"]
    password: Password


class UserChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = None
    role: Literal["user", "admin"] | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def something_to_change(self):
        if self.display_name is None and self.role is None and self.active is None:
            raise ValueError("Give display_name, role or active.")
        return self


class NewPassword(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: Password


def user_body(user: User) -> UserBody:
    return UserBody(id=user.id, username=user.username, display_name=user.display_name, role=user.role,
                    active=user.active, created_at=user.created_at, last_login_at=user.last_login_at)


def call(action: Callable[[], T]) -> T:
    """Run a user change and turn its refusals into HTTP answers; a database that is down becomes a 503."""
    try:
        return action()
    except UserNotFound:
        raise HTTPException(status_code=404, detail=NOT_FOUND) from None
    except (UserExists, OwnAccount, LastAdmin) as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    except ValueError as error:  # InvalidUser, WeakPassword: the message says what to fix
        raise HTTPException(status_code=422, detail=str(error)) from None
    except Exception as error:
        failure = backend_failure(error)
        if failure is None:
            raise
        raise HTTPException(status_code=failure[0], detail=failure[1]) from None


def user_routes(get_admin: Callable[[], UserAdmin]) -> APIRouter:
    router = APIRouter(prefix="/users", tags=["users"])
    errors = {403: {"model": ErrorResponse}, 503: {"model": ErrorResponse}}

    @router.get("", response_model=UserListResponse, responses=errors)
    def list_users() -> UserListResponse:
        """Every user, active ones first."""
        return UserListResponse(users=[user_body(u) for u in call(lambda: get_admin().list())])

    @router.post("", status_code=201, response_model=UserBody,
                 responses={**errors, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}})
    def add_user(body: NewUser, request: Request) -> UserBody:
        """Add a user with a first password (at least 12 characters), to be given to them privately."""
        user = call(lambda: get_admin().add(body.username, body.display_name, body.role, body.password))
        logger.info("%s added user %s (%s)", actor(request).username, user.username, user.role)
        return user_body(user)

    @router.patch("/{user_id}", response_model=UserBody,
                  responses={**errors, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}})
    def change_user(user_id: int, body: UserChange, request: Request) -> UserBody:
        """Rename a user, change their role, or disable (ends their sessions at once) or enable them."""
        by = actor(request)
        user = call(lambda: get_admin().change(by, user_id, display_name=body.display_name, role=body.role,
                                               active=body.active))
        logger.info("%s changed user %s: %s", by.username, user.username,
                    body.model_dump(exclude_none=True, exclude={"display_name"}) or "display name")
        return user_body(user)

    @router.put("/{user_id}/password", status_code=204,
                responses={**errors, 404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}})
    def set_password(user_id: int, body: NewPassword, request: Request) -> Response:
        """Set a new password for a user (e.g. a forgotten one). Their sessions end: they sign in with the new one."""
        call(lambda: get_admin().set_password(user_id, body.password))
        logger.info("%s set a new password for user id %s", actor(request).username, user_id)
        return Response(status_code=204)

    return router


def actor(request: Request) -> User:
    user = current_user(request)
    assert user is not None, "RequireSignIn lets no request without a user reach /users"
    return user

