"""Project repositories — tenant-scoped by construction."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.models.project import Project, ProjectMember, ProjectSettings
from app.repositories.base import Repository, TenantScopedRepository


class ProjectRepository(TenantScopedRepository[Project]):
    model = Project

    async def get_by_slug(self, slug: str) -> Project | None:
        stmt = self.scoped().where(Project.slug == slug)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def slug_exists(self, slug: str, *, exclude_id: uuid.UUID | None = None) -> bool:
        # Includes soft-deleted rows: the unique constraint does not know
        # about deleted_at, so reusing the slug of an archived project would
        # raise an IntegrityError rather than a clean validation message.
        stmt = self.scoped(include_deleted=True).where(Project.slug == slug)
        if exclude_id is not None:
            stmt = stmt.where(Project.id != exclude_id)
        result = await self.session.execute(stmt)
        return result.first() is not None

    async def get_with_detail(self, project_id: uuid.UUID) -> Project | None:
        stmt = (
            self.scoped()
            .where(Project.id == project_id)
            .options(
                selectinload(Project.settings),
                selectinload(Project.created_by),
                selectinload(Project.members).selectinload(ProjectMember.user),
            )
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_visible(
        self,
        *,
        user_id: uuid.UUID,
        can_see_all: bool,
        status: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[Project]:
        """Projects this user may see, within their organization.

        ``can_see_all`` is true for organization admins and owners. Everyone
        else sees projects they created or are an explicit member of. The
        organization filter from :meth:`scoped` always applies on top.
        """
        stmt = self.scoped().options(selectinload(Project.created_by))

        if not can_see_all:
            member_projects = select(ProjectMember.project_id).where(
                ProjectMember.user_id == user_id
            )
            stmt = stmt.where(
                (Project.created_by_id == user_id) | (Project.id.in_(member_projects))
            )

        if status:
            stmt = stmt.where(Project.status == status)
        if search:
            pattern = f"%{search.lower()}%"
            stmt = stmt.where(
                func.lower(Project.name).like(pattern) | func.lower(Project.slug).like(pattern)
            )

        stmt = stmt.order_by(Project.created_at.desc()).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def count_visible(
        self,
        *,
        user_id: uuid.UUID,
        can_see_all: bool,
        status: str | None = None,
    ) -> int:
        stmt = self.scoped()
        if not can_see_all:
            member_projects = select(ProjectMember.project_id).where(
                ProjectMember.user_id == user_id
            )
            stmt = stmt.where(
                (Project.created_by_id == user_id) | (Project.id.in_(member_projects))
            )
        if status:
            stmt = stmt.where(Project.status == status)
        result = await self.session.execute(select(func.count()).select_from(stmt.subquery()))
        return int(result.scalar_one())

    async def count_by_status(self) -> dict[str, int]:
        stmt = (
            select(Project.status, func.count())
            .where(
                Project.organization_id == self.organization_id,
                Project.deleted_at.is_(None),
            )
            .group_by(Project.status)
        )
        result = await self.session.execute(stmt)
        return {status: int(count) for status, count in result.all()}


class ProjectMemberRepository(Repository[ProjectMember]):
    model = ProjectMember

    async def get_membership(
        self, *, project_id: uuid.UUID, user_id: uuid.UUID
    ) -> ProjectMember | None:
        stmt = select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_project(self, project_id: uuid.UUID) -> Sequence[ProjectMember]:
        stmt = (
            select(ProjectMember)
            .where(ProjectMember.project_id == project_id)
            .options(selectinload(ProjectMember.user))
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()


class ProjectSettingsRepository(Repository[ProjectSettings]):
    model = ProjectSettings

    async def get_for_project(self, project_id: uuid.UUID) -> ProjectSettings | None:
        stmt = select(ProjectSettings).where(ProjectSettings.project_id == project_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
