"""Projects — the unit of work, and the scope for all document isolation."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import ProjectStatus

if TYPE_CHECKING:
    from app.models.identity import Organization, User


class Project(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "projects"
    __table_args__ = (
        # Slugs are unique per organization, not globally — two tenants may
        # both have a "billing-rewrite".
        UniqueConstraint("organization_id", "slug", name="uq_project_org_slug"),
        Index("ix_project_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default=ProjectStatus.DRAFT.value
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    organization: Mapped[Organization] = relationship(back_populates="projects")
    created_by: Mapped[User] = relationship()
    members: Mapped[list[ProjectMember]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    settings: Mapped[ProjectSettings | None] = relationship(
        back_populates="project", cascade="all, delete-orphan", uselist=False
    )


class ProjectMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Explicit project membership.

    Absence of a row does not automatically deny access: an organization
    admin can reach every project in their organization. A row *narrows or
    grants* access for an ordinary member.
    """

    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_member"),
        Index("ix_project_member_user", "user_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(50), nullable=False)

    project: Mapped[Project] = relationship(back_populates="members")
    user: Mapped[User] = relationship()


class ProjectSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-project configuration.

    ``tech_stack`` and ``llm_preferences`` are JSONB because their shape is
    still moving: the technology stack is free-form today, and LLM routing
    preferences are defined properly in Phase 10. Settling on columns now
    would guarantee a migration later.
    """

    __tablename__ = "project_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    tech_stack: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    llm_preferences: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    project: Mapped[Project] = relationship(back_populates="settings")
