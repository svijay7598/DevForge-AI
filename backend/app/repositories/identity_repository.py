"""Repositories for users, organizations, membership and refresh tokens.

These are globally scoped by nature: a user exists before they belong to any
organization, and login must find them by email without a tenant context.
Access control for these objects lives in the service layer.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.models.identity import (
    Organization,
    OrganizationMember,
    RefreshToken,
    User,
)
from app.repositories.base import Repository


class UserRepository(Repository[User]):
    model = User

    async def get_by_email(self, email: str) -> User | None:
        # Emails are stored and compared lower-cased; see UserCreate.
        stmt = select(User).where(User.email == email.lower())
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def email_exists(self, email: str) -> bool:
        stmt = select(User.id).where(User.email == email.lower())
        result = await self.session.execute(stmt)
        return result.first() is not None

    async def get_with_memberships(self, user_id: uuid.UUID) -> User | None:
        stmt = (
            select(User)
            .where(User.id == user_id)
            .options(selectinload(User.memberships).selectinload(OrganizationMember.organization))
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def touch_last_login(self, user_id: uuid.UUID) -> None:
        await self.session.execute(
            update(User).where(User.id == user_id).values(last_login_at=datetime.now(UTC))
        )


class OrganizationRepository(Repository[Organization]):
    model = Organization

    async def get_by_slug(self, slug: str) -> Organization | None:
        stmt = select(Organization).where(Organization.slug == slug)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def slug_exists(self, slug: str) -> bool:
        stmt = select(Organization.id).where(Organization.slug == slug)
        result = await self.session.execute(stmt)
        return result.first() is not None


class OrganizationMemberRepository(Repository[OrganizationMember]):
    model = OrganizationMember

    async def get_membership(
        self, *, user_id: uuid.UUID, organization_id: uuid.UUID
    ) -> OrganizationMember | None:
        """The authorisation lookup for every request.

        A ``None`` here means the user has no access to this organization at
        all, which the API reports as 403 — never as a 404 that would confirm
        the organization exists.
        """
        stmt = select(OrganizationMember).where(
            OrganizationMember.user_id == user_id,
            OrganizationMember.organization_id == organization_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_user(self, user_id: uuid.UUID) -> Sequence[OrganizationMember]:
        stmt = (
            select(OrganizationMember)
            .where(OrganizationMember.user_id == user_id)
            .options(selectinload(OrganizationMember.organization))
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def list_for_organization(
        self, organization_id: uuid.UUID
    ) -> Sequence[OrganizationMember]:
        stmt = (
            select(OrganizationMember)
            .where(OrganizationMember.organization_id == organization_id)
            .options(selectinload(OrganizationMember.user))
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def count_owners(self, organization_id: uuid.UUID) -> int:
        stmt = select(OrganizationMember).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.role == "owner",
        )
        result = await self.session.execute(stmt)
        return len(result.scalars().all())


class RefreshTokenRepository(Repository[RefreshToken]):
    model = RefreshToken

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_family(self, family_id: uuid.UUID) -> None:
        """Revoke every token in a family.

        Called when an already-used refresh token is presented, which means
        the token leaked: the legitimate holder and the attacker both get cut
        off, and the user re-authenticates.
        """
        await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )

    async def revoke_all_for_user(self, user_id: uuid.UUID) -> None:
        await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )
