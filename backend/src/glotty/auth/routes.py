"""
/v1/auth: the API that web and mobile sign in with. Design in the plan's
Backend split section, Auth.

Tokens: the access token is returned in the body (the web app keeps it in
memory). The refresh token goes in an HttpOnly, Secure, SameSite=Strict cookie
scoped to /v1/auth for the web (`client: "web"`, the default), or in the body
for mobile (`client: "mobile"`, kept in the device's secure storage).
"""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from glotty import db as database
from glotty.auth import email as mail
from glotty.auth import security, service
from glotty.auth.ratelimit import (
    EMAIL_PER_ACCOUNT,
    EMAIL_PER_IP,
    LOGIN_PER_ACCOUNT,
    LOGIN_PER_IP,
    REGISTER_PER_IP,
    limiter,
)
from glotty.config import settings
from glotty.models import User

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/auth", tags=["auth"])

COOKIE = "glotty_refresh"
COOKIE_PATH = "/v1/auth"
DB = Annotated[Session, Depends(database.get_session)]
Client = Literal["web", "mobile"]


# --- models -----------------------------------------------------------------------


class UserOut(BaseModel):
    id: str
    email: str
    name: str | None
    email_verified: bool
    has_password: bool

    @classmethod
    def of(cls, u: User) -> "UserOut":
        return cls(id=str(u.id), email=u.email, name=u.name, email_verified=u.email_verified_at is not None,
                   has_password=u.password_hash is not None)  # fmt: skip


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = int(security.ACCESS_TTL.total_seconds())
    # Only for client "mobile"; the web gets it as a cookie.
    refresh_token: str | None = None
    user: UserOut


class RegisterIn(BaseModel):
    email: EmailStr
    password: str
    name: str | None = Field(default=None, max_length=200)
    client: Client = "web"


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    client: Client = "web"


class RefreshIn(BaseModel):
    # Mobile sends it here; the web sends the cookie.
    refresh_token: str | None = None
    client: Client = "web"


class TokenIn(BaseModel):
    token: str


class EmailIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str
    password: str


class ChangePasswordIn(BaseModel):
    current_password: str = ""
    new_password: str


class DeleteIn(BaseModel):
    password: str | None = None


# --- helpers ----------------------------------------------------------------------


def _ip(request: Request) -> str:
    # Behind the reverse proxy, uvicorn --proxy-headers puts the client's address here.
    return request.client.host if request.client else "unknown"


def _limit(key: str, rule: tuple[int, int]) -> None:
    wait = limiter.hit(key, *rule)
    if wait is not None:
        raise HTTPException(429, "Too many attempts. Try again later.", headers={"Retry-After": str(int(wait) + 1)})


def _fail(err: service.AuthError) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if err.status == 401 else None
    return HTTPException(err.status, str(err), headers=headers)


def _tokens(response: Response, tokens: service.Tokens, client: Client) -> TokenOut:
    out = TokenOut(access_token=tokens.access_token, user=UserOut.of(tokens.user))
    if client == "mobile":
        out.refresh_token = tokens.refresh_token
    else:
        response.set_cookie(
            COOKIE,
            tokens.refresh_token,
            max_age=int(security.REFRESH_TTL.total_seconds()),
            path=COOKIE_PATH,
            httponly=True,
            secure=settings().cookie_secure,
            samesite="strict",
        )
    return out


def _clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True, secure=settings().cookie_secure, samesite="strict")


def _deliver(message: mail.Email) -> None:
    """Runs after the response: a failed send is logged, not hidden; the user can ask again."""
    try:
        mail.send(message)
    except Exception:
        log.exception("sending %r to %s failed", message.subject, message.to)


_bearer = HTTPBearer(auto_error=False)


