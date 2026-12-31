"""Authentication request and response schemas."""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.enums import OrganizationRole

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MIN_PASSWORD_LENGTH = 12


def _validate_password(value: str) -> str:
    """Length first, then variety.

    Length is the dominant factor in resisting offline cracking, so the
    minimum is 12 rather than the traditional 8. The character-class rule is
    kept deliberately mild — rules that are too strict push people toward
    `Password1!` and a sticky note.
    """
    if len(value) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(value) > 128:
        raise ValueError("Password must be at most 128 characters")
    is_single_case = value.lower() == value or value.upper() == value
    if is_single_case and not any(c.isdigit() for c in value):
        raise ValueError("Password must contain either mixed case or at least one digit")
    return value


class RegisterRequest(BaseModel):
    """Registration creates a user *and* their first organization.

    A user with no organization has nothing they can do, so making the two
    atomic avoids a dead-end account.
    """

    email: EmailStr
    password: str
    full_name: str = Field(min_length=1, max_length=200)
    organization_name: str = Field(min_length=1, max_length=200)

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        return _validate_password(value)

    @field_validator("email")
    @classmethod
    def _normalise_email(cls, value: str) -> str:
        return value.lower().strip()


class LoginRequest(BaseModel):
    email: EmailStr
    password: str

    @field_validator("email")
    @classmethod
    def _normalise_email(cls, value: str) -> str:
        return value.lower().strip()


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105 - a scheme name, not a secret
    expires_at: datetime


class OrganizationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    role: OrganizationRole


class UserResponse(BaseModel):
    """The authenticated user.

    Note what is absent: ``hashed_password`` has no field here, so it cannot
    be serialised by accident.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime


class CurrentUserResponse(UserResponse):
    organizations: list[OrganizationSummary] = Field(default_factory=list)
    active_organization_id: uuid.UUID | None = None
    permissions: list[str] = Field(default_factory=list)
