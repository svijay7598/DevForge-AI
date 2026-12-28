"""RAG request and response schemas.

The citation shape is the part worth reading. It carries the document name,
the page range *and* the fidelity of that page range, because a client has
to render "page 4" and "about page 4" differently — and because a page
number presented with more confidence than it deserves is the failure this
whole phase is built to avoid.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    ChunkStatus,
    CitationSupport,
    MessageRole,
    PaginationFidelity,
    RagAnswerStatus,
)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    #: Continue an existing thread, or start a new one when absent.
    conversation_id: uuid.UUID | None = None
    #: Restrict retrieval to specific documents. Narrowing only — it can
    #: never widen past the project the request is addressed to.
    document_ids: list[uuid.UUID] | None = None
    top_k: int | None = Field(default=None, ge=1, le=20)


class CitationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ordinal: int
    document_id: uuid.UUID | None
    document_filename: str
    page_start: int
    page_end: int
    #: How much the page numbers can be trusted. See ADR-0009.
    pagination_fidelity: PaginationFidelity
    snippet: str
    #: Cosine distance: 0 is identical, 2 is opposite. Exposed because a
    #: reviewer checking a citation deserves to see how close the match
    #: actually was rather than inferring it from the ordering.
    distance: float | None = None
    #: Which arms found this passage, e.g. ``"vector,keyword"``. Agreement
    #: between two methods that fail differently is itself evidence, so it is
    #: worth showing rather than collapsing into a single relevance number.
    retrieval_sources: str | None = None
    #: ``supported`` / ``unsupported`` / ``unchecked``, or ``None`` when
    #: nothing looked -- which every citation written before Phase 5b is,
    #: and which is a different statement from "could not tell".
    support: CitationSupport | None = None
    support_detail: str | None = None

    @property
    def page_label(self) -> str:
        if self.page_start == self.page_end:
            return f"p. {self.page_start}"
        return f"pp. {self.page_start}-{self.page_end}"


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: MessageRole
    content: str
    status: RagAnswerStatus | None = None
    model: str | None = None
    embedding_model: str | None = None
    latency_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    error_message: str | None = None
    #: The query retrieval actually ran. Differs from the question when it
    #: was reformulated -- a typo repaired against the project's own
    #: vocabulary, or a question frame stripped.
    retrieval_query: str | None = None
    #: 1 for the ordinary single-pass case; 2 when a reformulated retry ran.
    retrieval_attempts: int = 1
    retrieval_strategy: str | None = None
    #: ``lexical`` when the question asked for exact characters and the
    #: keyword arm was weighted up for it, ``conceptual`` otherwise, and
    #: ``None`` when routing was switched off so no class was ever decided.
    query_class: str | None = None
    #: Why retrieval was judged as it was, in words meant for a person. A
    #: bare "insufficient evidence" gives a user nothing to act on.
    retrieval_grade_reason: str | None = None
    created_at: datetime
    citations: list[CitationResponse] = Field(default_factory=list)


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    created_by_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class ConversationResponse(ConversationSummary):
    messages: list[MessageResponse] = Field(default_factory=list)


class ConversationListResponse(BaseModel):
    items: list[ConversationSummary]
    total: int
    limit: int
    offset: int


class AskResponse(BaseModel):
    """One completed turn.

    ``grounded`` says whether the model cited specific passages or whether
    the citations below are simply everything that was retrieved. The
    distinction is not cosmetic: an answer that cited nothing has not been
    tied to its evidence, and the UI says so rather than presenting the
    passages as if the answer used them.
    """

    conversation_id: uuid.UUID
    question: MessageResponse
    answer: MessageResponse
    status: RagAnswerStatus
    grounded: bool
    retrieved: int


class ProjectIndexStatus(BaseModel):
    """Whether a project can be asked anything yet."""

    project_id: uuid.UUID
    chunk_count: int
    indexed_documents: int
    #: Genuinely in flight: extraction is running and was touched recently.
    #: These really will finish, so promising as much is honest.
    pending_documents: int
    #: Short of INDEXED with nothing working on them. Counted apart from
    #: ``pending_documents`` because telling someone their documents are
    #: "still processing" when no job exists is a promise that never lands.
    stalled_documents: int
    failed_documents: int
    embedding_model: str
    #: False for the offline lexical backend, which matches words rather
    #: than meaning. Surfaced because it changes what answers are possible,
    #: and a user comparing results between environments deserves to know.
    semantic: bool

    @property
    def ready(self) -> bool:
        return self.chunk_count > 0


class DocumentIndexSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    document_id: uuid.UUID
    indexing_status: ChunkStatus
    chunk_count: int
    embedding_model: str | None = None
    indexed_at: datetime | None = None
    indexing_error: str | None = None
