"""Helpers for building accounts in integration tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from httpx import AsyncClient


@dataclass(slots=True)
class Account:
    email: str
    password: str
    access_token: str
    refresh_token: str
    user_id: str
    organization_id: str

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access_token}"}


async def register(
    client: AsyncClient,
    *,
    email: str,
    organization_name: str,
    password: str = "CorrectHorseBattery9",
    full_name: str = "Test User",
) -> Account:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
            "organization_name": organization_name,
        },
    )
    assert response.status_code == 201, response.text
    tokens = response.json()

    me = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert me.status_code == 200, me.text
    profile = me.json()

    return Account(
        email=email,
        password=password,
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        user_id=profile["id"],
        organization_id=profile["active_organization_id"],
    )


async def create_project(
    client: AsyncClient, account: Account, name: str, **extra: Any
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/projects",
        json={"name": name, **extra},
        headers=account.auth,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def join_organization(*, user_id: str, organization_id: str, role: str) -> None:
    """Add an existing user to an organization with a given role.

    Phase 2 has no organization-invitation endpoint yet, so RBAC tests seed
    membership directly. This writes the same row the future invite flow will
    write, which keeps the test honest about what it is exercising.
    """
    import uuid as _uuid

    from app.database.session import session_scope
    from app.models.identity import OrganizationMember

    async with session_scope() as session:
        session.add(
            OrganizationMember(
                organization_id=_uuid.UUID(organization_id),
                user_id=_uuid.UUID(user_id),
                role=role,
            )
        )


def headers_for(account: Account, organization_id: str) -> dict[str, str]:
    """Auth headers that act within a specific organization."""
    return {**account.auth, "X-Organization-ID": organization_id}
