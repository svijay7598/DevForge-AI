"""Repositories for analysis runs, findings and clarification questions.

Tenant scoping comes from :class:`TenantScopedRepository` and is not
re-implemented here. What these add are the reads the analysis screen
needs, written once so no call site has to remember the organisation
predicate or which relationships must be eager-loaded.

Every finding read here loads its anchors. That is not an optimisation —
a finding without the requirements it is about is the thing this phase
exists to prevent anyone seeing, and making the join the default means no
screen can accidentally render one.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import Select, and_, func, select
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from app.models.enums import AnalysisRunStatus, FindingKind, FindingStatus, QuestionStatus
from app.models.finding import AnalysisRun, ClarificationQuestion, Finding, FindingRequirement
from app.repositories.base import TenantScopedRepository


class AnalysisRunRepository(TenantScopedRepository[AnalysisRun]):
    model = AnalysisRun

    async def list_for_project(
        self, project_id: uuid.UUID, *, limit: int = 20
    ) -> Sequence[AnalysisRun]:
        """Runs newest first — the order someone checking on one wants."""
        stmt = (
            self.scoped()
            .where(AnalysisRun.project_id == project_id)
            .order_by(AnalysisRun.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def latest_for_project(self, project_id: uuid.UUID) -> AnalysisRun | None:
        runs = await self.list_for_project(project_id, limit=1)
        return runs[0] if runs else None

    async def active_for_project(self, project_id: uuid.UUID) -> AnalysisRun | None:
        """A run already queued or running, if there is one.

        Used to refuse starting a second, for the same reason extraction
        does: two concurrent passes would spend two sets of model calls to
        produce two copies of the same finding list.
        """
        stmt = (
            self.scoped()
            .where(AnalysisRun.project_id == project_id)
            .where(
                AnalysisRun.status.in_(
                    (AnalysisRunStatus.QUEUED.value, AnalysisRunStatus.RUNNING.value)
                )
            )
            .order_by(AnalysisRun.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()


class FindingRepository(TenantScopedRepository[Finding]):
    model = Finding

    async def get_with_anchors(self, finding_id: uuid.UUID) -> Finding | None:
        stmt = self.scoped().where(Finding.id == finding_id).options(selectinload(Finding.anchors))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_run(
        self,
        run_id: uuid.UUID,
        *,
        kind: FindingKind | None = None,
        status: FindingStatus | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> Sequence[Finding]:
        """A page of findings, in the order the run recorded them.

        Ordered by ordinal rather than by creation time: findings are
        written in one transaction and share a timestamp, and a list that
        reshuffles on reload is one a reviewer cannot work through.
        """
        stmt = (
            self._filtered(run_id, kind=kind, status=status)
            .options(selectinload(Finding.anchors))
            .order_by(Finding.ordinal)
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def count_for_run(
        self,
        run_id: uuid.UUID,
        *,
        kind: FindingKind | None = None,
        status: FindingStatus | None = None,
    ) -> int:
        inner = self._filtered(run_id, kind=kind, status=status).subquery()
        result = await self.session.execute(select(func.count()).select_from(inner))
        return int(result.scalar_one())

    async def count_by_kind(self, run_id: uuid.UUID) -> dict[str, int]:
        """Totals per kind, so the filter chips count the rows below them."""
        stmt = select(Finding.kind, func.count()).where(self._live(run_id)).group_by(Finding.kind)
        result = await self.session.execute(stmt)
        return {kind: int(total) for kind, total in result.all()}

    async def count_by_status(self, run_id: uuid.UUID) -> dict[str, int]:
        stmt = (
            select(Finding.status, func.count()).where(self._live(run_id)).group_by(Finding.status)
        )
        result = await self.session.execute(stmt)
        return {status: int(total) for status, total in result.all()}

    def _live(self, run_id: uuid.UUID) -> ColumnElement[bool]:
        """One run's undeleted findings, for this tenant. The whole predicate."""
        return and_(
            Finding.organization_id == self.organization_id,
            Finding.run_id == run_id,
            Finding.deleted_at.is_(None),
        )

    def _filtered(
        self,
        run_id: uuid.UUID,
        *,
        kind: FindingKind | None,
        status: FindingStatus | None,
    ) -> Select[Finding]:
        stmt = self.scoped().where(Finding.run_id == run_id)
        if kind is not None:
            stmt = stmt.where(Finding.kind == kind.value)
        if status is not None:
            stmt = stmt.where(Finding.status == status.value)
        return stmt


class FindingRequirementRepository(TenantScopedRepository[FindingRequirement]):
    model = FindingRequirement


class ClarificationQuestionRepository(TenantScopedRepository[ClarificationQuestion]):
    model = ClarificationQuestion

    async def list_for_run(
        self,
        run_id: uuid.UUID,
        *,
        status: QuestionStatus | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> Sequence[ClarificationQuestion]:
        stmt = self.scoped().where(ClarificationQuestion.run_id == run_id)
        if status is not None:
            stmt = stmt.where(ClarificationQuestion.status == status.value)
        stmt = stmt.order_by(ClarificationQuestion.ordinal).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def count_by_status(self, run_id: uuid.UUID) -> dict[str, int]:
        stmt = (
            select(ClarificationQuestion.status, func.count())
            .where(ClarificationQuestion.organization_id == self.organization_id)
            .where(ClarificationQuestion.run_id == run_id)
            .where(ClarificationQuestion.deleted_at.is_(None))
            .group_by(ClarificationQuestion.status)
        )
        result = await self.session.execute(stmt)
        return {status: int(total) for status, total in result.all()}
