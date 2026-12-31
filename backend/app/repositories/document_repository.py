"""Document repositories — tenant-scoped by construction.

Every read starts from :meth:`TenantScopedRepository.scoped`, which pins
``organization_id`` before any other filter. That is the enforcement point
for isolation; see docs/adr/0008.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.orm import selectinload

from app.models.document import Document, DocumentPage, DocumentProcessingJob
from app.repositories.base import TenantScopedRepository


class DocumentRepository(TenantScopedRepository[Document]):
    model = Document

    async def get_with_detail(self, document_id: uuid.UUID) -> Document | None:
        stmt = (
            self.scoped()
            .where(Document.id == document_id)
            .options(
                selectinload(Document.uploaded_by),
                selectinload(Document.jobs),
            )
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_by_checksum(self, *, project_id: uuid.UUID, checksum: str) -> Document | None:
        """Has this project already got these exact bytes?

        Includes soft-deleted rows, because the unique constraint does not
        know about ``deleted_at``: inserting would raise an IntegrityError
        rather than produce a clean "already uploaded" message.
        """
        stmt = (
            self.scoped(include_deleted=True)
            .where(Document.project_id == project_id)
            .where(Document.checksum == checksum)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_project(
        self,
        *,
        project_id: uuid.UUID,
        status: str | None = None,
        kind: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[Document]:
        stmt = self.scoped().where(Document.project_id == project_id)
        if status:
            stmt = stmt.where(Document.status == status)
        if kind:
            stmt = stmt.where(Document.kind == kind)
        if search:
            stmt = stmt.where(Document.filename.ilike(f"%{search}%"))
        stmt = stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def count_for_project(
        self,
        *,
        project_id: uuid.UUID,
        status: str | None = None,
        kind: str | None = None,
        search: str | None = None,
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(Document)
            .where(Document.organization_id == self.organization_id)
            .where(Document.project_id == project_id)
            .where(Document.deleted_at.is_(None))
        )
        if status:
            stmt = stmt.where(Document.status == status)
        if kind:
            stmt = stmt.where(Document.kind == kind)
        if search:
            stmt = stmt.where(Document.filename.ilike(f"%{search}%"))
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def count_by_status(self, *, project_id: uuid.UUID) -> dict[str, int]:
        stmt = (
            select(Document.status, func.count())
            .where(Document.organization_id == self.organization_id)
            .where(Document.project_id == project_id)
            .where(Document.deleted_at.is_(None))
            .group_by(Document.status)
        )
        result = await self.session.execute(stmt)
        return {status: int(count) for status, count in result.all()}


class DocumentPageRepository(TenantScopedRepository[DocumentPage]):
    model = DocumentPage

    async def list_for_document(
        self, document_id: uuid.UUID, *, limit: int | None = None, offset: int = 0
    ) -> Sequence[DocumentPage]:
        stmt = (
            self.scoped()
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
            .offset(offset)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def get_page(self, document_id: uuid.UUID, page_number: int) -> DocumentPage | None:
        stmt = (
            self.scoped()
            .where(DocumentPage.document_id == document_id)
            .where(DocumentPage.page_number == page_number)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def delete_for_document(self, document_id: uuid.UUID) -> None:
        """Clear a document's pages before re-extracting.

        Re-processing must not append to the previous run's pages, or page 1
        would appear twice and every citation would become ambiguous.
        """
        await self.session.execute(
            delete(DocumentPage)
            .where(DocumentPage.organization_id == self.organization_id)
            .where(DocumentPage.document_id == document_id)
        )


class DocumentProcessingJobRepository(TenantScopedRepository[DocumentProcessingJob]):
    model = DocumentProcessingJob

    async def latest_for_document(self, document_id: uuid.UUID) -> DocumentProcessingJob | None:
        stmt = (
            self.scoped()
            .where(DocumentProcessingJob.document_id == document_id)
            .order_by(DocumentProcessingJob.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def count_attempts(self, document_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(DocumentProcessingJob)
            .where(DocumentProcessingJob.organization_id == self.organization_id)
            .where(DocumentProcessingJob.document_id == document_id)
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())
