"""Audit log writes. Append-only — there is deliberately no update or delete."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select

from app.models.audit import AuditLog
from app.repositories.base import Repository


class AuditRepository(Repository[AuditLog]):
    model = AuditLog

    def record(
        self,
        *,
        action: str,
        resource_type: str,
        organization_id: uuid.UUID | None = None,
        actor_user_id: uuid.UUID | None = None,
        resource_id: str | None = None,
        correlation_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Stage an audit entry.

        Not committed here: the entry joins the caller's transaction, so an
        action that rolls back leaves no audit record claiming it happened.
        """
        entry = AuditLog(
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            correlation_id=correlation_id,
            detail=detail or {},
        )
        self.session.add(entry)
        return entry

    async def list_for_organization(
        self, organization_id: uuid.UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[AuditLog]:
        stmt = (
            select(AuditLog)
            .where(AuditLog.organization_id == organization_id)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()
