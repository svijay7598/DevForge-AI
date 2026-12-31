"""Authentication endpoints."""

from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import (
    AuthContextDep,
    CorrelationIdDep,
    CurrentUserDep,
    SessionDep,
    SettingsDep,
)
from app.repositories.identity_repository import OrganizationMemberRepository
from app.schemas.auth import (
    CurrentUserResponse,
    LoginRequest,
    OrganizationSummary,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
)
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an account and its first organization",
)
async def register(
    payload: RegisterRequest,
    session: SessionDep,
    settings: SettingsDep,
    correlation_id: CorrelationIdDep,
) -> TokenResponse:
    service = AuthService(session, settings)
    _user, _organization, tokens = await service.register(
        email=payload.email,
        password=payload.password,
        full_name=payload.full_name,
        organization_name=payload.organization_name,
        correlation_id=correlation_id,
    )
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_at=tokens.expires_at,
    )


@router.post("/login", response_model=TokenResponse, summary="Exchange credentials for tokens")
async def login(
    payload: LoginRequest,
    session: SessionDep,
    settings: SettingsDep,
    correlation_id: CorrelationIdDep,
) -> TokenResponse:
    service = AuthService(session, settings)
    _user, tokens = await service.login(
        email=payload.email, password=payload.password, correlation_id=correlation_id
    )
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_at=tokens.expires_at,
    )


@router.post("/refresh", response_model=TokenResponse, summary="Rotate a refresh token")
async def refresh(
    payload: RefreshRequest,
    session: SessionDep,
    settings: SettingsDep,
    correlation_id: CorrelationIdDep,
) -> TokenResponse:
    service = AuthService(session, settings)
    _user, tokens = await service.refresh(
        refresh_token=payload.refresh_token, correlation_id=correlation_id
    )
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_at=tokens.expires_at,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke refresh tokens for this session",
)
async def logout(
    payload: RefreshRequest,
    user: CurrentUserDep,
    session: SessionDep,
    settings: SettingsDep,
) -> None:
    service = AuthService(session, settings)
    await service.logout(refresh_token=payload.refresh_token, user_id=user.id)


@router.get("/me", response_model=CurrentUserResponse, summary="The authenticated user")
async def me(
    context: AuthContextDep,
    session: SessionDep,
) -> CurrentUserResponse:
    """Identity plus the organizations and permissions that apply right now.

    The frontend uses the permission list to decide what to render. It is a
    user-experience aid only — every endpoint re-checks server-side.
    """
    memberships = await OrganizationMemberRepository(session).list_for_user(context.user_id)
    return CurrentUserResponse(
        id=context.user.id,
        email=context.user.email,
        full_name=context.user.full_name,
        is_active=context.user.is_active,
        last_login_at=context.user.last_login_at,
        created_at=context.user.created_at,
        organizations=[
            OrganizationSummary(
                id=m.organization.id,
                name=m.organization.name,
                slug=m.organization.slug,
                role=m.role,
            )
            for m in memberships
        ],
        active_organization_id=context.organization_id,
        permissions=sorted(p.value for p in context.permissions),
    )
