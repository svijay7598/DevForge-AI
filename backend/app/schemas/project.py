"""Project request and response schemas."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from app.models.enums import ProjectRole, ProjectStatus

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def slugify(value: str) -> str:
    """Derive a URL-safe slug. Not reversible, and not a unique guarantee —
    the repository checks uniqueness within the organization."""
    lowered = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return re.sub(r"-{2,}", "-", lowered)[:100] or "project"


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    slug: str | None = Field(default=None, max_length=100)
    status: ProjectStatus = ProjectStatus.DRAFT
    tech_stack: dict[str, Any] = Field(default_factory=dict)
    llm_preferences: dict[str, Any] = Field(default_factory=dict)

    @field_validator("slug")
    @classmethod
    def _check_slug(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not SLUG_PATTERN.match(value):
            raise ValueError(
                "Slug must be lowercase alphanumeric words separated by single hyphens"
            )
        return value


class ProjectUpdate(BaseModel):
    """Every field optional — this is a partial update.

    ``slug`` is intentionally absent: changing it would break every URL and
    every stored reference. Create a new project instead.
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    status: ProjectStatus | None = None
    tech_stack: dict[str, Any] | None = None
    llm_preferences: dict[str, Any] | None = None


class ProjectMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    email: EmailStr
    full_name: str
    role: ProjectRole

    @model_validator(mode="before")
    @classmethod
    def _flatten_user(cls, data: Any) -> Any:
        """Accept a ``ProjectMember`` ORM row directly.

        ``email`` and ``full_name`` live on the related ``user``, and
        ``from_attributes`` does not traverse relationships. Without this,
        validating a ``Project`` whose ``members`` are ORM rows fails on every
        member — and it fails *inside* the response model, so the route cannot
        patch it up afterwards.

        The related user must already be loaded; every query that returns
        members eager-loads it.
        """
        if isinstance(data, dict):
            return data
        user = getattr(data, "user", None)
        if user is None:
            return data
        return {
            "user_id": data.user_id,
            "role": data.role,
            "email": user.email,
            "full_name": user.full_name,
        }


class ProjectMemberAdd(BaseModel):
    user_id: uuid.UUID
    role: ProjectRole = ProjectRole.CONTRIBUTOR


class ProjectSettingsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    tech_stack: dict[str, Any] = Field(default_factory=dict)
    llm_preferences: dict[str, Any] = Field(default_factory=dict)


class ProjectSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    status: ProjectStatus
    created_at: datetime
    updated_at: datetime


class ProjectResponse(ProjectSummary):
    organization_id: uuid.UUID
    created_by_id: uuid.UUID
    settings: ProjectSettingsResponse | None = None
    members: list[ProjectMemberResponse] = Field(default_factory=list)


class ProjectListResponse(BaseModel):
    items: list[ProjectSummary]
    total: int
    limit: int
    offset: int


class DashboardStats(BaseModel):
    """Phase 2 dashboard counters.

    Only what actually exists is reported. Document, requirement and token
    counters arrive with the phases that produce them rather than being
    rendered as zeros that look like data.
    """

    total_projects: int
    active_projects: int
    draft_projects: int
    archived_projects: int
    organization_members: int
