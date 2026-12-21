"""Document business logic.

Mirrors ``ProjectService``: every method takes an :class:`AuthContext`,
checks the organisation permission, then re-checks against the project the
document belongs to. Repositories are built from
``context.organization_id``, so a bug here still cannot reach another
tenant's rows.

Extraction is deliberately **not** done here. It happens in a worker, for
two reasons: a 400-page PDF would otherwise hold an HTTP request open for
tens of seconds, and extraction parses hostile input, which belongs
somewhere that is not also serving every other request.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.models.document import Document, DocumentPage, DocumentProcessingJob
from app.models.enums import (
    ChunkStatus,
    DocumentKind,
    DocumentStatus,
    Permission,
    ProcessingJobStatus,
    ProjectRole,
)
from app.repositories.audit_repository import AuditRepository
from app.repositories.document_repository import (
    DocumentPageRepository,
    DocumentProcessingJobRepository,
    DocumentRepository,
)
from app.repositories.project_repository import ProjectMemberRepository, ProjectRepository
from app.repositories.rag_repository import DocumentChunkRepository
from app.services.authorization import AuthContext
from app.services.upload_validation import UploadRejected, validate_upload
from app.storage.base import DocumentStorage, StorageError
from app.utils.file_types import SNIFF_LENGTH

logger = get_logger(__name__)


class UploadValidationError(ValidationError):
    """An upload was refused by policy.

    Carries the machine-readable reason alongside the human sentence so the
    frontend can special-case a few of them (a duplicate is worth a
    different affordance than a wrong file type).
    """

    def __init__(self, rejection: UploadRejected) -> None:
        super().__init__(rejection.detail)
        self.reason = rejection.reason


class DocumentService:
    def __init__(
        self,
        session: AsyncSession,
        context: AuthContext,
        storage: DocumentStorage,
    ) -> None:
        self.session = session
        self.context = context
        self.storage = storage
        self.documents = DocumentRepository(session, context.organization_id)
        self.pages = DocumentPageRepository(session, context.organization_id)
        self.jobs = DocumentProcessingJobRepository(session, context.organization_id)
        self.projects = ProjectRepository(session, context.organization_id)
        self.project_members = ProjectMemberRepository(session)
        self.chunks = DocumentChunkRepository(session, context.organization_id)
        self.audit = AuditRepository(session)

    # ------------------------------------------------------------------ upload
    async def upload(
        self,
        *,
        project_id: uuid.UUID,
        filename: str | None,
        stream: AsyncIterator[bytes],
        max_bytes: int,
        kind: DocumentKind = DocumentKind.OTHER,
        correlation_id: str | None = None,
    ) -> Document:
        """Validate, store and register an upload.

        The stream is consumed exactly once. The first chunk is held back
        long enough to sniff the format, then replayed into storage, so a
        rejected file never reaches the disk.
        """
        await self._require_project(project_id, Permission.DOCUMENT_UPLOAD)

        head, replayed = await self._peek(stream)
        decision = validate_upload(filename=filename, head=head)
        if isinstance(decision, UploadRejected):
            logger.info(
                "upload_rejected",
                reason=decision.reason,
                project_id=str(project_id),
            )
            raise UploadValidationError(decision)

        try:
            stored = await self.storage.save(
                organization_id=self.context.organization_id,
                project_id=project_id,
                content=replayed,
                max_bytes=max_bytes,
            )
        except StorageError as exc:
            raise ValidationError(str(exc)) from exc

        existing = await self.documents.find_by_checksum(
            project_id=project_id, checksum=stored.checksum
        )
        if existing is not None:
            # The bytes are already on disk twice at this point. Drop the
            # copy we just made rather than leaking it.
            await self.storage.delete(stored.key)
            raise ConflictError(
                f"'{existing.filename}' already contains exactly these "
                "contents. Delete it first if you meant to replace it."
            )

        document = Document(
            organization_id=self.context.organization_id,
            project_id=project_id,
            filename=decision.filename,
            content_type=decision.content_type,
            file_format=decision.file_format.value,
            kind=kind.value,
            size_bytes=stored.size_bytes,
            checksum=stored.checksum,
            storage_key=stored.key,
            status=DocumentStatus.PENDING.value,
            uploaded_by_id=self.context.user_id,
        )
        self.documents.add(document)
        await self.session.flush()

        self.audit.record(
            action="document.upload",
            resource_type="document",
            resource_id=str(document.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={
                "filename": document.filename,
                "format": document.file_format,
                "size_bytes": document.size_bytes,
            },
        )
        logger.info(
            "document_uploaded",
            document_id=str(document.id),
            project_id=str(project_id),
            format=document.file_format,
            size_bytes=document.size_bytes,
        )
        return document

    @staticmethod
    async def _peek(
        stream: AsyncIterator[bytes],
    ) -> tuple[bytes, AsyncIterator[bytes]]:
        """Read enough to sniff, and return a stream that replays it.

        Buffers only the sniff window, so the size cap still protects us:
        a huge file is never materialised to decide whether it is allowed.
        """
        buffered = b""
        async for chunk in stream:
            buffered += chunk
            if len(buffered) >= SNIFF_LENGTH:
                break

        head = buffered[:SNIFF_LENGTH]

        async def _replay() -> AsyncIterator[bytes]:
            if buffered:
                yield buffered
            async for chunk in stream:
                yield chunk

        return head, _replay()

    # --------------------------------------------------------------- retrieval
    async def list_documents(
        self,
        *,
        project_id: uuid.UUID,
        status: DocumentStatus | None = None,
        kind: DocumentKind | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[Sequence[Document], int]:
        await self._require_project(project_id, Permission.DOCUMENT_READ)
        status_value = status.value if status else None
        kind_value = kind.value if kind else None
        items = await self.documents.list_for_project(
            project_id=project_id,
            status=status_value,
            kind=kind_value,
            search=search,
            limit=limit,
            offset=offset,
        )
        total = await self.documents.count_for_project(
            project_id=project_id,
            status=status_value,
            kind=kind_value,
            search=search,
        )
        return items, total

    async def get_document(self, document_id: uuid.UUID) -> Document:
        self.context.require(Permission.DOCUMENT_READ)
        document = await self.documents.get_with_detail(document_id)
        if document is None:
            raise NotFoundError(f"Document {document_id} was not found.")
        await self._require_project(document.project_id, Permission.DOCUMENT_READ)
        return document

    async def get_pages(
        self, document_id: uuid.UUID, *, limit: int = 50, offset: int = 0
    ) -> tuple[Document, Sequence[DocumentPage]]:
        document = await self.get_document(document_id)
        pages = await self.pages.list_for_document(document_id, limit=limit, offset=offset)
        return document, pages

    async def open_content(self, document_id: uuid.UUID) -> tuple[Document, AsyncIterator[bytes]]:
        """Stream the original bytes back.

        Serving from the API rather than statically is the point: the stored
        file lives outside any web root, so this permission check is the only
        way to reach it.
        """
        document = await self.get_document(document_id)
        try:
            return document, await self.storage.open(document.storage_key)
        except StorageError as exc:
            raise NotFoundError("The stored file for this document is missing.") from exc

    async def stats(self, project_id: uuid.UUID) -> dict[str, int]:
        await self._require_project(project_id, Permission.DOCUMENT_READ)
        by_status = await self.documents.count_by_status(project_id=project_id)
        return {
            "total_documents": sum(by_status.values()),
            "pending": by_status.get(DocumentStatus.PENDING.value, 0),
            "processing": by_status.get(DocumentStatus.PROCESSING.value, 0),
            "ready": by_status.get(DocumentStatus.READY.value, 0),
            "failed": by_status.get(DocumentStatus.FAILED.value, 0),
        }

    # ---------------------------------------------------------------- mutation
    async def update_kind(
        self,
        document_id: uuid.UUID,
        kind: DocumentKind,
        *,
        correlation_id: str | None = None,
    ) -> Document:
        document = await self.get_document(document_id)
        await self._require_project(document.project_id, Permission.DOCUMENT_UPLOAD)
        document.kind = kind.value
        await self.session.flush()
        self.audit.record(
            action="document.update",
            resource_type="document",
            resource_id=str(document_id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={"kind": kind.value},
        )
        return document

    async def delete_document(
        self, document_id: uuid.UUID, *, correlation_id: str | None = None
    ) -> None:
        """Soft-delete the row and hard-delete the bytes.

        Asymmetric on purpose. The row is audit history and other tables may
        reference it; the file is the thing a user asked to be rid of, and
        keeping it would make "delete" a lie.
        """
        self.context.require(Permission.DOCUMENT_DELETE)
        document = await self.documents.get(document_id)
        if document is None:
            raise NotFoundError(f"Document {document_id} was not found.")
        await self._require_project(document.project_id, Permission.DOCUMENT_DELETE)

        document.deleted_at = datetime.now(UTC)
        # Chunks are hard-deleted even though the document row is only
        # soft-deleted. A soft-deleted document's vectors would still be the
        # nearest neighbours to a query, and retrieval that has to remember
        # to exclude them is retrieval that will one day forget. Removing
        # them makes the deletion true at the index level, not just at the
        # query level.
        removed = await self.chunks.delete_for_document(document_id)
        document.chunk_count = 0
        document.indexing_status = ChunkStatus.PENDING.value
        document.embedding_model = None
        document.indexed_at = None
        await self.session.flush()
        await self.storage.delete(document.storage_key)

        self.audit.record(
            action="document.delete",
            resource_type="document",
            resource_id=str(document_id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={"filename": document.filename, "chunks_removed": removed},
        )
        logger.info("document_deleted", document_id=str(document_id), chunks_removed=removed)

    async def queue_processing(self, document: Document) -> DocumentProcessingJob:
        """Record that extraction is about to be attempted."""
        attempt = await self.jobs.count_attempts(document.id) + 1
        job = DocumentProcessingJob(
            organization_id=self.context.organization_id,
            document_id=document.id,
            status=ProcessingJobStatus.QUEUED.value,
            attempt=attempt,
        )
        self.jobs.add(job)
        await self.session.flush()
        return job

    async def reprocess(
        self, document_id: uuid.UUID, *, correlation_id: str | None = None
    ) -> tuple[Document, DocumentProcessingJob]:
        """Try extraction again — the affordance for a transient failure."""
        document = await self.get_document(document_id)
        await self._require_project(document.project_id, Permission.DOCUMENT_UPLOAD)
        if document.status == DocumentStatus.PROCESSING.value:
            raise ConflictError("This document is already being processed.")

        document.status = DocumentStatus.PENDING.value
        document.error_message = None
        job = await self.queue_processing(document)
        self.audit.record(
            action="document.reprocess",
            resource_type="document",
            resource_id=str(document_id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
            detail={"attempt": job.attempt},
        )
        return document, job

    # ----------------------------------------------------------------- helpers
    async def _require_project(self, project_id: uuid.UUID, permission: Permission) -> None:
        """Check the permission against the project the document belongs to.

        The 404 for a missing project is the same 404 another tenant's
        project produces, because the repository is organisation-scoped and
        simply cannot see it.
        """
        self.context.require(permission)
        project = await self.projects.get(project_id)
        if project is None:
            raise NotFoundError(f"Project {project_id} was not found.")
        member = await self.project_members.get_membership(
            project_id=project_id, user_id=self.context.user_id
        )
        role = ProjectRole(member.role) if member is not None else None
        self.context.require_project(permission, role)
