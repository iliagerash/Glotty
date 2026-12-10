"""
Account and session rules, independent of HTTP (glotty.auth.routes is the API).
Every function takes the request's database session and leaves committing to
the caller.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from glotty.auth import security
from glotty.models import OneTimeToken, RefreshToken, User


class AuthError(Exception):
    """A refused auth operation; `status` is the HTTP status the API answers with."""

    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


INVALID_CREDENTIALS = "Invalid email or password."
INVALID_LINK = "This link is invalid or has expired."


def normalize_email(email: str) -> str:
    return email.strip()


def find_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == normalize_email(email).lower()))


def check_password_rules(password: str) -> None:
    if not security.PASSWORD_MIN <= len(password) <= security.PASSWORD_MAX:
        raise AuthError(f"Passwords are {security.PASSWORD_MIN} to {security.PASSWORD_MAX} characters.", 422)


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str
    user: User


def _issue(db: Session, user: User, family: uuid.UUID | None, user_agent: str | None, ip: str | None) -> Tokens:
    refresh = security.opaque_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            family_id=family or uuid.uuid4(),
            token_hash=security.token_hash(refresh),
            expires_at=security.now() + security.REFRESH_TTL,
            user_agent=(user_agent or "")[:500] or None,
            ip=ip,
        )
    )
    return Tokens(security.access_token(user.id, user.token_version), refresh, user)


def register(db: Session, email: str, password: str, name: str | None, user_agent=None, ip=None) -> Tokens:
    check_password_rules(password)
    if find_user_by_email(db, email):
        raise AuthError("An account with this email already exists.", 409)
    user = User(
        email=normalize_email(email), name=name, password_hash=security.hash_password(password), token_version=0
    )
    db.add(user)
    db.flush()
    return _issue(db, user, None, user_agent, ip)


def login(db: Session, email: str, password: str, user_agent=None, ip=None) -> Tokens:
    user = find_user_by_email(db, email)
    # Same answer, and the same hashing work, for an unknown email and a wrong password.
    if not security.verify_password(user.password_hash if user else None, password) or user is None:
        raise AuthError(INVALID_CREDENTIALS)
    if security.needs_rehash(user.password_hash):  # type: ignore[arg-type]
        user.password_hash = security.hash_password(password)
    return _issue(db, user, None, user_agent, ip)


def _revoke_family(db: Session, family: uuid.UUID) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=security.now())
    )


def revoke_all(db: Session, user: User) -> None:
    """Every refresh token of the user, and (by bumping the version) every access token."""
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=security.now())
    )
    user.token_version += 1


def refresh(db: Session, token: str, user_agent=None, ip=None) -> Tokens:
    """Rotates a refresh token. A token presented twice means it was copied: its whole family is revoked."""
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == security.token_hash(token)).with_for_update())
    if row is None:
        raise AuthError("Session expired. Sign in again.")
    if row.used_at is not None or row.revoked_at is not None:
        _revoke_family(db, row.family_id)
        # Committed here, not by the caller: the request fails, the revocation must stay.
        db.commit()
        raise AuthError("Session expired. Sign in again.")
    if row.expires_at <= security.now():
        raise AuthError("Session expired. Sign in again.")
    user = db.get(User, row.user_id)
    if user is None:
        raise AuthError("Session expired. Sign in again.")
    row.used_at = security.now()
    return _issue(db, user, row.family_id, user_agent, ip)


def logout(db: Session, token: str | None) -> None:
    if not token:
        return
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == security.token_hash(token)))
    if row is not None:
        _revoke_family(db, row.family_id)


def user_for_access_token(db: Session, token: str) -> User | None:
    claims = security.read_access_token(token)
    if claims is None:
        return None
    user = db.get(User, claims.user_id)
    if user is None or user.token_version != claims.token_version:
        return None
    return user


# --- one-time tokens: email verification and password reset ----------------------


def one_time_token(db: Session, user: User, purpose: str) -> str:
    """A new single-use token; earlier unused ones for the same purpose stop working."""
    db.execute(
        update(OneTimeToken)
        .where(OneTimeToken.user_id == user.id, OneTimeToken.purpose == purpose, OneTimeToken.used_at.is_(None))
        .values(used_at=security.now())
    )
    token = security.opaque_token()
    ttl = security.VERIFY_EMAIL_TTL if purpose == "verify_email" else security.RESET_PASSWORD_TTL
    db.add(
        OneTimeToken(
            user_id=user.id, purpose=purpose, token_hash=security.token_hash(token), expires_at=security.now() + ttl
        )
    )
    return token


def _use_one_time(db: Session, token: str, purpose: str) -> User:
    row = db.scalar(
        select(OneTimeToken)
        .where(OneTimeToken.token_hash == security.token_hash(token), OneTimeToken.purpose == purpose)
        .with_for_update()
    )
    if row is None or row.used_at is not None or row.expires_at <= security.now():
        raise AuthError(INVALID_LINK, 400)
    row.used_at = security.now()
    user = db.get(User, row.user_id)
    if user is None:
        raise AuthError(INVALID_LINK, 400)
    return user


def verify_email(db: Session, token: str) -> User:
    user = _use_one_time(db, token, "verify_email")
    user.email_verified_at = user.email_verified_at or security.now()
    return user


def reset_password(db: Session, token: str, password: str) -> User:
    check_password_rules(password)
    user = _use_one_time(db, token, "reset_password")
    user.password_hash = security.hash_password(password)
    # Whoever could reach the inbox has proved it; an unverified address becomes verified.
    user.email_verified_at = user.email_verified_at or security.now()
    revoke_all(db, user)
    return user


def change_password(db: Session, user: User, current: str, new: str) -> None:
    if user.password_hash and not security.verify_password(user.password_hash, current):
        raise AuthError("The current password is wrong.", 403)
    check_password_rules(new)
    user.password_hash = security.hash_password(new)
    revoke_all(db, user)


def delete_account(db: Session, user: User, password: str | None) -> int:
    """
    Deletes the account and everything that belongs to it. The learner's events
    go through public.erase_user_events, the only way an event row is deleted.
    Returns the number of events erased.
    """
    if user.password_hash and not security.verify_password(user.password_hash, password or ""):
        raise AuthError("The password is wrong.", 403)
    erased = db.execute(text("SELECT public.erase_user_events(:id)"), {"id": user.id}).scalar_one()
    db.delete(user)
    return erased
