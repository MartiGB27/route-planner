"""Password hashing and tokens.

- Passwords: Argon2id, which salts every hash itself.
- Access token: a short-lived JWT (sub, role, type, iat, exp, jti).
- Refresh token: a long random string. Only its SHA-256 is stored, so a
  database leak does not give usable tokens; logout and rotation revoke it.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings
from app.core.errors import ApiError

_hasher = PasswordHasher()
# Checked when the email does not exist, so a login takes the same time
# whether the account exists or not.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    user_id: str, role: str, settings: Settings, now: datetime | None = None
) -> tuple[str, int]:
    """Return the JWT and its lifetime in seconds."""
    now = now or datetime.now(timezone.utc)
    lifetime = timedelta(minutes=settings.access_token_ttl_min)
    payload = {
        "sub": user_id,
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + lifetime).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm)
    return token, int(lifetime.total_seconds())


def decode_access_token(token: str, settings: Settings) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "type"]},
        )
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "token_expired", "The access token has expired") from None
    except jwt.InvalidTokenError:
        raise ApiError(401, "invalid_token", "The access token is not valid") from None
    if payload.get("type") != "access":
        raise ApiError(401, "invalid_token", "The access token is not valid")
    return payload


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    """Refresh tokens are long and random, so a fast hash is enough here."""
    return hashlib.sha256(token.encode()).hexdigest()
