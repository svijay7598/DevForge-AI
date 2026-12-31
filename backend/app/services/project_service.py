"""Project business logic.

Every method takes an :class:`AuthContext` and checks permission before
touching data. The repository is constructed with the caller's organization
id, so even a bug here cannot reach another tenant's rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.models.enums import Permission, ProjectRole, ProjectStatus
from app.models.project import Project, ProjectMember, ProjectSettings
from app.repositories.audit_repository import AuditRepository
from app.repositories.identity_repository import OrganizationMemberRepository
from app.repositories.project_repository import (
    ProjectMemberRepository,
    ProjectRepository,
    ProjectSettingsRepository,
)
from app.schemas.project import ProjectCreate, ProjectUpdate, slugify
from app.services.authorization import AuthContext

logger = get_logger(__name__)


class ProjectService:
    def __init__(self, session: AsyncSession, context: AuthContext) -> None:
        self.session = session
        self.context = context
        self.projects = ProjectRepository(session, context.organization_id)
        self.members = ProjectMemberRepository(session)
        self.settings = ProjectSettingsRepository(session)
        self.org_members = OrganizationMemberRepository(session)
        self.audit = AuditRepository(session)

    # ---------------------------------------------------------------- retrieval
    async def list_projects(
        self,
        *,
        status: ProjectStatus | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[Project], int]:
        self.context.require(Permission.PROJECT_READ)
        status_value = status.value if status else None
        items = await self.projects.list_visible(
            user_id=self.context.user_id,
            can_see_all=self.context.can_see_all_projects,
            status=status_value,
            search=search,
            limit=limit,
            offset=offset,
        )
        total = await self.projects.count_visible(
            user_id=self.context.user_id,
            can_see_all=self.context.can_see_all_projects,
            status=status_value,
        )
        return items, total

    async def get_project(self, project_id: uuid.UUID) -> Project:
        """Fetch one project, or raise 404.

        A project in another organization and a project that does not exist
        produce the same error on purpose — distinguishing them would confirm
        the existence of another tenant's data.
        """
        self.context.require(Permission.PROJECT_READ)
        project = await self.projects.get_with_detail(project_id)
        if project is None:
            raise NotFoundError(f"Project {project_id} was not found.")

        role = await self._project_role(project_id)
        self.context.require_project(Permission.PROJECT_READ, role)
        return project

    # ----------------------------------------------------------------- mutation
    async def create_project(
        self, payload: ProjectCreate, *, correlation_id: str | None = None
    ) -> Project:
        self.context.require(Permission.PROJECT_CREATE)

        slug = payload.slug or slugify(payload.name)
        if await self.projects.slug_exists(slug):
            raise ConflictError(
                f"A project with the slug '{slug}' already exists in this organization."
            )

        project = Project(
            organization_id=self.context.organization_id,
            name=payload.name,
            slug=slug,
            description=payload.description,
            status=payload.status.value,
            created_by_id=self.context.user_id,
        )
        self.projects.add(project)
        await self.session.flush()

        self.settings.add(
            ProjectSettings(
                project_id=project.id,
                tech_stack=payload.tech_stack,
                llm_preferences=payload.llm_preferences,
            )
        )
        # The creator is a maintainer so that an ordinary org member can still
        # manage what they just made.
        self.members.add(
            ProjectMember(
                project_id=project.id,
                user_id=self.context.user_id,
                role=ProjectRole.MAINTAINER.value,
            )
        )
        await self.session.flush()

        self.audit.record(
            action="project.create",
            resource_type="project",
            resource_id=str(project.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={"slug": slug, "name": payload.name},
        )
        logger.info("project_created", project_id=str(project.id), slug=slug)
        return project

    async def update_project(
        self,
        project_id: uuid.UUID,
        payload: ProjectUpdate,
        *,
        correlation_id: str | None = None,
    ) -> Project:
        project = await self._load_for_write(project_id, Permission.PROJECT_UPDATE)

        changed: dict[str, object] = {}
        if payload.name is not None:
            project.name = payload.name
            changed["name"] = payload.name
        if payload.description is not None:
            project.description = payload.description
            changed["description"] = "updated"
        if payload.status is not None:
            project.status = payload.status.value
            changed["status"] = payload.status.value

        if payload.tech_stack is not None or payload.llm_preferences is not None:
            settings = await self.settings.get_for_project(project_id)
            if settings is None:
                settings = ProjectSettings(project_id=project_id)
                self.settings.add(settings)
            if payload.tech_stack is not None:
                settings.tech_stack = payload.tech_stack
                changed["tech_stack"] = "updated"
            if payload.llm_preferences is not None:
                settings.llm_preferences = payload.llm_preferences
                changed["llm_preferences"] = "updated"

        if not changed:
            raise ValidationError("No fields to update were supplied.")

        await self.session.flush()
        self.audit.record(
            action="project.update",
            resource_type="project",
            resource_id=str(project_id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={"changed": sorted(changed)},
        )
        refreshed = await self.projects.get_with_detail(project_id)
        assert refreshed is not None  # just updated inside this transaction
        return refreshed

    async def delete_project(
        self, project_id: uuid.UUID, *, correlation_id: str | None = None
    ) -> None:
        """Soft delete.

        Projects accumulate documents, requirements and generated artefacts;
        a hard delete would destroy audit history and make an accidental
        deletion unrecoverable. The row stays, filtered out by the repository.
        """
        project = await self._load_for_write(project_id, Permission.PROJECT_DELETE)
        project.deleted_at = datetime.now(UTC)
        await self.session.flush()

        self.audit.record(
            action="project.delete",
            resource_type="project",
            resource_id=str(project_id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={"slug": project.slug, "soft": True},
        )
        logger.info("project_deleted", project_id=str(project_id))

    # ------------------------------------------------------------------ members
    async def add_member(
        self,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        role: ProjectRole,
        correlation_id: str | None = None,
    ) -> ProjectMember:
        await self._load_for_write(project_id, Permission.PROJECT_MEMBER_MANAGE)

        # The target must already belong to this organization, or project
        # membership would become a back door into the tenant.
        membership = await self.org_members.get_membership(
            user_id=user_id, organization_id=self.context.organization_id
        )
        if membership is None:
            raise ValidationError("That user is not a member of this organization.")

        existing = await self.members.get_membership(project_id=project_id, user_id=user_id)
        if existing is not None:
            existing.role = role.value
            await self.session.flush()
            return existing

        member = ProjectMember(project_id=project_id, user_id=user_id, role=role.value)
        self.members.add(member)
        await self.session.flush()

        self.audit.record(
            action="project.member.add",
            resource_type="project",
            resource_id=str(project_id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={"member_user_id": str(user_id), "role": role.value},
        )
        return member

    async def remove_member(
        self, project_id: uuid.UUID, user_id: uuid.UUID, *, correlation_id: str | None = None
    ) -> None:
        await self._load_for_write(project_id, Permission.PROJECT_MEMBER_MANAGE)
        member = await self.members.get_membership(project_id=project_id, user_id=user_id)
        if member is None:
            raise NotFoundError("That user is not a member of this project.")
        await self.members.delete(member)
        await self.session.flush()

        self.audit.record(
            action="project.member.remove",
            resource_type="project",
            resource_id=str(project_id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={"member_user_id": str(user_id)},
        )

    # ---------------------------------------------------------------- dashboard
    async def dashboard_stats(self) -> dict[str, int]:
        self.context.require(Permission.PROJECT_READ)
        by_status = await self.projects.count_by_status()
        org_members = await self.org_members.list_for_organization(self.context.organization_id)
        return {
            "total_projects": sum(by_status.values()),
            "active_projects": by_status.get(ProjectStatus.ACTIVE.value, 0),
            "draft_projects": by_status.get(ProjectStatus.DRAFT.value, 0),
            "archived_projects": by_status.get(ProjectStatus.ARCHIVED.value, 0),
            "organization_members": len(org_members),
        }

    # ------------------------------------------------------------------ helpers
    async def _project_role(self, project_id: uuid.UUID) -> ProjectRole | None:
        member = await self.members.get_membership(
            project_id=project_id, user_id=self.context.user_id
        )
        return ProjectRole(member.role) if member else None

    async def _load_for_write(self, project_id: uuid.UUID, permission: Permission) -> Project:
        self.context.require(permission)
        project = await self.projects.get(project_id)
        if project is None:
            raise NotFoundError(f"Project {project_id} was not found.")
        role = await self._project_role(project_id)
        self.context.require_project(permission, role)
        return project
