"""Sign-in for the HTTP API: the /auth endpoints, and RequireSignIn, which refuses every request without a valid
session unless it is explicitly public.

Deny by default: RequireSignIn sits in front of every route, so a new endpoint is protected without anyone
remembering to protect it. Public are only:
- POST /auth/login and POST /auth/logout;
- GET /health (signed out it says only "ok" or "unavailable", no model names or problem details);
- with FRONTEND_DIST, GET/HEAD of the web app's own files (the page itself holds no data; everything it shows comes
  from the API).

Roles, also deny by default: an administrator may use every route; a user with the role "user" only those in
USER_ROUTES (asking questions, reading the library and the tag lists, their own password). Any other route answers
403 to them, including any endpoint added later until it is listed there. Two layers:
- RequireSignIn refuses an ordinary user's request whose method and path fit none of USER_ROUTES, before anything
  else happens (an upload, say, is never read);
- require_role, which runs before every API route, checks the route that actually matched, so an admin route whose
  path happens to fit a user template (/documents/stats next to /documents/{document_id}) is still refused.

A user whose password is a temporary one (new, or reset by an administrator) may only see who they are, choose a new
password and sign out, whatever their role; everything else answers 403 until they have (CHOOSE_PASSWORD_ROUTES).

The session token travels in an HttpOnly, SameSite=Strict cookie (Secure unless SESSION_COOKIE_SECURE=false), so
page scripts can't read it and other sites can't send it. The /docs pages and the OpenAPI schema need a session too.
"""

import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.routing import compile_path
from starlette.types import ASGIApp, Receive, Scope, Send

from rag.api.errors import backend_failure
from rag.api.schemas import ErrorResponse
from rag.auth.attempts import Attempt, SignInAttempts, TooManyAttempts, client_address
from rag.auth.manage import SamePassword, UserAdmin, UserNotFound, WrongCurrentPassword
from rag.auth.passwords import WeakPassword
from rag.auth.sessions import SESSION_COOKIE, Authenticator, TemporaryPasswordExpired
from rag.auth.store import User
from rag.config import Settings

logger = logging.getLogger(__name__)

SIGN_IN_REQUIRED = "Sign in required."
WRONG_CREDENTIALS = "Wrong username or password."
SIGN_IN_UNAVAILABLE = "Sign-in is unavailable right now. Try again shortly."
ADMIN_ONLY = "Only an administrator can do this."
CHOOSE_PASSWORD = "Choose a new password first."
PUBLIC = {("POST", "/auth/login"), ("POST", "/auth/logout"), ("GET", "/health"), ("HEAD", "/health")}
# All that a user with a temporary password may do, besides PUBLIC.
CHOOSE_PASSWORD_ROUTES = {("GET", "/auth/me"), ("PUT", "/auth/password")}
# What a signed-in user with the role "user" may do, as (method, route template). Everything else is for admins.
USER_ROUTES = {
    ("POST", "/auth/login"), ("POST", "/auth/logout"), ("GET", "/auth/me"), ("PUT", "/auth/password"),
    ("GET", "/health"),
    ("POST", "/chat"),
    ("GET", "/documents"), ("GET", "/documents/{document_id}"), ("GET", "/documents/{document_id}/file"),
    ("GET", "/tags"),
}
_USER_PATTERNS = [(method, compile_path(template)[0]) for method, template in USER_ROUTES]


def fits_user_route(method: str, path: str) -> bool:
    """Whether a request could be for one of USER_ROUTES (HEAD counts as GET). Only a first, early filter: which
    route really answers is checked by require_role."""
    method = "GET" if method == "HEAD" else method
    return any(m == method and pattern.match(path) for m, pattern in _USER_PATTERNS)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    new_password: Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class CurrentUser(BaseModel):
    username: str
    display_name: str
    role: str
    must_change_password: bool  # true while the password is a temporary one: nothing else is allowed until it is changed


def current_user_body(user: User) -> CurrentUser:
    return CurrentUser(username=user.username, display_name=user.display_name, role=user.role,
                       must_change_password=user.must_change_password)


