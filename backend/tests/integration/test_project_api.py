"""Project CRUD, settings, members and dashboard counters."""

from __future__ import annotations

import uuid

from tests.integration.helpers import create_project, join_organization, register


class TestCreate:
    async def test_create_returns_the_full_project(self, live_client) -> None:
        owner = await register(live_client, email="c1@acme.example.com", organization_name="Acme")
        response = await live_client.post(
            "/api/v1/projects",
            json={
                "name": "Payments Platform",
                "description": "Rebuild of the billing stack",
                "status": "active",
                "tech_stack": {"backend": "fastapi", "frontend": "angular"},
                "llm_preferences": {"reasoning": "gemini"},
            },
            headers=owner.auth,
        )
        assert response.status_code == 201, response.text
        body = response.json()

        assert body["name"] == "Payments Platform"
        assert body["slug"] == "payments-platform"
        assert body["status"] == "active"
        assert body["organization_id"] == owner.organization_id
        assert body["created_by_id"] == owner.user_id
        assert body["settings"]["tech_stack"] == {
            "backend": "fastapi",
            "frontend": "angular",
        }

    async def test_the_creator_becomes_a_project_maintainer(self, live_client) -> None:
        owner = await register(live_client, email="c2@acme.example.com", organization_name="Acme")
        body = await create_project(live_client, owner, "Payments Platform")

        assert len(body["members"]) == 1
        member = body["members"][0]
        assert member["user_id"] == owner.user_id
        assert member["role"] == "maintainer"
        assert member["email"] == owner.email

    async def test_status_defaults_to_draft(self, live_client) -> None:
        owner = await register(live_client, email="c3@acme.example.com", organization_name="Acme")
        body = await create_project(live_client, owner, "Fresh Idea")
        assert body["status"] == "draft"

    async def test_a_duplicate_slug_in_the_same_organization_is_a_conflict(
        self, live_client
    ) -> None:
        owner = await register(live_client, email="c4@acme.example.com", organization_name="Acme")
        await create_project(live_client, owner, "Payments Platform")

        response = await live_client.post(
            "/api/v1/projects", json={"name": "Payments Platform"}, headers=owner.auth
        )
        assert response.status_code == 409
        assert "payments-platform" in response.json()["detail"]

    async def test_an_explicit_slug_is_honoured(self, live_client) -> None:
        owner = await register(live_client, email="c5@acme.example.com", organization_name="Acme")
        body = await create_project(live_client, owner, "Payments Platform", slug="pay-v2")
        assert body["slug"] == "pay-v2"

    async def test_a_malformed_slug_is_rejected(self, live_client) -> None:
        owner = await register(live_client, email="c6@acme.example.com", organization_name="Acme")
        response = await live_client.post(
            "/api/v1/projects",
            json={"name": "Payments", "slug": "Not A Slug"},
            headers=owner.auth,
        )
        assert response.status_code == 422

    async def test_an_empty_name_is_rejected(self, live_client) -> None:
        owner = await register(live_client, email="c7@acme.example.com", organization_name="Acme")
        response = await live_client.post("/api/v1/projects", json={"name": ""}, headers=owner.auth)
        assert response.status_code == 422


class TestRead:
    async def test_get_returns_settings_and_members(self, live_client) -> None:
        owner = await register(live_client, email="r1@acme.example.com", organization_name="Acme")
        created = await create_project(
            live_client, owner, "Payments", tech_stack={"db": "postgres"}
        )

        response = await live_client.get(f"/api/v1/projects/{created['id']}", headers=owner.auth)
        assert response.status_code == 200
        body = response.json()
        assert body["settings"]["tech_stack"] == {"db": "postgres"}
        assert [m["role"] for m in body["members"]] == ["maintainer"]

    async def test_an_unknown_id_is_a_problem_json_404(self, live_client) -> None:
        owner = await register(live_client, email="r2@acme.example.com", organization_name="Acme")
        response = await live_client.get(f"/api/v1/projects/{uuid.uuid4()}", headers=owner.auth)
        assert response.status_code == 404
        body = response.json()
        assert body["type"].endswith("/not-found")
        assert body["correlation_id"]

    async def test_a_non_uuid_id_is_rejected(self, live_client) -> None:
        owner = await register(live_client, email="r3@acme.example.com", organization_name="Acme")
        response = await live_client.get("/api/v1/projects/banana", headers=owner.auth)
        assert response.status_code == 422


