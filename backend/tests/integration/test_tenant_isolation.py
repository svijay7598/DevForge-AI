"""Tenant isolation at the API boundary.

This is the headline risk of Phase 2. The design commitment is that isolation
is enforced in the **repository layer** — every tenant-scoped query is built
from ``TenantScopedRepository.scoped()``, which pins ``organization_id``
before any other filter runs. These tests are the proof at the outside edge:
they drive real HTTP against two real organizations and assert that nothing
crosses.

Note the expected status codes, which are a deliberate design choice:

* another tenant's project is **404**, not 403 — a 403 would confirm that the
  id names something real;
* an organization you are not a member of is **403**, not 404 — here the
  caller supplied the id themselves, so there is nothing to conceal, and a
  404 would be a misleading "no such organization".
"""

from __future__ import annotations

import uuid

from tests.integration.helpers import create_project, headers_for, register


class TestCrossTenantReads:
    async def test_another_orgs_project_is_not_found(self, live_client) -> None:
        alice = await register(
            live_client, email="alice@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob@beta.example.com", organization_name="Beta")

        alice_project = await create_project(live_client, alice, "Alpha Secret")

        response = await live_client.get(
            f"/api/v1/projects/{alice_project['id']}", headers=bob.auth
        )
        assert response.status_code == 404
        # The body must not leak the name either.
        assert "Alpha Secret" not in response.text

    async def test_a_missing_project_and_another_tenants_are_indistinguishable(
        self, live_client
    ) -> None:
        alice = await register(
            live_client, email="alice2@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob2@beta.example.com", organization_name="Beta")
        alice_project = await create_project(live_client, alice, "Alpha Secret")

        real_but_foreign = await live_client.get(
            f"/api/v1/projects/{alice_project['id']}", headers=bob.auth
        )
        never_existed = await live_client.get(f"/api/v1/projects/{uuid.uuid4()}", headers=bob.auth)

        assert real_but_foreign.status_code == never_existed.status_code == 404
        assert real_but_foreign.json()["title"] == never_existed.json()["title"]

    async def test_listing_shows_only_your_own_organizations_projects(self, live_client) -> None:
        alice = await register(
            live_client, email="alice3@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob3@beta.example.com", organization_name="Beta")

        await create_project(live_client, alice, "Alpha One")
        await create_project(live_client, alice, "Alpha Two")
        await create_project(live_client, bob, "Beta One")

        alice_list = (await live_client.get("/api/v1/projects", headers=alice.auth)).json()
        bob_list = (await live_client.get("/api/v1/projects", headers=bob.auth)).json()

        assert alice_list["total"] == 2
        assert {p["name"] for p in alice_list["items"]} == {"Alpha One", "Alpha Two"}
        assert bob_list["total"] == 1
        assert {p["name"] for p in bob_list["items"]} == {"Beta One"}

    async def test_dashboard_counters_do_not_count_other_tenants(self, live_client) -> None:
        alice = await register(
            live_client, email="alice4@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob4@beta.example.com", organization_name="Beta")

        await create_project(live_client, alice, "Alpha One")
        await create_project(live_client, alice, "Alpha Two")
        await create_project(live_client, bob, "Beta One")

        stats = (await live_client.get("/api/v1/projects/stats", headers=bob.auth)).json()
        assert stats["total_projects"] == 1
        assert stats["organization_members"] == 1


