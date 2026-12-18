"""Authorization: who the caller is, and what they may do.

:class:`AuthContext` is resolved once per request from the token plus a
membership lookup, then passed down. Services ask it for permission; they
never re-derive authority from the raw token, because a token says what was
true when it was minted, not what is true now.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from app.core.exceptions import AuthorizationError
from app.models.enums import (
    OrganizationRole,
    Permission,
    ProjectRole,
    permissions_for_org_role,
    permissions_for_project_role,
)
from app.models.identity import User


@dataclass(frozen=True, slots=True)
class AuthContext:
    """The caller, resolved against one organization."""

    user: User
    organization_id: uuid.UUID
    organization_role: OrganizationRole
    permissions: frozenset[Permission] = field(default_factory=frozenset)

    @classmethod
    def build(
        cls,
        *,
        user: User,
        organization_id: uuid.UUID,
        organization_role: OrganizationRole,
    ) -> AuthContext:
        return cls(
            user=user,
            organization_id=organization_id,
            organization_role=organization_role,
            permissions=permissions_for_org_role(organization_role),
        )

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    @property
    def can_see_all_projects(self) -> bool:
        """Owners and admins see every project in their organization."""
        return self.organization_role in (
            OrganizationRole.OWNER,
            OrganizationRole.ADMIN,
        )

    def has(self, permission: Permission) -> bool:
        return permission in self.permissions

    def require(self, permission: Permission) -> None:
        """Raise :class:`AuthorizationError` unless the permission is held.

        The message names the permission rather than the resource, so a denial
        never confirms whether a given resource exists.
        """
        if not self.has(permission):
            raise AuthorizationError(
                f"Your role '{self.organization_role.value}' does not allow '{permission.value}'."
            )

    def effective_project_permissions(
        self, project_role: ProjectRole | None
    ) -> frozenset[Permission]:
        """Combine organization and project authority.

        An org admin keeps full access regardless of project membership. For
        everyone else the project role *grants* access, intersected with what
        the organization role already permits — a project role can never
        escalate a viewer into a contributor.
        """
        if self.can_see_all_projects:
            return self.permissions
        if project_role is None:
            return frozenset()
        return permissions_for_project_role(project_role) & self.permissions

    def require_project(self, permission: Permission, project_role: ProjectRole | None) -> None:
        if permission not in self.effective_project_permissions(project_role):
            raise AuthorizationError(f"You do not have '{permission.value}' on this project.")
