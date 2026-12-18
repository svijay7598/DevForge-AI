"""Role-based access control at the API boundary.

The unit tests in ``tests/unit/test_authorization.py`` prove the permission
matrix is correct in isolation. These prove the matrix is actually *reached*
on every route — that the service, not the Angular guard, is the enforcement
point.

The rule under test throughout: a project role can only ever **narrow** what
the organization role already permits. It can never escalate.
"""

from __future__ import annotations

from app.models.enums import OrganizationRole, ProjectRole
from tests.integration.helpers import (
    create_project,
    join_organization,
    register,
)


async def _member_of(live_client, owner, *, email: str, role: OrganizationRole):
    """Register a second person and put them in the owner's organization."""
    person = await register(
        live_client, email=email, organization_name=f"Throwaway {email.split('@')[0]}"
    )
    await join_organization(
        user_id=person.user_id,
        organization_id=owner.organization_id,
        role=role.value,
    )
    # Act within the owner's organization rather than their own.
    person.organization_id = owner.organization_id
    return person


def _as(account):
    return {**account.auth, "X-Organization-ID": account.organization_id}


class TestOrganizationRoleGates:
    async def test_a_viewer_cannot_create_a_project(self, live_client) -> None:
        owner = await register(
            live_client, email="owner1@acme.example.com", organization_name="Acme"
        )
        viewer = await _member_of(
            live_client, owner, email="viewer1@acme.example.com", role=OrganizationRole.VIEWER
        )

        response = await live_client.post(
            "/api/v1/projects", json={"name": "Not Allowed"}, headers=_as(viewer)
        )
        assert response.status_code == 403
        assert "project:create" in response.json()["detail"]

    async def test_a_member_can_create_a_project(self, live_client) -> None:
        owner = await register(
            live_client, email="owner2@acme.example.com", organization_name="Acme"
        )
        member = await _member_of(
            live_client, owner, email="member2@acme.example.com", role=OrganizationRole.MEMBER
        )

        response = await live_client.post(
            "/api/v1/projects", json={"name": "Member Project"}, headers=_as(member)
        )
        assert response.status_code == 201
        assert response.json()["organization_id"] == owner.organization_id

    async def test_a_member_cannot_delete_even_their_own_project(self, live_client) -> None:
        """MEMBER has PROJECT_UPDATE but deliberately not PROJECT_DELETE.

        Creating a project makes you its maintainer, and MAINTAINER does list
        PROJECT_DELETE — so this is precisely the case where the intersection
        with the organization role has to win.
        """
        owner = await register(
            live_client, email="owner3@acme.example.com", organization_name="Acme"
        )
        member = await _member_of(
            live_client, owner, email="member3@acme.example.com", role=OrganizationRole.MEMBER
        )

        created = await live_client.post(
            "/api/v1/projects", json={"name": "Member Project"}, headers=_as(member)
        )
        project_id = created.json()["id"]

        deleted = await live_client.delete(f"/api/v1/projects/{project_id}", headers=_as(member))
        assert deleted.status_code == 403

        # Still there.
        assert (
            await live_client.get(f"/api/v1/projects/{project_id}", headers=_as(member))
        ).status_code == 200

    async def test_an_admin_can_delete_any_project_in_the_organization(self, live_client) -> None:
        owner = await register(
            live_client, email="owner4@acme.example.com", organization_name="Acme"
        )
        admin = await _member_of(
            live_client, owner, email="admin4@acme.example.com", role=OrganizationRole.ADMIN
        )
        project = await create_project(live_client, owner, "Owner Project")

        response = await live_client.delete(f"/api/v1/projects/{project['id']}", headers=_as(admin))
        assert response.status_code == 204

    async def test_a_viewer_cannot_update_a_project(self, live_client) -> None:
        owner = await register(
            live_client, email="owner5@acme.example.com", organization_name="Acme"
        )
        viewer = await _member_of(
            live_client, owner, email="viewer5@acme.example.com", role=OrganizationRole.VIEWER
        )
        project = await create_project(live_client, owner, "Owner Project")

        response = await live_client.put(
            f"/api/v1/projects/{project['id']}",
            json={"name": "Renamed"},
            headers=_as(viewer),
        )
        assert response.status_code == 403