class TestCrossTenantWrites:
    async def test_cannot_update_another_tenants_project(self, live_client) -> None:
        alice = await register(
            live_client, email="alice5@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob5@beta.example.com", organization_name="Beta")
        project = await create_project(live_client, alice, "Alpha Secret")

        response = await live_client.put(
            f"/api/v1/projects/{project['id']}",
            json={"name": "Owned By Bob Now"},
            headers=bob.auth,
        )
        assert response.status_code == 404

        # And the project is genuinely untouched.
        after = (
            await live_client.get(f"/api/v1/projects/{project['id']}", headers=alice.auth)
        ).json()
        assert after["name"] == "Alpha Secret"

    async def test_cannot_delete_another_tenants_project(self, live_client) -> None:
        alice = await register(
            live_client, email="alice6@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob6@beta.example.com", organization_name="Beta")
        project = await create_project(live_client, alice, "Alpha Secret")

        response = await live_client.delete(f"/api/v1/projects/{project['id']}", headers=bob.auth)
        assert response.status_code == 404

        still_there = await live_client.get(f"/api/v1/projects/{project['id']}", headers=alice.auth)
        assert still_there.status_code == 200

    async def test_cannot_add_a_member_to_another_tenants_project(self, live_client) -> None:
        alice = await register(
            live_client, email="alice7@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob7@beta.example.com", organization_name="Beta")
        project = await create_project(live_client, alice, "Alpha Secret")

        response = await live_client.post(
            f"/api/v1/projects/{project['id']}/members",
            json={"user_id": bob.user_id, "role": "maintainer"},
            headers=bob.auth,
        )
        assert response.status_code == 404

    async def test_slugs_are_unique_per_organization_not_globally(self, live_client) -> None:
        """Proves the uniqueness check is tenant-scoped, not global.

        If ``slug_exists`` ever stopped being scoped, this is the test that
        would catch it — and it would catch it as a *collision*, which is the
        symptom a user would actually report.
        """
        alice = await register(
            live_client, email="alice8@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob8@beta.example.com", organization_name="Beta")

        a = await create_project(live_client, alice, "Shared Name")
        b = await create_project(live_client, bob, "Shared Name")

        assert a["slug"] == b["slug"] == "shared-name"
        assert a["id"] != b["id"]


class TestOrganizationHeaderCannotBeSpoofed:
    async def test_acting_as_an_organization_you_do_not_belong_to_is_forbidden(
        self, live_client
    ) -> None:
        alice = await register(
            live_client, email="alice9@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob9@beta.example.com", organization_name="Beta")
        await create_project(live_client, alice, "Alpha Secret")

        response = await live_client.get(
            "/api/v1/projects", headers=headers_for(bob, alice.organization_id)
        )
        assert response.status_code == 403
        assert "Alpha Secret" not in response.text

    async def test_spoofed_header_cannot_reach_a_specific_project(self, live_client) -> None:
        alice = await register(
            live_client, email="alice10@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob10@beta.example.com", organization_name="Beta")
        project = await create_project(live_client, alice, "Alpha Secret")

        response = await live_client.get(
            f"/api/v1/projects/{project['id']}",
            headers=headers_for(bob, alice.organization_id),
        )
        assert response.status_code == 403

    async def test_a_nonexistent_organization_id_is_also_forbidden(self, live_client) -> None:
        """403 rather than 404, so real and unreal ids look the same."""
        bob = await register(live_client, email="bob11@beta.example.com", organization_name="Beta")
        response = await live_client.get(
            "/api/v1/projects", headers=headers_for(bob, str(uuid.uuid4()))
        )
        assert response.status_code == 403

    async def test_a_malformed_organization_id_is_rejected(self, live_client) -> None:
        bob = await register(live_client, email="bob12@beta.example.com", organization_name="Beta")
        response = await live_client.get("/api/v1/projects", headers=headers_for(bob, "not-a-uuid"))
        assert response.status_code == 401

    async def test_the_header_works_for_an_organization_you_do_belong_to(self, live_client) -> None:
        """The override is a feature, not just an attack surface.

        Without this the previous tests could pass simply because the header
        was being ignored.
        """
        from app.models.enums import OrganizationRole
        from tests.integration.helpers import join_organization

        alice = await register(
            live_client, email="alice13@alpha.example.com", organization_name="Alpha"
        )
        bob = await register(live_client, email="bob13@beta.example.com", organization_name="Beta")
        await create_project(live_client, alice, "Alpha One")
        await create_project(live_client, bob, "Beta One")

        await join_organization(
            user_id=bob.user_id,
            organization_id=alice.organization_id,
            role=OrganizationRole.ADMIN.value,
        )

        in_alpha = await live_client.get(
            "/api/v1/projects", headers=headers_for(bob, alice.organization_id)
        )
        assert in_alpha.status_code == 200
        assert {p["name"] for p in in_alpha.json()["items"]} == {"Alpha One"}

        in_beta = await live_client.get("/api/v1/projects", headers=bob.auth)
        assert {p["name"] for p in in_beta.json()["items"]} == {"Beta One"}