def session_token(scope: Scope) -> str | None:
    """The session token from the request's cookie, if any."""
    return HTTPConnection(scope).cookies.get(SESSION_COOKIE) or None


def current_user(request: Request) -> User | None:
    """The signed-in user RequireSignIn found for this request, or None."""
    return getattr(request.state, "user", None)


def require_role(request: Request) -> None:
    """App-wide dependency (runs before every API route): users with the role "user" get 403 unless the route that
    matched is in USER_ROUTES. Requests without a user only get this far when they are public."""
    user = current_user(request)
    if user is None or user.role == "admin":
        return
    route = request.scope.get("route")
    method = "GET" if request.method == "HEAD" else request.method
    if (method, getattr(route, "path", None)) not in USER_ROUTES:
        raise HTTPException(status_code=403, detail=ADMIN_ONLY)


class RequireSignIn:
    """ASGI middleware: looks up the session cookie's user (request.state.user) and answers 401 to any request that
    isn't public when nobody is signed in. `web_app_path(method, path)` tells which requests are the web app's files."""

    def __init__(self, app: ASGIApp, get_auth: Callable[[], Authenticator],
                 web_app_path: Callable[[str, str], bool]):
        self.app = app
        self.get_auth = get_auth
        self.web_app_path = web_app_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method, path = scope["method"], scope["path"]
        public = (method, path) in PUBLIC or self.web_app_path(method, path)
        token = session_token(scope)
        user = None
        if token:
            try:
                user = await run_in_threadpool(lambda: self.get_auth().user_for(token))
            except Exception as error:
                logger.warning("Couldn't check a session", exc_info=error)
                if not public:  # fail closed: without a working session check, only public requests go on
                    await JSONResponse({"detail": SIGN_IN_UNAVAILABLE}, status_code=503)(scope, receive, send)
                    return
        if user is not None and user.must_change_password:
            if public:
                user = None  # public requests go on as if signed out (/health then gives no details)
            elif (method, path) not in CHOOSE_PASSWORD_ROUTES:
                await JSONResponse({"detail": CHOOSE_PASSWORD}, status_code=403)(scope, receive, send)
                return
        scope.setdefault("state", {})["user"] = user
        if user is None and not public:
            await JSONResponse({"detail": SIGN_IN_REQUIRED}, status_code=401)(scope, receive, send)
            return
        if user is not None and user.role != "admin" and not public and not fits_user_route(method, path):
            await JSONResponse({"detail": ADMIN_ONLY}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def auth_routes(settings: Settings, get_auth: Callable[[], Authenticator],
                get_admin: Callable[[], UserAdmin], attempts: SignInAttempts,
                password_attempts: SignInAttempts) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["auth"])
    cookie = {"httponly": True, "secure": settings.session_cookie_secure, "samesite": "strict", "path": "/"}

    def authenticator() -> Authenticator:
        try:
            return get_auth()
        except Exception as error:
            logger.error("Sign-in is unavailable", exc_info=error)
            raise HTTPException(status_code=503, detail=SIGN_IN_UNAVAILABLE) from None

    def start_attempt(counts: SignInAttempts, username: str, request: Request, what: str) -> tuple[Attempt, str]:
        """Count one password check, and the address it is counted for; 429 when there were too many wrong ones."""
        address = client_address(request.client.host if request.client else None,
                                 request.headers.getlist("x-forwarded-for"), settings.trusted_proxy_count)
        try:
            return counts.start(username, address), address
        except TooManyAttempts as error:
            logger.warning("Refused a %s for %r from %s: too many failed attempts", what, username[:64], address)
            raise HTTPException(status_code=429, detail=str(error),
                                headers={"Retry-After": str(error.retry_after)}) from None

    @router.post("/login", response_model=CurrentUser,
                 responses={401: {"model": ErrorResponse}, 429: {"model": ErrorResponse},
                            503: {"model": ErrorResponse}})
    def login(body: LoginRequest, request: Request, response: Response) -> CurrentUser:
        """Sign in: a right username and password set the session cookie. Any wrong detail gives the same 401.
        After too many wrong ones (rag.auth.attempts): 429 with Retry-After, even for the right password."""
        attempt, address = start_attempt(attempts, body.username, request, "sign-in")
        try:
            auth = authenticator()
            auth.sign_out(request.cookies.get(SESSION_COOKIE))  # a sign-in always starts a fresh session
            result = auth.sign_in(body.username, body.password)
        except TemporaryPasswordExpired as error:
            attempt.not_a_failure()  # the password was right
            logger.info("Sign-in for %r with an expired temporary password", body.username[:64])
            raise HTTPException(status_code=401, detail=str(error)) from None
        except HTTPException:  # authenticator(): sign-in is unavailable
            attempt.not_a_failure()
            raise
        except Exception as error:
            attempt.not_a_failure()
            failure = backend_failure(error)
            if failure is None:
                raise
            logger.warning("Sign-in failed on a backend error", exc_info=error)
            raise HTTPException(status_code=503, detail=SIGN_IN_UNAVAILABLE) from None
        if result is None:
            logger.info("Failed sign-in for %r from %s", body.username[:64], address)
            raise HTTPException(status_code=401, detail=WRONG_CREDENTIALS)
        attempt.succeeded()
        user, token = result
        logger.info("User %s signed in", user.username)
        response.set_cookie(SESSION_COOKIE, token, max_age=settings.session_hours * 3600, **cookie)
        return current_user_body(user)

    @router.post("/logout", status_code=204)
    def logout(request: Request) -> Response:
        """Sign out: ends this browser's session (if any) and removes its cookie. Always succeeds for the browser: if
        the database can't be reached, the cookie is still removed (the stored session then simply expires)."""
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            try:
                get_auth().sign_out(token)
            except Exception as error:
                logger.warning("Sign-out couldn't end the stored session", exc_info=error)
        response = Response(status_code=204)
        response.delete_cookie(SESSION_COOKIE, **cookie)
        return response

    @router.get("/me", response_model=CurrentUser, responses={401: {"model": ErrorResponse}})
    def me(request: Request) -> CurrentUser:
        """Who is signed in (401 when nobody is: RequireSignIn answers that before this runs)."""
        user = current_user(request)
        if user is None:  # not reachable through RequireSignIn; kept so the endpoint is safe on its own
            raise HTTPException(status_code=401, detail=SIGN_IN_REQUIRED)
        return current_user_body(user)

    @router.put("/password", status_code=204,
                responses={400: {"model": ErrorResponse}, 422: {"model": ErrorResponse}, 429: {"model": ErrorResponse},
                           503: {"model": ErrorResponse}})
    def change_password(body: PasswordChange, request: Request) -> Response:
        """Change your own password. Your other sessions end; this one stays signed in. With a
        temporary password this is the only way on: `current_password` is then the temporary one. After too many wrong
        current passwords (rag.auth.attempts): 429 with Retry-After, even for the right one."""
        user = current_user(request)
        if user is None:  # not reachable through RequireSignIn
            raise HTTPException(status_code=401, detail=SIGN_IN_REQUIRED)
        attempt, _ = start_attempt(password_attempts, user.username, request, "password change")
        try:
            get_admin().change_own_password(user, body.current_password, body.new_password,
                                            request.cookies.get(SESSION_COOKIE))
        except WrongCurrentPassword as error:
            raise HTTPException(status_code=400, detail=str(error)) from None
        except (WeakPassword, SamePassword) as error:
            attempt.not_a_failure()  # the current password was right
            raise HTTPException(status_code=422, detail=str(error)) from None
        except UserNotFound:
            attempt.not_a_failure()
            raise HTTPException(status_code=401, detail=SIGN_IN_REQUIRED) from None
        except Exception as error:
            attempt.not_a_failure()
            failure = backend_failure(error)
            if failure is None:
                raise
            raise HTTPException(status_code=failure[0], detail=failure[1]) from None
        attempt.succeeded()
        logger.info("User %s changed their password", user.username)
        return Response(status_code=204)

    return router
