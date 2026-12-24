"""Document request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    ChunkStatus,
    DocumentKind,
    DocumentStatus,
    PaginationFidelity,
    ProcessingJobStatus,
)


class DocumentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    filename: str
    content_type: str
    kind: DocumentKind
    status: DocumentStatus
    #: Extraction and indexing are separate journeys and a document can sit
    #: READY while the chat cannot see it at all. The UI could not tell the
    #: difference until this was exposed.
    indexing_status: ChunkStatus
    #: True when nothing is going to move this document on its own. The one
    #: signal the retry affordance is allowed to key on.
    indexing_stalled: bool
    size_bytes: int
    page_count: int | None = None
    pagination_fidelity: PaginationFidelity | None = None
    has_text_layer: bool | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class ProcessingJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: ProcessingJobStatus
    attempt: int
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime


class DocumentResponse(DocumentSummary):
    organization_id: uuid.UUID
    checksum: str
    character_count: int | None = None
    uploaded_by_id: uuid.UUID | None = None
    processed_at: datetime | None = None
    #: Format-reported title/author. Untrusted uploader-controlled content:
    #: render it as data, never interpret it.
    doc_metadata: dict[str, str] = Field(default_factory=dict)
    jobs: list[ProcessingJobResponse] = Field(default_factory=list)


class DocumentPageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page_number: int
    text: str
    character_count: int


class DocumentPagesResponse(BaseModel):
    """Pages, with the fidelity of their numbering stated alongside.

    The fidelity travels with the pages deliberately. A client rendering a
    citation needs to know whether "page 3" is what a reader would see in a
    viewer or an approximation from author page breaks.
    """

    document_id: uuid.UUID
    pagination_fidelity: PaginationFidelity | None
    total_pages: int
    items: list[DocumentPageResponse]
    limit: int
    offset: int


class DocumentListResponse(BaseModel):
    items: list[DocumentSummary]
    total: int
    limit: int
    offset: int


class DocumentUpdate(BaseModel):
    """Only the classification is editable.

    Filename, checksum, size and extracted content all describe the bytes
    that were uploaded; changing them would make the record a lie.
    """

    kind: DocumentKind | None = None


class DocumentStats(BaseModel):
    total_documents: int
    pending: int
    processing: int
    ready: int
    failed: int


class DocumentStatusEvent(BaseModel):
    """One server-sent event on the document status stream.

    Carries the fidelity alongside the page count deliberately. A client
    patching a row from this event would otherwise end up with a page count
    and no fidelity, and render a PDF's three real pages as "3 sections" —
    understating what the system actually knows.
    """

    document_id: uuid.UUID
    status: DocumentStatus
    page_count: int | None = None
    pagination_fidelity: PaginationFidelity | None = None
    has_text_layer: bool | None = None
    error_message: str | None = None
