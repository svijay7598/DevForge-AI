"""Uploaded documents, their extracted pages, and their processing jobs.

Three tables, each earning its place:

``documents``
    One row per logical document in a project. Carries ``organization_id``
    directly rather than only through ``project_id`` — denormalised on
    purpose so the tenant-scoped repository can filter without a join, which
    is what makes isolation cheap enough to never be tempted to skip.

``document_pages``
    The extracted text, one row per page. Separate from the document because
    Phase 4 embeds and cites *pages*, and because a 400-page PDF's text has
    no business being loaded every time someone lists documents.

``document_processing_jobs``
    An audit trail of extraction attempts. Keeping failures as rows rather
    than only as log lines means "why is this document stuck?" is a query a
    support engineer can run.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import (
    ChunkStatus,
    DocumentKind,
    DocumentStatus,
    PaginationFidelity,
    ProcessingJobStatus,
)

if TYPE_CHECKING:
    from app.models.identity import Organization, User
    from app.models.project import Project


#: How long a document may sit short of INDEXED before "still processing"
#: stops being a credible description of it. Extraction and embedding together
#: take seconds, so this is generous by two orders of magnitude on purpose:
#: the point is to never call a live job stalled, not to notice quickly.
INDEXING_STALE_AFTER = timedelta(minutes=15)


def indexing_is_stalled(
    *,
    status: str,
    indexing_status: str,
    updated_at: datetime,
    now: datetime | None = None,
) -> bool:
    """Whether this document will reach the corpus without being asked again.

    A document short of INDEXED is only genuinely in flight while extraction
    is still running *and* it has been touched recently. Anything else is
    stranded: a document that extracted cleanly but was uploaded before
    indexing existed, or one whose task died between BRPOP and completion.
    Both look identical to "pending" in the column, and both will sit there
    for ever, so the distinction has to be drawn somewhere. Here.
    """
    if indexing_status in (ChunkStatus.INDEXED.value, ChunkStatus.FAILED.value):
        return False
    if status not in (DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value):
        return True
    return updated_at <= (now or datetime.now(UTC)) - INDEXING_STALE_AFTER


class Document(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (
        # Re-uploading identical bytes to the same project is a duplicate,
        # not a new document. Scoped to the project so two teams uploading
        # the same industry standard do not collide.
        UniqueConstraint("project_id", "checksum", name="uq_document_project_checksum"),
        Index("ix_document_org_project", "organization_id", "project_id"),
        Index("ix_document_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    #: The uploader's filename, sanitised, kept only for display. It is never
    #: used to build a path — see app/storage/local.py.
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    #: The content type *we determined from the bytes*, not the one the
    #: client declared.
    content_type: Mapped[str] = mapped_column(String(150), nullable=False)
    file_format: Mapped[str] = mapped_column(String(30), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False, default=DocumentKind.OTHER.value)

    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Opaque storage handle. Not a filesystem path the API will ever join.
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)

    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=DocumentStatus.PENDING.value, index=True
    )
    #: Populated only once extraction succeeds; NULL while pending.
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    character_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: How far a page number can be trusted. NULL until extraction has run.
    pagination_fidelity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    #: True when the file parsed but contained no selectable text — a scan.
    #: Distinct from a failure, and the user needs to know the difference.
    has_text_layer: Mapped[bool | None] = mapped_column(nullable=True)

    # ---- retrieval indexing (Phase 4) ----
    #: Whether this document's text has made it into the retrieval corpus.
    #: Tracked separately from ``status`` because the two genuinely differ:
    #: a document can extract perfectly and still fail to embed, and a user
    #: who sees READY while the chat cannot find the document deserves an
    #: explanation rather than a mystery.
    indexing_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ChunkStatus.PENDING.value
    )
    #: How many chunks it contributed. Zero with ``indexing_status=INDEXED``
    #: is a real state: a scan with no text layer indexes to nothing.
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Which embedder produced them, so a model change can be detected
    #: without opening the chunk rows.
    embedding_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: User-facing reason indexing failed, kept apart from ``error_message``
    #: so an indexing problem does not erase the extraction's own report.
    indexing_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: User-facing reason the document is in FAILED state.
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Format-reported title/author. Untrusted uploader-controlled content.
    doc_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    organization: Mapped[Organization] = relationship()
    project: Mapped[Project] = relationship()
    uploaded_by: Mapped[User | None] = relationship()
    pages: Mapped[list[DocumentPage]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentPage.page_number",
    )
    jobs: Mapped[list[DocumentProcessingJob]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentProcessingJob.created_at",
    )

    @property
    def is_ready(self) -> bool:
        return self.status == DocumentStatus.READY.value

    @property
    def fidelity(self) -> PaginationFidelity | None:
        return PaginationFidelity(self.pagination_fidelity) if self.pagination_fidelity else None

    @property
    def indexing_stalled(self) -> bool:
        """Serialised to the API so the UI can offer a way out."""
        return indexing_is_stalled(
            status=self.status,
            indexing_status=self.indexing_status,
            updated_at=self.updated_at,
        )


class DocumentPage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One page of extracted text.

    ``organization_id`` is carried here too. Phase 4 will query pages
    directly to build a retrieval corpus, and a tenant filter that depends on
    remembering to join through ``documents`` is a filter that will
    eventually be forgotten.
    """

    __tablename__ = "document_pages"
    __table_args__ = (
        UniqueConstraint("document_id", "page_number", name="uq_document_page_number"),
        Index("ix_document_page_org", "organization_id", "document_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 1-based. Matches what a reader sees in a viewer.
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    character_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    document: Mapped[Document] = relationship(back_populates="pages")


class DocumentProcessingJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One extraction attempt.

    Rows are kept after success as well as failure, so a document that was
    re-processed has a visible history rather than a single mutable status.
    """

    __tablename__ = "document_processing_jobs"
    __table_args__ = (Index("ix_processing_job_document", "document_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=ProcessingJobStatus.QUEUED.value
    )
    #: The task id the broker assigned, so a stuck job can be traced to a
    #: worker log line.
    task_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    document: Mapped[Document] = relationship(back_populates="jobs")
