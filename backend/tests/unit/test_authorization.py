"""The permission model.

These run with no database and no credentials — which is exactly what
import-linter contract C3 exists to guarantee.
"""

from __future__ import annotations

import uuid

import pytest

from app.core.exceptions import AuthorizationError
from app.models.enums import (
    ORG_ROLE_PERMISSIONS,
    PROJECT_ROLE_PERMISSIONS,
    OrganizationRole,
    Permission,
    ProjectRole,
)
from app.models.identity import User
from app.services.authorization import AuthContext


def make_context(role: OrganizationRole) -> AuthContext:
    user = User(
        id=uuid.uuid4(),
        email="dev@example.test",
        full_name="Dev",
        hashed_password="x",
        is_active=True,
    )
    return AuthContext.build(user=user, organization_id=uuid.uuid4(), organization_role=role)


class TestOrganizationRoles:
    def test_owner_holds_every_permission(self) -> None:
        context = make_context(OrganizationRole.OWNER)
        assert all(context.has(p) for p in Permission)

    def test_viewer_cannot_create_a_project(self) -> None:
        assert make_context(OrganizationRole.VIEWER).has(Permission.PROJECT_CREATE) is False

    def test_viewer_cannot_delete_a_project(self) -> None:
        assert make_context(OrganizationRole.VIEWER).has(Permission.PROJECT_DELETE) is False

    def test_member_can_create_but_not_delete(self) -> None:
        context = make_context(OrganizationRole.MEMBER)
        assert context.has(Permission.PROJECT_CREATE) is True
        assert context.has(Permission.PROJECT_DELETE) is False

    def test_member_cannot_configure_llm_providers(self) -> None:
        assert make_context(OrganizationRole.MEMBER).has(Permission.LLM_CONFIGURE) is False

    def test_admin_can_manage_members_but_is_not_an_owner(self) -> None:
        context = make_context(OrganizationRole.ADMIN)
        assert context.has(Permission.ORG_MEMBER_INVITE) is True
        # An admin must be a strict subset of an owner, or "owner" is a
        # label with no meaning.
        assert context.permissions < ORG_ROLE_PERMISSIONS[OrganizationRole.OWNER]

    def test_admin_cannot_delete_the_organization_or_transfer_ownership(self) -> None:
        context = make_context(OrganizationRole.ADMIN)
        assert context.has(Permission.ORG_DELETE) is False
        assert context.has(Permission.ORG_TRANSFER_OWNERSHIP) is False

    @pytest.mark.parametrize("role", list(OrganizationRole))
    def test_every_role_can_read_its_organization(self, role: OrganizationRole) -> None:
        assert make_context(role).has(Permission.ORG_READ) is True

    @pytest.mark.parametrize("role", list(OrganizationRole))
    def test_every_role_has_an_entry_in_the_matrix(self, role: OrganizationRole) -> None:
        # A role with no entry would raise KeyError at request time.
        assert role in ORG_ROLE_PERMISSIONS

    @pytest.mark.parametrize("role", list(ProjectRole))
    def test_every_project_role_has_an_entry(self, role: ProjectRole) -> None:
        assert role in PROJECT_ROLE_PERMISSIONS


class TestRequire:
    def test_require_passes_when_permitted(self) -> None:
        make_context(OrganizationRole.OWNER).require(Permission.PROJECT_DELETE)

    def test_require_raises_when_denied(self) -> None:
        with pytest.raises(AuthorizationError):
            make_context(OrganizationRole.VIEWER).require(Permission.PROJECT_DELETE)

    def test_denial_message_names_the_permission_not_the_resource(self) -> None:
        """A denial must not confirm whether a resource exists."""
        with pytest.raises(AuthorizationError) as exc:
            make_context(OrganizationRole.VIEWER).require(Permission.PROJECT_DELETE)
        assert "project:delete" in str(exc.value)


class TestProjectScopedAuthority:
    def test_admin_sees_all_projects_without_membership(self) -> None:
        context = make_context(OrganizationRole.ADMIN)
        assert context.can_see_all_projects is True
        assert Permission.PROJECT_READ in context.effective_project_permissions(None)

    def test_member_without_project_membership_has_nothing(self) -> None:
        context = make_context(OrganizationRole.MEMBER)
        assert context.can_see_all_projects is False
        assert context.effective_project_permissions(None) == frozenset()

    def test_project_role_grants_access_to_an_ordinary_member(self) -> None:
        context = make_context(OrganizationRole.MEMBER)
        granted = context.effective_project_permissions(ProjectRole.CONTRIBUTOR)
        assert Permission.PROJECT_READ in granted
        assert Permission.PROJECT_UPDATE in granted

    def test_a_project_role_can_never_escalate_beyond_the_org_role(self) -> None:
        """A viewer made project maintainer still cannot delete.

        This is the rule that stops project membership becoming a privilege
        escalation path.
        """
        context = make_context(OrganizationRole.VIEWER)
        granted = context.effective_project_permissions(ProjectRole.MAINTAINER)
        assert Permission.PROJECT_DELETE not in granted
        assert Permission.PROJECT_UPDATE not in granted
        assert Permission.PROJECT_READ in granted

    def test_project_viewer_cannot_update(self) -> None:
        context = make_context(OrganizationRole.MEMBER)
        granted = context.effective_project_permissions(ProjectRole.VIEWER)
        assert Permission.PROJECT_UPDATE not in granted

    def test_require_project_raises_for_a_non_member(self) -> None:
        context = make_context(OrganizationRole.MEMBER)
        with pytest.raises(AuthorizationError):
            context.require_project(Permission.PROJECT_READ, None)

    def test_require_project_passes_for_a_maintainer(self) -> None:
        context = make_context(OrganizationRole.MEMBER)
        context.require_project(Permission.PROJECT_UPDATE, ProjectRole.MAINTAINER)