def current_user(db: DB, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> User:
    """The signed-in user, from the access token only: the API never takes a user id from the request."""
    user = service.user_for_access_token(db, credentials.credentials) if credentials else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in.", headers={"WWW-Authenticate": "Bearer"})
    return user


CurrentUser = Annotated[User, Depends(current_user)]


# --- endpoints --------------------------------------------------------------------


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: DB, tasks: BackgroundTasks) -> TokenOut:
    _limit(f"register:ip:{_ip(request)}", REGISTER_PER_IP)
    try:
        tokens = service.register(
            db, body.email, body.password, body.name, request.headers.get("user-agent"), _ip(request)
        )
    except service.AuthError as err:
        raise _fail(err) from None
    token = service.one_time_token(db, tokens.user, "verify_email")
    db.commit()
    tasks.add_task(_deliver, mail.verification_email(tokens.user.email, token))
    return _tokens(response, tokens, body.client)


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: DB) -> TokenOut:
    _limit(f"login:ip:{_ip(request)}", LOGIN_PER_IP)
    _limit(f"login:account:{body.email.lower()}", LOGIN_PER_ACCOUNT)
    try:
        tokens = service.login(db, body.email, body.password, request.headers.get("user-agent"), _ip(request))
    except service.AuthError as err:
        raise _fail(err) from None
    db.commit()
    return _tokens(response, tokens, body.client)


@router.post("/refresh")
def refresh(
    body: RefreshIn,
    request: Request,
    response: Response,
    db: DB,
    glotty_refresh: Annotated[str | None, Cookie()] = None,
) -> TokenOut:
    token = body.refresh_token or glotty_refresh
    if not token:
        raise HTTPException(401, "Not signed in.", headers={"WWW-Authenticate": "Bearer"})
    try:
        tokens = service.refresh(db, token, request.headers.get("user-agent"), _ip(request))
    except service.AuthError as err:
        _clear_cookie(response)
        raise _fail(err) from None
    db.commit()
    return _tokens(response, tokens, "mobile" if body.refresh_token else body.client)


@router.post("/logout", status_code=204)
def logout(body: RefreshIn, response: Response, db: DB, glotty_refresh: Annotated[str | None, Cookie()] = None) -> None:
    service.logout(db, body.refresh_token or glotty_refresh)
    db.commit()
    _clear_cookie(response)


@router.get("/me")
def me(user: CurrentUser) -> UserOut:
    return UserOut.of(user)


@router.delete("/me", status_code=204)
def delete_me(body: DeleteIn, user: CurrentUser, response: Response, db: DB) -> None:
    """Deletes the account and all of the learner's data. Required in-app by the App Store once sign-up exists."""
    try:
        service.delete_account(db, user, body.password)
    except service.AuthError as err:
        raise _fail(err) from None
    db.commit()
    _clear_cookie(response)


@router.post("/email/verify")
def verify_email(body: TokenIn, db: DB) -> UserOut:
    try:
        user = service.verify_email(db, body.token)
    except service.AuthError as err:
        raise _fail(err) from None
    db.commit()
    return UserOut.of(user)


@router.post("/email/resend", status_code=202)
def resend_verification(user: CurrentUser, request: Request, db: DB, tasks: BackgroundTasks) -> None:
    _limit(f"email:ip:{_ip(request)}", EMAIL_PER_IP)
    _limit(f"email:account:{user.id}", EMAIL_PER_ACCOUNT)
    if user.email_verified_at is not None:
        return
    token = service.one_time_token(db, user, "verify_email")
    db.commit()
    tasks.add_task(_deliver, mail.verification_email(user.email, token))


@router.post("/password/forgot", status_code=202)
def forgot_password(body: EmailIn, request: Request, db: DB, tasks: BackgroundTasks) -> None:
    """Always 202, whether or not the email has an account."""
    _limit(f"email:ip:{_ip(request)}", EMAIL_PER_IP)
    _limit(f"email:account:{body.email.lower()}", EMAIL_PER_ACCOUNT)
    user = service.find_user_by_email(db, body.email)
    if user is None:
        return
    token = service.one_time_token(db, user, "reset_password")
    db.commit()
    tasks.add_task(_deliver, mail.reset_email(user.email, token))


@router.post("/password/reset", status_code=204)
def reset_password(body: ResetIn, db: DB) -> None:
    """Sets a new password from an emailed link and signs out every device."""
    try:
        service.reset_password(db, body.token, body.password)
    except service.AuthError as err:
        raise _fail(err) from None
    db.commit()


@router.post("/password/change", status_code=204)
def change_password(body: ChangePasswordIn, user: CurrentUser, response: Response, db: DB) -> None:
    """Changes the password and signs out every device, this one included."""
    try:
        service.change_password(db, user, body.current_password, body.new_password)
    except service.AuthError as err:
        raise _fail(err) from None
    db.commit()
    _clear_cookie(response)
