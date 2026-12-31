"""Password hashing and JWT handling.

Deliberately framework-free: no FastAPI imports here, so this module is
trivially unit-testable and reusable from the worker and the MCP server.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import jwt
from pwdlib import PasswordHash

from app.core.config import Settings

# argon2id with the library's recommended parameters. `verify_and_update`
# gives us transparent rehashing when those parameters change.
_password_hash = PasswordHash.recommended()

ALGORITHM_ALLOWLIST = frozenset({"HS256", "HS384", "HS512"})


class TokenType(StrEnum):
    ACCESS = "access"  # noqa: S105 - a token *type*, not a secret
    REFRESH = "refresh"  # noqa: S105


class TokenError(Exception):
    """Raised when a token is missing, malformed, expired or the wrong type."""


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    """The verified contents of an access token."""

    user_id: uuid.UUID
    organization_id: uuid.UUID | None
    email: str
    issued_at: datetime
    expires_at: datetime
    jti: str


# --------------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    """Verify a password. Never raises on a malformed hash — returns False."""
    try:
        return _password_hash.verify(password, hashed)
    except Exception:
        return False


def needs_rehash(hashed: str) -> bool:
    """True when the stored hash uses outdated parameters."""
    try:
        return _password_hash.verify_and_update("", hashed)[1] is not None
    except Exception:
        return False


# ------------------------------------------------------------------------ tokens
def _require_secret(settings: Settings) -> str:
    secret = settings.jwt_secret.get_secret_value()
    if not secret:
        raise TokenError(
            "JWT_SECRET is not configured. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(64))"'
        )
    return secret


def _algorithm(settings: Settings) -> str:
    algorithm = settings.jwt_algorithm
    # Pinning the algorithm set is what prevents the classic `alg: none` and
    # algorithm-confusion attacks.
    if algorithm not in ALGORITHM_ALLOWLIST:
        raise TokenError(f"Unsupported JWT algorithm {algorithm!r}")
    return algorithm


def create_access_token(
    *,
    settings: Settings,
    user_id: uuid.UUID,
    email: str,
    organization_id: uuid.UUID | None,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    """Return ``(token, expires_at)``."""
    issued = now or datetime.now(UTC)
    expires = issued + timedelta(minutes=settings.access_token_expire_minutes)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "org": str(organization_id) if organization_id else None,
        "type": TokenType.ACCESS.value,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
        "jti": secrets.token_urlsafe(16),
    }
    token = jwt.encode(payload, _require_secret(settings), algorithm=_algorithm(settings))
    return token, expires


def decode_access_token(token: str, *, settings: Settings) -> AccessTokenClaims:
    """Verify and decode an access token, or raise :class:`TokenError`."""
    try:
        payload = jwt.decode(
            token,
            _require_secret(settings),
            algorithms=[_algorithm(settings)],
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenError("Token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise TokenError("Token is invalid") from exc

    if payload.get("type") != TokenType.ACCESS.value:
        # A refresh token must never be accepted as an access token.
        raise TokenError("Token is not an access token")

    try:
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise TokenError("Token subject is not a valid user id") from exc

    raw_org = payload.get("org")
    try:
        organization_id = uuid.UUID(raw_org) if raw_org else None
    except ValueError as exc:
        raise TokenError("Token organization is not a valid id") from exc

    return AccessTokenClaims(
        user_id=user_id,
        organization_id=organization_id,
        email=payload.get("email", ""),
        issued_at=datetime.fromtimestamp(payload["iat"], tz=UTC),
        expires_at=datetime.fromtimestamp(payload["exp"], tz=UTC),
        jti=payload.get("jti", ""),
    )


# ---------------------------------------------------------------- refresh tokens
def generate_refresh_token() -> str:
    """A high-entropy opaque token. Not a JWT — it carries no claims."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    """SHA-256 of the token.

    Only the hash is persisted, so a database leak does not hand an attacker
    usable refresh tokens. A fast hash is correct here precisely because the
    input is 48 bytes of entropy rather than a human-chosen password.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def refresh_token_expiry(settings: Settings, *, now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)) + timedelta(days=settings.refresh_token_expire_days)
