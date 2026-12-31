"""Repository base classes.

The important one is :class:`TenantScopedRepository`. Tenant isolation is
enforced *here*, not in route guards and not in service code, because this is
the only layer that builds queries. A developer writing a new endpoint cannot
forget the organization filter: there is no method that omits it.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.base import Base


class Repository[ModelT: Base]:
    """Plain repository for globally scoped tables (users, organizations)."""

    model: type[ModelT]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, entity_id: uuid.UUID) -> ModelT | None:
        return await self.session.get(self.model, entity_id)

    def add(self, entity: ModelT) -> ModelT:
        self.session.add(entity)
        return entity

    async def delete(self, entity: ModelT) -> None:
        await self.session.delete(entity)

    async def flush(self) -> None:
        await self.session.flush()


class TenantScopedRepository[ModelT: Base](Repository[ModelT]):
    """Repository whose every query is confined to one organization.

    Construction requires an ``organization_id``. The filter is applied by
    :meth:`scoped`, which all read paths go through, so an isolation bug would
    require deliberately bypassing this class rather than merely forgetting a
    ``where`` clause.

    Soft-deleted rows are excluded by default; pass ``include_deleted=True``
    where that is genuinely wanted.
    """

    def __init__(self, session: AsyncSession, organization_id: uuid.UUID) -> None:
        super().__init__(session)
        self.organization_id = organization_id

    def scoped(self, *, include_deleted: bool = False) -> Select[ModelT]:
        stmt = select(self.model).where(
            self.model.organization_id == self.organization_id  # type: ignore[attr-defined]
        )
        if not include_deleted and hasattr(self.model, "deleted_at"):
            stmt = stmt.where(self.model.deleted_at.is_(None))  # type: ignore[attr-defined]
        return stmt

    async def get(self, entity_id: uuid.UUID) -> ModelT | None:
        """Scoped override.

        ``session.get()`` bypasses the tenant filter by design, so it must not
        be inherited here: a leaked id from another tenant would otherwise
        resolve. Returning ``None`` for a foreign id makes cross-tenant probing
        indistinguishable from a genuine 404.
        """
        stmt = self.scoped().where(self.model.id == entity_id)  # type: ignore[attr-defined]
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        order_by: Any | None = None,
        include_deleted: bool = False,
    ) -> Sequence[ModelT]:
        stmt = self.scoped(include_deleted=include_deleted)
        if order_by is not None:
            stmt = stmt.order_by(order_by)
        result = await self.session.execute(stmt.limit(limit).offset(offset))
        return result.scalars().all()

    async def count(self, *, include_deleted: bool = False) -> int:
        inner = self.scoped(include_deleted=include_deleted).subquery()
        result = await self.session.execute(select(func.count()).select_from(inner))
        return int(result.scalar_one())