class TestList:
    async def test_filtering_by_status(self, live_client) -> None:
        owner = await register(live_client, email="l1@acme.example.com", organization_name="Acme")
        await create_project(live_client, owner, "Alpha", status="active")
        await create_project(live_client, owner, "Beta", status="draft")

        active = await live_client.get(
            "/api/v1/projects", params={"status": "active"}, headers=owner.auth
        )
        assert [p["name"] for p in active.json()["items"]] == ["Alpha"]
        assert active.json()["total"] == 1

    async def test_searching_by_name(self, live_client) -> None:
        owner = await register(live_client, email="l2@acme.example.com", organization_name="Acme")
        await create_project(live_client, owner, "Payments Platform")
        await create_project(live_client, owner, "Logistics Portal")

        found = await live_client.get(
            "/api/v1/projects", params={"search": "payment"}, headers=owner.auth
        )
        assert [p["name"] for p in found.json()["items"]] == ["Payments Platform"]

    async def test_pagination(self, live_client) -> None:
        owner = await register(live_client, email="l3@acme.example.com", organization_name="Acme")
        for index in range(5):
            await create_project(live_client, owner, f"Project {index}")

        page = await live_client.get(
            "/api/v1/projects", params={"limit": 2, "offset": 2}, headers=owner.auth
        )
        body = page.json()
        assert len(body["items"]) == 2
        assert body["total"] == 5
        assert body["limit"] == 2
        assert body["offset"] == 2

    async def test_an_out_of_range_limit_is_rejected(self, live_client) -> None:
        owner = await register(live_client, email="l4@acme.example.com", organization_name="Acme")
        response = await live_client.get(
            "/api/v1/projects", params={"limit": 1000}, headers=owner.auth
        )
        assert response.status_code == 422