class TestProjectRoleNarrowsButNeverEscalates:
    async def test_a_project_maintainer_role_cannot_rescue_an_org_viewer(self, live_client) -> None:
        """The headline escalation test.

        MAINTAINER lists PROJECT_DELETE and PROJECT_UPDATE. The caller's
        organization role is VIEWER, which lists neither. If the intersection
        in ``effective_project_permissions`` were ever replaced by a union,
        this test fails and nothing else would.
        """
        owner = await register(
            live_client, email="owner6@acme.example.com", organization_name="Acme"
        )
        viewer = await _member_of(
            live_client, owner, email="viewer6@acme.example.com", role=OrganizationRole.VIEWER
        )
        project = await create_project(live_client, owner, "Owner Project")

        promoted = await live_client.post(
            f"/api/v1/projects/{project['id']}/members",
            json={"user_id": viewer.user_id, "role": ProjectRole.MAINTAINER.value},
            headers=owner.auth,
        )
        assert promoted.status_code == 201

        # Reading is fine — VIEWER has PROJECT_READ.
        assert (
            await live_client.get(f"/api/v1/projects/{project['id']}", headers=_as(viewer))
        ).status_code == 200

        # Writing is not, despite being a project maintainer.
        assert (
            await live_client.put(
                f"/api/v1/projects/{project['id']}",
                json={"name": "Renamed"},
                headers=_as(viewer),
            )
        ).status_code == 403
        assert (
            await live_client.delete(f"/api/v1/projects/{project['id']}", headers=_as(viewer))
        ).status_code == 403

    async def test_a_project_viewer_role_narrows_an_org_member(self, live_client) -> None:
        """MEMBER may update projects in general, but not this one."""
        owner = await register(
            live_client, email="owner7@acme.example.com", organization_name="Acme"
        )
        member = await _member_of(
            live_client, owner, email="member7@acme.example.com", role=OrganizationRole.MEMBER
        )
        project = await create_project(live_client, owner, "Owner Project")

        await live_client.post(
            f"/api/v1/projects/{project['id']}/members",
            json={"user_id": member.user_id, "role": ProjectRole.VIEWER.value},
            headers=owner.auth,
        )

        assert (
            await live_client.put(
                f"/api/v1/projects/{project['id']}",
                json={"name": "Renamed"},
                headers=_as(member),
            )
        ).status_code == 403

    async def test_a_project_contributor_role_allows_an_org_member_to_update(
        self, live_client
    ) -> None:
        """The positive control.

        Without this, every test above could pass because the member simply
        has no access to anything.
        """
        owner = await register(
            live_client, email="owner8@acme.example.com", organization_name="Acme"
        )
        member = await _member_of(
            live_client, owner, email="member8@acme.example.com", role=OrganizationRole.MEMBER
        )
        project = await create_project(live_client, owner, "Owner Project")

        await live_client.post(
            f"/api/v1/projects/{project['id']}/members",
            json={"user_id": member.user_id, "role": ProjectRole.CONTRIBUTOR.value},
            headers=owner.auth,
        )

        response = await live_client.put(
            f"/api/v1/projects/{project['id']}",
            json={"name": "Renamed By Contributor"},
            headers=_as(member),
        )
        assert response.status_code == 200
        assert response.json()["name"] == "Renamed By Contributor"


class TestProjectVisibility:
    async def test_a_member_does_not_see_projects_they_are_not_on(self, live_client) -> None:
        owner = await register(
            live_client, email="owner9@acme.example.com", organization_name="Acme"
        )
        member = await _member_of(
            live_client, owner, email="member9@acme.example.com", role=OrganizationRole.MEMBER
        )
        await create_project(live_client, owner, "Owners Private Work")

        listing = await live_client.get("/api/v1/projects", headers=_as(member))
        assert listing.status_code == 200
        assert listing.json()["total"] == 0

    async def test_an_admin_sees_every_project_in_the_organization(self, live_client) -> None:
        owner = await register(
            live_client, email="owner10@acme.example.com", organization_name="Acme"
        )
        admin = await _member_of(
            live_client, owner, email="admin10@acme.example.com", role=OrganizationRole.ADMIN
        )
        await create_project(live_client, owner, "Owners Work")

        listing = await live_client.get("/api/v1/projects", headers=_as(admin))
        assert listing.json()["total"] == 1

    async def test_project_membership_cannot_be_granted_to_an_outsider(self, live_client) -> None:
        """Project membership must not become a back door into the tenant."""
        owner = await register(
            live_client, email="owner11@acme.example.com", organization_name="Acme"
        )
        outsider = await register(
            live_client, email="outsider11@other.example.com", organization_name="Other"
        )
        project = await create_project(live_client, owner, "Acme Project")

        response = await live_client.post(
            f"/api/v1/projects/{project['id']}/members",
            json={"user_id": outsider.user_id, "role": ProjectRole.CONTRIBUTOR.value},
            headers=owner.auth,
        )
        assert response.status_code == 422
        assert "not a member of this organization" in response.json()["detail"]


class TestUnauthenticatedAccess:
    async def test_every_project_route_requires_a_token(self, live_client) -> None:
        import uuid

        project_id = uuid.uuid4()
        calls = [
            live_client.get("/api/v1/projects"),
            live_client.post("/api/v1/projects", json={"name": "x"}),
            live_client.get("/api/v1/projects/stats"),
            live_client.get(f"/api/v1/projects/{project_id}"),
            live_client.put(f"/api/v1/projects/{project_id}", json={"name": "x"}),
            live_client.delete(f"/api/v1/projects/{project_id}"),
        ]
        for call in calls:
            response = await call
            assert response.status_code == 401, response.text

    async def test_a_garbage_token_is_rejected(self, live_client) -> None:
        response = await live_client.get(
            "/api/v1/projects", headers={"Authorization": "Bearer not.a.jwt"}
        )
        assert response.status_code == 401
