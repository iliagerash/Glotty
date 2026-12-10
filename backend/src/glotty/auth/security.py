"""
Password hashing and tokens.

- Passwords: argon2id (argon2-cffi defaults), rehashed on sign-in when the parameters change.
- Access tokens: HS256 JWTs, 15 minutes, carrying only the user id, the expiry and the user's token version.
- Refresh and one-time tokens: random, opaque, stored only as SHA-256 hashes.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from glotty.config import settings

ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=30)
VERIFY_EMAIL_TTL = timedelta(hours=24)
RESET_PASSWORD_TTL = timedelta(hours=1)
PASSWORD_MIN, PASSWORD_MAX = 10, 256

_hasher = PasswordHasher()
# Verified against when the email is unknown, so a wrong email costs the same time as a wrong password.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def now() -> datetime:
    return datetime.now(UTC)


def _secret() -> str:
    secret = settings().jwt_secret
    if not secret or len(secret) < 32:
        raise RuntimeError("GLOTTY_JWT_SECRET must be set to a random string of at least 32 characters")
    return secret


def access_token(user_id: uuid.UUID, token_version: int) -> str:
    issued = now()
    claims = {"sub": str(user_id), "ver": token_version, "typ": "access", "iat": issued, "exp": issued + ACCESS_TTL}
    return jwt.encode(claims, _secret(), algorithm="HS256")


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    token_version: int


def read_access_token(token: str) -> AccessClaims | None:
    """The claims of a valid, unexpired access token; None for anything else."""
    try:
        claims = jwt.decode(token, _secret(), algorithms=["HS256"], options={"require": ["sub", "exp", "ver", "typ"]})
        if claims["typ"] != "access" or not isinstance(claims["ver"], int):
            return None
        return AccessClaims(uuid.UUID(claims["sub"]), claims["ver"])
    except (jwt.PyJWTError, ValueError):
        return None


def opaque_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
