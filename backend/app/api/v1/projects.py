"""Project endpoints.

Routes stay thin: validate, delegate, serialise. Authorisation lives in the
service, and tenant scoping in the repository.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import AuthContextDep, CorrelationIdDep, SessionDep
from app.models.enums import ProjectStatus
from app.schemas.project import (
    DashboardStats,
    ProjectCreate,
    ProjectListResponse,
    ProjectMemberAdd,
    ProjectMemberResponse,
    ProjectResponse,
    ProjectSummary,
    ProjectUpdate,
)
from app.services.project_service import ProjectService

router = APIRouter(prefix="/projects", tags=["projects"])


def _to_response(project: object) -> ProjectResponse:
    """Build the detail response.

    ``ProjectMemberResponse`` flattens the related user itself, so the ORM
    graph validates in one pass.
    """
    return ProjectResponse.model_validate(project, from_attributes=True)


@router.get("", response_model=ProjectListResponse, summary="List projects")
async def list_projects(
    context: AuthContextDep,
    session: SessionDep,
    status_filter: Annotated[ProjectStatus | None, Query(alias="status")] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProjectListResponse:
    service = ProjectService(session, context)
    items, total = await service.list_projects(
        status=status_filter, search=search, limit=limit, offset=offset
    )
    return ProjectListResponse(
        items=[ProjectSummary.model_validate(p, from_attributes=True) for p in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a project",
)
async def create_project(
    payload: ProjectCreate,
    context: AuthContextDep,
    session: SessionDep,
    correlation_id: CorrelationIdDep,
) -> ProjectResponse:
    service = ProjectService(session, context)
    project = await service.create_project(payload, correlation_id=correlation_id)
    return await _reload(service, project.id)


@router.get("/stats", response_model=DashboardStats, summary="Dashboard counters")
async def project_stats(
    context: AuthContextDep,
    session: SessionDep,
) -> DashboardStats:
    service = ProjectService(session, context)
    return DashboardStats(**await service.dashboard_stats())


@router.get("/{project_id}", response_model=ProjectResponse, summary="Get a project")
async def get_project(
    project_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
) -> ProjectResponse:
    service = ProjectService(session, context)
    return _to_response(await service.get_project(project_id))


@router.put("/{project_id}", response_model=ProjectResponse, summary="Update a project")
async def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    context: AuthContextDep,
    session: SessionDep,
    correlation_id: CorrelationIdDep,
) -> ProjectResponse:
    service = ProjectService(session, context)
    project = await service.update_project(project_id, payload, correlation_id=correlation_id)
    return _to_response(project)


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Archive a project (soft delete)",
)
async def delete_project(
    project_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    correlation_id: CorrelationIdDep,
) -> None:
    service = ProjectService(session, context)
    await service.delete_project(project_id, correlation_id=correlation_id)


@router.post(
    "/{project_id}/members",
    response_model=ProjectMemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add or update a project member",
)
async def add_member(
    project_id: uuid.UUID,
    payload: ProjectMemberAdd,
    context: AuthContextDep,
    session: SessionDep,
    correlation_id: CorrelationIdDep,
) -> ProjectMemberResponse:
    service = ProjectService(session, context)
    member = await service.add_member(
        project_id,
        user_id=payload.user_id,
        role=payload.role,
        correlation_id=correlation_id,
    )
    await session.refresh(member, ["user"])
    return ProjectMemberResponse.model_validate(member, from_attributes=True)


@router.delete(
    "/{project_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a project member",
)
async def remove_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    context: AuthContextDep,
    session: SessionDep,
    correlation_id: CorrelationIdDep,
) -> None:
    service = ProjectService(session, context)
    await service.remove_member(project_id, user_id, correlation_id=correlation_id)


async def _reload(service: ProjectService, project_id: uuid.UUID) -> ProjectResponse:
    return _to_response(await service.get_project(project_id))