class TestUpdate:
    async def test_partial_update_leaves_other_fields_alone(self, live_client) -> None:
        owner = await register(live_client, email="u1@acme.example.com", organization_name="Acme")
        created = await create_project(
            live_client, owner, "Payments", description="Original description"
        )

        response = await live_client.put(
            f"/api/v1/projects/{created['id']}",
            json={"status": "active"},
            headers=owner.auth,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "active"
        assert body["description"] == "Original description"
        assert body["name"] == "Payments"

    async def test_settings_can_be_replaced(self, live_client) -> None:
        owner = await register(live_client, email="u2@acme.example.com", organization_name="Acme")
        created = await create_project(
            live_client, owner, "Payments", tech_stack={"db": "postgres"}
        )

        response = await live_client.put(
            f"/api/v1/projects/{created['id']}",
            json={"tech_stack": {"db": "postgres", "cache": "redis"}},
            headers=owner.auth,
        )
        assert response.json()["settings"]["tech_stack"] == {
            "db": "postgres",
            "cache": "redis",
        }

    async def test_the_slug_cannot_be_changed(self, live_client) -> None:
        """``slug`` is absent from ProjectUpdate; sending it must not take."""
        owner = await register(live_client, email="u3@acme.example.com", organization_name="Acme")
        created = await create_project(live_client, owner, "Payments")

        response = await live_client.put(
            f"/api/v1/projects/{created['id']}",
            json={"name": "Payments", "slug": "something-else"},
            headers=owner.auth,
        )
        assert response.status_code == 200
        assert response.json()["slug"] == "payments"

    async def test_an_empty_update_is_rejected(self, live_client) -> None:
        owner = await register(live_client, email="u4@acme.example.com", organization_name="Acme")
        created = await create_project(live_client, owner, "Payments")

        response = await live_client.put(
            f"/api/v1/projects/{created['id']}", json={}, headers=owner.auth
        )
        assert response.status_code == 422
        assert "No fields to update" in response.json()["detail"]


class TestDelete:
    async def test_delete_is_a_soft_delete_that_hides_the_project(self, live_client) -> None:
        owner = await register(live_client, email="d1@acme.example.com", organization_name="Acme")
        created = await create_project(live_client, owner, "Payments")

        assert (
            await live_client.delete(f"/api/v1/projects/{created['id']}", headers=owner.auth)
        ).status_code == 204

        assert (
            await live_client.get(f"/api/v1/projects/{created['id']}", headers=owner.auth)
        ).status_code == 404

        listing = await live_client.get("/api/v1/projects", headers=owner.auth)
        assert listing.json()["total"] == 0

    async def test_deleting_twice_is_a_404(self, live_client) -> None:
        owner = await register(live_client, email="d2@acme.example.com", organization_name="Acme")
        created = await create_project(live_client, owner, "Payments")

        await live_client.delete(f"/api/v1/projects/{created['id']}", headers=owner.auth)
        again = await live_client.delete(f"/api/v1/projects/{created['id']}", headers=owner.auth)
        assert again.status_code == 404

    async def test_the_slug_is_still_taken_after_a_soft_delete(self, live_client) -> None:
        """Documents the current behaviour, which follows from the unique
        constraint on (organization_id, slug) surviving a soft delete."""
        owner = await register(live_client, email="d3@acme.example.com", organization_name="Acme")
        created = await create_project(live_client, owner, "Payments")
        await live_client.delete(f"/api/v1/projects/{created['id']}", headers=owner.auth)

        response = await live_client.post(
            "/api/v1/projects", json={"name": "Payments"}, headers=owner.auth
        )
        assert response.status_code == 409


class TestMembers:
    async def test_adding_and_removing_a_member(self, live_client) -> None:
        from app.models.enums import OrganizationRole

        owner = await register(live_client, email="m1@acme.example.com", organization_name="Acme")
        colleague = await register(
            live_client, email="m1b@other.example.com", organization_name="Other"
        )
        await join_organization(
            user_id=colleague.user_id,
            organization_id=owner.organization_id,
            role=OrganizationRole.MEMBER.value,
        )
        project = await create_project(live_client, owner, "Payments")

        added = await live_client.post(
            f"/api/v1/projects/{project['id']}/members",
            json={"user_id": colleague.user_id, "role": "contributor"},
            headers=owner.auth,
        )
        assert added.status_code == 201
        assert added.json() == {
            "user_id": colleague.user_id,
            "email": colleague.email,
            "full_name": "Test User",
            "role": "contributor",
        }

        detail = await live_client.get(f"/api/v1/projects/{project['id']}", headers=owner.auth)
        assert len(detail.json()["members"]) == 2

        removed = await live_client.delete(
            f"/api/v1/projects/{project['id']}/members/{colleague.user_id}",
            headers=owner.auth,
        )
        assert removed.status_code == 204

        detail = await live_client.get(f"/api/v1/projects/{project['id']}", headers=owner.auth)
        assert len(detail.json()["members"]) == 1

    async def test_adding_an_existing_member_updates_their_role(self, live_client) -> None:
        from app.models.enums import OrganizationRole

        owner = await register(live_client, email="m2@acme.example.com", organization_name="Acme")
        colleague = await register(
            live_client, email="m2b@other.example.com", organization_name="Other"
        )
        await join_organization(
            user_id=colleague.user_id,
            organization_id=owner.organization_id,
            role=OrganizationRole.MEMBER.value,
        )
        project = await create_project(live_client, owner, "Payments")

        for role in ("viewer", "contributor"):
            response = await live_client.post(
                f"/api/v1/projects/{project['id']}/members",
                json={"user_id": colleague.user_id, "role": role},
                headers=owner.auth,
            )
            assert response.status_code == 201
            assert response.json()["role"] == role

        detail = await live_client.get(f"/api/v1/projects/{project['id']}", headers=owner.auth)
        assert len(detail.json()["members"]) == 2

    async def test_removing_someone_who_is_not_a_member_is_a_404(self, live_client) -> None:
        owner = await register(live_client, email="m3@acme.example.com", organization_name="Acme")
        project = await create_project(live_client, owner, "Payments")

        response = await live_client.delete(
            f"/api/v1/projects/{project['id']}/members/{uuid.uuid4()}",
            headers=owner.auth,
        )
        assert response.status_code == 404


class TestDashboardStats:
    async def test_counters_reflect_real_projects(self, live_client) -> None:
        owner = await register(live_client, email="s1@acme.example.com", organization_name="Acme")
        await create_project(live_client, owner, "Alpha", status="active")
        await create_project(live_client, owner, "Beta", status="active")
        await create_project(live_client, owner, "Gamma", status="draft")
        archived = await create_project(live_client, owner, "Delta", status="archived")

        stats = await live_client.get("/api/v1/projects/stats", headers=owner.auth)
        assert stats.status_code == 200
        assert stats.json() == {
            "total_projects": 4,
            "active_projects": 2,
            "draft_projects": 1,
            "archived_projects": 1,
            "organization_members": 1,
        }

        await live_client.delete(f"/api/v1/projects/{archived['id']}", headers=owner.auth)
        after = await live_client.get("/api/v1/projects/stats", headers=owner.auth)
        assert after.json()["total_projects"] == 3
        assert after.json()["archived_projects"] == 0

    async def test_counters_start_at_zero(self, live_client) -> None:
        owner = await register(live_client, email="s2@acme.example.com", organization_name="Acme")
        stats = await live_client.get("/api/v1/projects/stats", headers=owner.auth)
        assert stats.json() == {
            "total_projects": 0,
            "active_projects": 0,
            "draft_projects": 0,
            "archived_projects": 0,
            "organization_members": 1,
        }
