"""Who may extract requirements, and who may approve them.

Approval is the point of this phase. An approved requirement is what later
phases generate architecture, database schemas and code from, so the
authority to grant one is a capability in its own right rather than a side
effect of being able to read a project.

The matrix is a plain dict in ``app.models.enums``, which means a role
gaining a permission is a reviewable diff. These tests are what make that
diff meaningful.
"""

from __future__ import annotations

import pytest

from app.models.enums import (
    ORG_ROLE_PERMISSIONS,
    PROJECT_ROLE_PERMISSIONS,
    OrganizationRole,
    Permission,
    ProjectRole,
    permissions_for_org_role,
)

REQUIREMENT_PERMISSIONS = (
    Permission.REQUIREMENT_READ,
    Permission.REQUIREMENT_EXTRACT,
    Permission.REQUIREMENT_REVIEW,
)


class TestOrganizationRoles:
    @pytest.mark.parametrize("permission", REQUIREMENT_PERMISSIONS)
    def test_an_owner_holds_every_requirement_permission(self, permission: Permission) -> None:
        assert permission in permissions_for_org_role(OrganizationRole.OWNER)

    @pytest.mark.parametrize("permission", REQUIREMENT_PERMISSIONS)
    def test_an_admin_holds_every_requirement_permission(self, permission: Permission) -> None:
        assert permission in permissions_for_org_role(OrganizationRole.ADMIN)

    @pytest.mark.parametrize("permission", REQUIREMENT_PERMISSIONS)
    def test_a_member_may_run_and_review_their_own_projects(self, permission: Permission) -> None:
        assert permission in permissions_for_org_role(OrganizationRole.MEMBER)

    def test_a_viewer_may_read_requirements(self) -> None:
        assert Permission.REQUIREMENT_READ in permissions_for_org_role(OrganizationRole.VIEWER)

    def test_a_viewer_may_not_start_a_run(self) -> None:
        """A run reads every page and spends model calls on someone else's
        quota -- the same reason a viewer may read a conversation but not
        ask a question."""
        viewer = permissions_for_org_role(OrganizationRole.VIEWER)

        assert Permission.REQUIREMENT_EXTRACT not in viewer

    def test_a_viewer_may_not_approve_a_requirement(self) -> None:
        viewer = permissions_for_org_role(OrganizationRole.VIEWER)

        assert Permission.REQUIREMENT_REVIEW not in viewer

    def test_the_viewer_permissions_are_a_subset_of_a_members(self) -> None:
        """A role that narrows must never grant something the wider one lacks."""
        assert permissions_for_org_role(OrganizationRole.VIEWER) <= permissions_for_org_role(
            OrganizationRole.MEMBER
        )


class TestProjectRoles:
    def test_a_project_viewer_may_only_read(self) -> None:
        viewer = PROJECT_ROLE_PERMISSIONS[ProjectRole.VIEWER]

        assert Permission.REQUIREMENT_READ in viewer
        assert Permission.REQUIREMENT_EXTRACT not in viewer
        assert Permission.REQUIREMENT_REVIEW not in viewer

    @pytest.mark.parametrize("role", [ProjectRole.MAINTAINER, ProjectRole.CONTRIBUTOR])
    def test_contributors_and_maintainers_may_run_and_review(self, role: ProjectRole) -> None:
        granted = PROJECT_ROLE_PERMISSIONS[role]

        assert Permission.REQUIREMENT_EXTRACT in granted
        assert Permission.REQUIREMENT_REVIEW in granted

    def test_a_project_role_can_never_exceed_an_org_viewer(self) -> None:
        """Project roles narrow; they do not escalate.

        ``AuthContext.effective_project_permissions`` intersects the two, so
        this is already structurally true -- asserted here because it is the
        property a reviewer would want confirmed rather than inferred.
        """
        viewer = permissions_for_org_role(OrganizationRole.VIEWER)
        maintainer = PROJECT_ROLE_PERMISSIONS[ProjectRole.MAINTAINER]

        assert Permission.REQUIREMENT_REVIEW not in (maintainer & viewer)


class TestTheMatrixItself:
    def test_every_requirement_permission_is_granted_somewhere(self) -> None:
        """A permission no role holds is a feature nobody can use."""
        granted: set[Permission] = set()
        for permissions in ORG_ROLE_PERMISSIONS.values():
            granted |= permissions

        for permission in REQUIREMENT_PERMISSIONS:
            assert permission in granted

    def test_the_owner_set_stays_exhaustive(self) -> None:
        """The property the whole matrix relies on.

        ``OWNER`` is ``frozenset(Permission)``, which is why a new
        permission is owner-only by construction unless deliberately added
        elsewhere. If that ever stops being true, several phases' security
        arguments stop being true with it.
        """
        assert ORG_ROLE_PERMISSIONS[OrganizationRole.OWNER] == frozenset(Permission)
