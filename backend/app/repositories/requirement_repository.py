"""Repositories for requirements, their runs and their provenance.

Tenant scoping comes from :class:`TenantScopedRepository` and is not
re-implemented here. What these add are the reads the requirements screen
needs — a filtered, ordered page of requirements, and one requirement with
its evidence eagerly loaded — written once so no call site has to remember
the organisation predicate or the join.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import Select, func, select
from sqlalchemy.orm import selectinload

from app.models.enums import RequirementKind, RequirementRunStatus, RequirementStatus
from app.models.requirement import Requirement, RequirementEvidence, RequirementRun
from app.repositories.base import TenantScopedRepository


class RequirementRunRepository(TenantScopedRepository[RequirementRun]):
    model = RequirementRun

    async def list_for_project(
        self, project_id: uuid.UUID, *, limit: int = 20
    ) -> Sequence[RequirementRun]:
        """Runs newest first — the order someone checking on one wants."""
        stmt = (
            self.scoped()
            .where(RequirementRun.project_id == project_id)
            .order_by(RequirementRun.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def latest_for_project(self, project_id: uuid.UUID) -> RequirementRun | None:
        runs = await self.list_for_project(project_id, limit=1)
        return runs[0] if runs else None

    async def active_for_project(self, project_id: uuid.UUID) -> RequirementRun | None:
        """A run already queued or running, if there is one.

        Used to refuse starting a second. Two concurrent runs over the same
        project would both read every page and both write a full set of
        requirements, doubling the bill to produce a duplicate list nobody
        asked for.
        """
        stmt = (
            self.scoped()
            .where(RequirementRun.project_id == project_id)
            .where(
                RequirementRun.status.in_(
                    (RequirementRunStatus.QUEUED.value, RequirementRunStatus.RUNNING.value)
                )
            )
            .order_by(RequirementRun.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()


class RequirementRepository(TenantScopedRepository[Requirement]):
    model = Requirement

    async def get_with_evidence(self, requirement_id: uuid.UUID) -> Requirement | None:
        """One requirement and the spans that ground it.

        Eager-loaded because the detail view always needs them and the
        alternative is a lazy load on a closed async session, which fails
        loudly but only in the one code path nobody exercises locally.
        """
        stmt = (
            self.scoped()
            .where(Requirement.id == requirement_id)
            .options(selectinload(Requirement.evidence))
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_project(
        self,
        project_id: uuid.UUID,
        *,
        status: RequirementStatus | None = None,
        kind: RequirementKind | None = None,
        run_id: uuid.UUID | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> Sequence[Requirement]:
        """A page of requirements, in the order the documents stated them.

        Ordered by run then ordinal rather than by creation time: two
        requirements written in the same transaction share a timestamp, and
        a list that reshuffles on reload is one a reviewer cannot work
        through.
        """
        stmt = (
            self._filtered(project_id, status=status, kind=kind, run_id=run_id)
            .options(selectinload(Requirement.evidence))
            .order_by(Requirement.run_id, Requirement.ordinal)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def count_for_project(
        self,
        project_id: uuid.UUID,
        *,
        status: RequirementStatus | None = None,
        kind: RequirementKind | None = None,
        run_id: uuid.UUID | None = None,
    ) -> int:
        inner = self._filtered(project_id, status=status, kind=kind, run_id=run_id).subquery()
        result = await self.session.execute(select(func.count()).select_from(inner))
        return int(result.scalar_one())

    async def count_by_status(
        self, project_id: uuid.UUID, *, run_id: uuid.UUID | None = None
    ) -> dict[str, int]:
        """Totals per status, for the review screen's summary.

        Scoped to one run when asked, so the filter chips count the same
        rows the list below them shows.
        """
        stmt = (
            select(Requirement.status, func.count())
            .where(Requirement.organization_id == self.organization_id)
            .where(Requirement.project_id == project_id)
            .where(Requirement.deleted_at.is_(None))
            .group_by(Requirement.status)
        )
        if run_id is not None:
            stmt = stmt.where(Requirement.run_id == run_id)
        result = await self.session.execute(stmt)
        return {status: int(total) for status, total in result.all()}

    def _filtered(
        self,
        project_id: uuid.UUID,
        *,
        status: RequirementStatus | None,
        kind: RequirementKind | None,
        run_id: uuid.UUID | None,
    ) -> Select[Requirement]:
        stmt = self.scoped().where(Requirement.project_id == project_id)
        if status is not None:
            stmt = stmt.where(Requirement.status == status.value)
        if kind is not None:
            stmt = stmt.where(Requirement.kind == kind.value)
        if run_id is not None:
            stmt = stmt.where(Requirement.run_id == run_id)
        return stmt


class RequirementEvidenceRepository(TenantScopedRepository[RequirementEvidence]):
    model = RequirementEvidence
