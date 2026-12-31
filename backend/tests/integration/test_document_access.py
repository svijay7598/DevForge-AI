"""Who can reach a document, and who cannot.

Two separate properties, which fail in different ways and so are tested
separately:

* **Isolation** — another organisation's document must be invisible, and
  indistinguishable from one that does not exist.
* **Authorisation** — within one organisation, a role must gate what can be
  uploaded, deleted and read.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

from app.models.enums import OrganizationRole, ProjectRole
from tests.integration.helpers import (
    Account,
    create_project,
    join_organization,
    register,
)

pytestmark = pytest.mark.integration


async def _member_of(
    client: AsyncClient, owner: Account, *, email: str, role: OrganizationRole
) -> Account:
    person = await register(
        client, email=email, organization_name=f"Throwaway {email.split('@')[0]}"
    )
    await join_organization(
        user_id=person.user_id,
        organization_id=owner.organization_id,
        role=role.value,
    )
    person.organization_id = owner.organization_id
    return person


def _as(account: Account) -> dict[str, str]:
    return {**account.auth, "X-Organization-ID": account.organization_id}


async def _add_to_project(
    client: AsyncClient,
    owner: Account,
    project_id: str,
    person: Account,
    role: str,
) -> None:
    """Grant project membership.

    Needed for anyone below org admin: an ordinary member sees no project
    they have not been added to, which is the Phase 2 rule these tests
    inherit rather than re-prove.
    """
    response = await client.post(
        f"/api/v1/projects/{project_id}/members",
        json={"user_id": person.user_id, "role": role},
        headers=_as(owner),
    )
    assert response.status_code in (200, 201), response.text


async def _upload(
    client: AsyncClient,
    account: Account,
    project_id: str,
    *,
    filename: str = "spec.md",
    content: bytes = b"# Spec\n",
) -> Any:
    return await client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": (filename, content, "text/markdown")},
        headers=_as(account),
    )


class TestTenantIsolation:
    async def test_another_organisation_cannot_see_the_document(
        self, document_client: AsyncClient
    ) -> None:
        acme = await register(
            document_client, email="acme@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, acme, "Acme Platform")
        created = await _upload(document_client, acme, project["id"])
        document_id = created.json()["id"]

        rival = await register(
            document_client, email="rival@rival.example.com", organization_name="Rival"
        )

        response = await document_client.get(f"/api/v1/documents/{document_id}", headers=_as(rival))
        # 404, not 403: a 403 would confirm the id names a real document.
        assert response.status_code == 404

    async def test_another_organisation_cannot_download_the_bytes(
        self, document_client: AsyncClient
    ) -> None:
        """The isolation that actually protects confidential content."""
        acme = await register(
            document_client, email="acme2@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, acme, "Acme Platform")
        created = await _upload(document_client, acme, project["id"], content=b"# Salaries\n")

        rival = await register(
            document_client, email="rival2@rival.example.com", organization_name="Rival"
        )
        response = await document_client.get(
            f"/api/v1/documents/{created.json()['id']}/content", headers=_as(rival)
        )
        assert response.status_code == 404
        assert b"Salaries" not in response.content

    async def test_another_organisation_cannot_read_the_pages(
        self, document_client: AsyncClient
    ) -> None:
        acme = await register(
            document_client, email="acme3@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, acme, "Acme Platform")
        created = await _upload(document_client, acme, project["id"], content=b"# Confidential\n")

        rival = await register(
            document_client, email="rival3@rival.example.com", organization_name="Rival"
        )
        response = await document_client.get(
            f"/api/v1/documents/{created.json()['id']}/pages", headers=_as(rival)
        )
        assert response.status_code == 404
        assert b"Confidential" not in response.content

    async def test_another_organisation_cannot_delete_it(
        self, document_client: AsyncClient
    ) -> None:
        acme = await register(
            document_client, email="acme4@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, acme, "Acme Platform")
        created = await _upload(document_client, acme, project["id"])
        document_id = created.json()["id"]

        rival = await register(
            document_client, email="rival4@rival.example.com", organization_name="Rival"
        )
        assert (
            await document_client.delete(f"/api/v1/documents/{document_id}", headers=_as(rival))
        ).status_code == 404

        # Still there for its owner.
        assert (
            await document_client.get(f"/api/v1/documents/{document_id}", headers=_as(acme))
        ).status_code == 200

    async def test_another_organisation_cannot_upload_into_the_project(
        self, document_client: AsyncClient
    ) -> None:
        acme = await register(
            document_client, email="acme5@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, acme, "Acme Platform")

        rival = await register(
            document_client, email="rival5@rival.example.com", organization_name="Rival"
        )
        response = await _upload(document_client, rival, project["id"])
        assert response.status_code == 404

    async def test_listings_never_cross_organisations(self, document_client: AsyncClient) -> None:
        acme = await register(
            document_client, email="acme6@acme.example.com", organization_name="Acme"
        )
        acme_project = await create_project(document_client, acme, "Acme Platform")
        await _upload(document_client, acme, acme_project["id"])

        rival = await register(
            document_client, email="rival6@rival.example.com", organization_name="Rival"
        )
        rival_project = await create_project(document_client, rival, "Rival Platform")
        listing = await document_client.get(
            f"/api/v1/projects/{rival_project['id']}/documents", headers=_as(rival)
        )
        assert listing.json()["total"] == 0


class TestRoleGates:
    async def test_a_viewer_cannot_upload(self, document_client: AsyncClient) -> None:
        owner = await register(
            document_client, email="owner-v@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, owner, "Payments")
        viewer = await _member_of(
            document_client,
            owner,
            email="viewer-v@acme.example.com",
            role=OrganizationRole.VIEWER,
        )

        response = await _upload(document_client, viewer, project["id"])
        assert response.status_code == 403
        assert "document:upload" in response.json()["detail"]

    async def test_a_viewer_can_read(self, document_client: AsyncClient) -> None:
        owner = await register(
            document_client, email="owner-r@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, owner, "Payments")
        created = await _upload(document_client, owner, project["id"])
        viewer = await _member_of(
            document_client,
            owner,
            email="viewer-r@acme.example.com",
            role=OrganizationRole.VIEWER,
        )
        await _add_to_project(
            document_client, owner, project["id"], viewer, ProjectRole.VIEWER.value
        )

        response = await document_client.get(
            f"/api/v1/documents/{created.json()['id']}", headers=_as(viewer)
        )
        assert response.status_code == 200

    async def test_a_member_can_upload_but_not_delete(self, document_client: AsyncClient) -> None:
        """Delete is the destructive one, so it needs more than contribute."""
        owner = await register(
            document_client, email="owner-m@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, owner, "Payments")
        member = await _member_of(
            document_client,
            owner,
            email="member-m@acme.example.com",
            role=OrganizationRole.MEMBER,
        )
        # A project contributor: enough to upload, deliberately not enough to
        # delete. The project role narrows; it never escalates.
        await _add_to_project(
            document_client, owner, project["id"], member, ProjectRole.CONTRIBUTOR.value
        )

        created = await _upload(document_client, member, project["id"])
        assert created.status_code == 201, created.text

        response = await document_client.delete(
            f"/api/v1/documents/{created.json()['id']}", headers=_as(member)
        )
        assert response.status_code == 403
        assert "document:delete" in response.json()["detail"]

    async def test_an_admin_can_delete(self, document_client: AsyncClient) -> None:
        owner = await register(
            document_client, email="owner-a@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, owner, "Payments")
        created = await _upload(document_client, owner, project["id"])
        admin = await _member_of(
            document_client,
            owner,
            email="admin-a@acme.example.com",
            role=OrganizationRole.ADMIN,
        )

        response = await document_client.delete(
            f"/api/v1/documents/{created.json()['id']}", headers=_as(admin)
        )
        assert response.status_code == 204

    async def test_an_unauthenticated_request_is_refused(
        self, document_client: AsyncClient
    ) -> None:
        owner = await register(
            document_client, email="owner-u@acme.example.com", organization_name="Acme"
        )
        project = await create_project(document_client, owner, "Payments")
        created = await _upload(document_client, owner, project["id"])

        response = await document_client.get(f"/api/v1/documents/{created.json()['id']}/content")
        assert response.status_code == 401
