"""Registration, login, token refresh and logout."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import AuthenticationError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.security import (
    TokenError,
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    refresh_token_expiry,
    verify_password,
)
from app.models.enums import OrganizationRole
from app.models.identity import (
    Organization,
    OrganizationMember,
    RefreshToken,
    User,
)
from app.repositories.audit_repository import AuditRepository
from app.repositories.identity_repository import (
    OrganizationMemberRepository,
    OrganizationRepository,
    RefreshTokenRepository,
    UserRepository,
)
from app.schemas.project import slugify

logger = get_logger(__name__)

#: Message used for both "no such user" and "wrong password". Distinguishing
#: them hands an attacker a free account-enumeration oracle.
INVALID_CREDENTIALS = "Incorrect email or password."


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    expires_at: datetime


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.users = UserRepository(session)
        self.organizations = OrganizationRepository(session)
        self.members = OrganizationMemberRepository(session)
        self.refresh_tokens = RefreshTokenRepository(session)
        self.audit = AuditRepository(session)

    # ------------------------------------------------------------------ register
    async def register(
        self,
        *,
        email: str,
        password: str,
        full_name: str,
        organization_name: str,
        correlation_id: str | None = None,
    ) -> tuple[User, Organization, IssuedTokens]:
        """Create a user, their organization, and sign them in.

        All three happen in one transaction: a user without an organization
        has no usable surface, and an organization without an owner is
        unmanageable.
        """
        if await self.users.email_exists(email):
            raise ConflictError("An account with that email already exists.")

        user = User(
            email=email.lower(),
            full_name=full_name,
            hashed_password=hash_password(password),
            is_active=True,
        )
        self.users.add(user)
        await self.session.flush()

        organization = Organization(
            name=organization_name,
            slug=await self._unique_org_slug(organization_name),
            is_active=True,
        )
        self.organizations.add(organization)
        await self.session.flush()

        membership = OrganizationMember(
            organization_id=organization.id,
            user_id=user.id,
            role=OrganizationRole.OWNER.value,
        )
        self.members.add(membership)
        await self.session.flush()

        self.audit.record(
            action="auth.register",
            resource_type="user",
            resource_id=str(user.id),
            organization_id=organization.id,
            actor_user_id=user.id,
            correlation_id=correlation_id,
            detail={"organization_slug": organization.slug},
        )

        tokens = await self._issue_tokens(user=user, organization_id=organization.id)
        logger.info("user_registered", user_id=str(user.id), org_id=str(organization.id))
        return user, organization, tokens

    async def _unique_org_slug(self, name: str) -> str:
        base = slugify(name)
        candidate = base
        suffix = 2
        while await self.organizations.slug_exists(candidate):
            candidate = f"{base}-{suffix}"
            suffix += 1
        return candidate

    # --------------------------------------------------------------------- login
    async def login(
        self, *, email: str, password: str, correlation_id: str | None = None
    ) -> tuple[User, IssuedTokens]:
        user = await self.users.get_by_email(email)

        if user is None:
            # Hash anyway so a missing account and a wrong password take
            # comparable time. Without this, response latency leaks which
            # emails are registered.
            hash_password(password)
            raise AuthenticationError(INVALID_CREDENTIALS)

        if not verify_password(password, user.hashed_password):
            logger.warning("login_failed", user_id=str(user.id))
            raise AuthenticationError(INVALID_CREDENTIALS)

        if not user.is_active:
            raise AuthenticationError("This account has been deactivated.")

        memberships = await self.members.list_for_user(user.id)
        organization_id = memberships[0].organization_id if memberships else None

        await self.users.touch_last_login(user.id)
        self.audit.record(
            action="auth.login",
            resource_type="user",
            resource_id=str(user.id),
            organization_id=organization_id,
            actor_user_id=user.id,
            correlation_id=correlation_id,
        )

        tokens = await self._issue_tokens(user=user, organization_id=organization_id)
        logger.info("user_logged_in", user_id=str(user.id))
        return user, tokens

    # ------------------------------------------------------------------- refresh
    async def refresh(
        self, *, refresh_token: str, correlation_id: str | None = None
    ) -> tuple[User, IssuedTokens]:
        """Rotate a refresh token.

        Reuse detection: presenting a token that has already been exchanged
        means it was captured, so the entire family is revoked and everyone
        holding it must authenticate again.
        """
        token_hash = hash_refresh_token(refresh_token)
        stored = await self.refresh_tokens.get_by_hash(token_hash)

        if stored is None:
            raise AuthenticationError("Invalid refresh token.")

        now = datetime.now(UTC)

        if stored.used_at is not None:
            await self.refresh_tokens.revoke_family(stored.family_id)
            self.audit.record(
                action="auth.refresh.reuse_detected",
                resource_type="refresh_token",
                resource_id=str(stored.id),
                actor_user_id=stored.user_id,
                correlation_id=correlation_id,
                detail={"family_id": str(stored.family_id)},
            )
            logger.warning("refresh_token_reuse", user_id=str(stored.user_id))
            # Commit before raising. The request-scoped session rolls back on
            # any exception, so without this the revocation — the entire point
            # of reuse detection — would be discarded and the leaked family
            # would keep working. An integration test covers exactly this.
            await self.session.commit()
            raise AuthenticationError(
                "This refresh token has already been used. Please sign in again."
            )

        if stored.revoked_at is not None:
            raise AuthenticationError("This refresh token has been revoked.")

        if stored.expires_at <= now:
            raise AuthenticationError("This refresh token has expired.")

        user = await self.users.get(stored.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("Account is unavailable.")

        stored.used_at = now

        memberships = await self.members.list_for_user(user.id)
        organization_id = memberships[0].organization_id if memberships else None

        tokens = await self._issue_tokens(
            user=user, organization_id=organization_id, family_id=stored.family_id
        )
        return user, tokens

    # -------------------------------------------------------------------- logout
    async def logout(
        self, *, refresh_token: str | None, user_id: uuid.UUID, all_sessions: bool = False
    ) -> None:
        """Revoke refresh tokens.

        The access token remains valid until it expires — that is the
        trade-off of stateless JWTs, and why the access lifetime is short.
        """
        if all_sessions:
            await self.refresh_tokens.revoke_all_for_user(user_id)
            return
        if refresh_token:
            stored = await self.refresh_tokens.get_by_hash(hash_refresh_token(refresh_token))
            if stored is not None and stored.user_id == user_id:
                await self.refresh_tokens.revoke_family(stored.family_id)

    # -------------------------------------------------------------------- tokens
    async def _issue_tokens(
        self,
        *,
        user: User,
        organization_id: uuid.UUID | None,
        family_id: uuid.UUID | None = None,
    ) -> IssuedTokens:
        try:
            access_token, expires_at = create_access_token(
                settings=self.settings,
                user_id=user.id,
                email=user.email,
                organization_id=organization_id,
            )
        except TokenError as exc:
            # Misconfiguration, not a client error — surface it as 500 with a
            # message an operator can act on.
            logger.error("token_issue_failed", error=str(exc))
            raise

        raw_refresh = generate_refresh_token()
        self.refresh_tokens.add(
            RefreshToken(
                user_id=user.id,
                token_hash=hash_refresh_token(raw_refresh),
                family_id=family_id or uuid.uuid4(),
                expires_at=refresh_token_expiry(self.settings),
            )
        )
        await self.session.flush()

        return IssuedTokens(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_at=expires_at,
        )

    # ------------------------------------------------------------------ identity
    async def load_user(self, user_id: uuid.UUID) -> User:
        user = await self.users.get(user_id)
        if user is None:
            raise NotFoundError("User not found.")
        return user
