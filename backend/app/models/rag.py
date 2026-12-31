"""Retrieval tables: chunks, conversations, citations, and LLM usage.

``document_chunks``
    The retrieval corpus. One row per embedded span, carrying both the
    vector and the provenance needed to cite it — which document, which
    pages, and how much those page numbers can be trusted.

``rag_conversations`` / ``rag_messages`` / ``rag_citations``
    A question, its answer, and exactly what that answer was built from.
    Citations are stored **denormalised**: the document title and page
    numbers are copied, not joined. An answer given in March must still say
    what it cited even if the document was deleted in April, and a
    foreign-key join would turn that history into nulls.

``llm_usage``
    Every model call, successful or not. A rate-limited request that burned
    800 prompt tokens still cost quota and still has to appear in the
    numbers.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import LlmCallStatus, MessageRole, RagAnswerStatus

if TYPE_CHECKING:
    from app.models.document import Document
    from app.models.identity import User

#: The one place the vector width is written down.
#:
#: SQLAlchemy builds the column at import time, so this cannot come from
#: settings. ``assert_embedding_dimension`` reconciles the two at startup and
#: refuses to run on a mismatch — two different vector spaces sharing one
#: index would make every distance silently meaningless.
EMBEDDING_DIMENSIONS = 768


class DocumentChunk(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_chunk_document_index"),
        # The tenant pre-filter. Retrieval always constrains organisation and
        # project *in the WHERE clause*, so this is the index that makes the
        # constrained scan cheap.
        Index("ix_chunk_org_project", "organization_id", "project_id"),
        Index("ix_chunk_document", "document_id"),
        # The approximate-nearest-neighbour index. It is declared here as
        # well as written by hand in migration 0004 — not duplication for its
        # own sake: the migration-drift check in CI compares the live schema
        # against *this* metadata, so an index the model does not know about
        # would be proposed for deletion on every autogenerate run.
        #
        # vector_cosine_ops because every embedder here L2-normalises; the
        # operator class has to match the `<=>` the query emits or the
        # planner silently falls back to a sequential scan.
        Index(
            "ix_chunk_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        # Phase 5's lexical arms. Declared here for the same reason as the
        # HNSW index above: the drift check reads this metadata, so an index
        # only the migration knows about would be proposed for deletion on
        # every autogenerate run.
        Index("ix_chunk_text_search", "text_search", postgresql_using="gin"),
        Index(
            "ix_chunk_text_trgm",
            "text",
            postgresql_using="gin",
            postgresql_ops={"text": "gin_trgm_ops"},
        ),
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
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )

    #: Position within the document, 0-based.
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    #: Lexical index of ``text``, maintained by Postgres rather than by the
    #: ingestion path. A generated column means the corpus that already
    #: exists becomes keyword-searchable the moment the migration runs, with
    #: no backfill and no re-embedding -- and it can never drift out of step
    #: with ``text``, which a trigger or an application-side write could.
    text_search: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', text)", persisted=True),
        nullable=False,
    )
    character_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    #: 1-based page range this chunk covers. Equal when it sits on one page.
    page_start: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    #: Copied from the document at ingestion. A citation renders differently
    #: for 'exact' than for 'approximate'; see docs/adr/0009.
    pagination_fidelity: Mapped[str] = mapped_column(String(20), nullable=False)

    embedding: Mapped[Any] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)
    #: Which embedder produced the vector. Checked at query time: searching a
    #: corpus built by one model with a query embedded by another produces
    #: distances that are arithmetically valid and completely meaningless.
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    #: SHA-256 of the chunk text, so a re-ingest can tell what actually
    #: changed instead of re-embedding an identical corpus.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    document: Mapped[Document] = relationship()


class RagConversation(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "rag_conversations"
    __table_args__ = (Index("ix_conversation_org_project", "organization_id", "project_id"),)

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
    )
    #: Derived from the first question. Not model-generated — a title is not
    #: worth an LLM call, and a wrong one is worse than a truncated one.
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    created_by: Mapped[User | None] = relationship()
    messages: Mapped[list[RagMessage]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="RagMessage.created_at",
    )


class RagMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "rag_messages"
    __table_args__ = (Index("ix_message_conversation", "conversation_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("rag_conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False, default=MessageRole.USER.value)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    #: Only meaningful on an assistant message.
    status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    #: The embedder the retrieval ran against, recorded so an answer produced
    #: with a lexical stand-in is never mistaken for a semantic one.
    embedding_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ---- retrieval provenance (Phase 5) ----
    #: The query retrieval actually ran, which is not always the one the user
    #: typed. Recorded so a surprising answer can be explained rather than
    #: argued about: "sytem requirements" being repaired to "system
    #: requirements" changes the result and the user is entitled to see it.
    retrieval_query: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: How many retrieval attempts the loop spent. 1 is the ordinary case.
    retrieval_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    #: Which path produced the candidates, e.g. ``hybrid-rrf`` or ``vector``.
    retrieval_strategy: Mapped[str | None] = mapped_column(String(40), nullable=True)
    #: Why retrieval was judged insufficient, when it was. Null on success.
    retrieval_grade_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: How the question was classified for routing: ``lexical`` when it
    #: asked for exact characters, ``conceptual`` otherwise. NULL means
    #: routing was off, so no class was ever decided -- which is not the
    #: same as having decided "conceptual".
    query_class: Mapped[str | None] = mapped_column(String(20), nullable=True)

    conversation: Mapped[RagConversation] = relationship(back_populates="messages")
    citations: Mapped[list[RagCitation]] = relationship(
        back_populates="message",
        cascade="all, delete-orphan",
        order_by="RagCitation.ordinal",
    )

    @property
    def answer_status(self) -> RagAnswerStatus | None:
        return RagAnswerStatus(self.status) if self.status else None


class RagCitation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """What one answer actually drew on.

    Document title and page numbers are copied rather than joined. An answer
    is a historical record: deleting the source document must not turn its
    citations into blanks, which is exactly what a join would do.
    """

    __tablename__ = "rag_citations"
    __table_args__ = (
        UniqueConstraint("message_id", "ordinal", name="uq_citation_message_ordinal"),
        Index("ix_citation_message", "message_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("rag_messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    #: Where it appears in the answer, 1-based, matching the [1] markers.
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)

    #: Nullable on purpose — SET NULL rather than CASCADE, so deleting a
    #: document leaves the citation readable instead of erasing the answer's
    #: evidence.
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("document_chunks.id", ondelete="SET NULL"), nullable=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    document_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    pagination_fidelity: Mapped[str] = mapped_column(String(20), nullable=False)
    #: The text the answer was grounded in, so a reader can check the claim
    #: without opening the source.
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    #: Cosine distance: 0 identical, 2 opposite. Stored as returned, not as a
    #: rescaled "relevance %" that would imply more precision than exists.
    #:
    #: Nullable since Phase 5. A chunk found only by the keyword or fuzzy arm
    #: has no cosine distance, and defaulting it to 0.0 would render in the
    #: UI as a perfect match -- the most flattering possible lie about a
    #: result that never went near the vector space. The API and the client
    #: already modelled this as nullable; only the column disagreed.
    distance: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: Which arms found this chunk, e.g. ``vector`` or ``vector,keyword``.
    #: Agreement between arms is itself evidence, so it is worth showing.
    retrieval_sources: Mapped[str | None] = mapped_column(String(60), nullable=True)
    #: Whether the passage actually supports the sentence citing it:
    #: ``supported``, ``unsupported`` or ``unchecked``.
    #:
    #: Nullable, and NULL is not the same as ``unchecked``. Every citation
    #: written before this column existed has no verdict because nothing
    #: looked, which is a different statement from "we looked and could not
    #: tell" -- and the UI renders them differently.
    support: Mapped[str | None] = mapped_column(String(20), nullable=True)
    #: Why, in words, when the verdict is anything but supported.
    support_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    message: Mapped[RagMessage] = relationship(back_populates="citations")


class LlmUsage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One model invocation.

    Written for failures as well as successes: a 429 after the prompt was
    sent still consumed quota, and a usage table that only counts successes
    understates spend exactly when someone is investigating a spike.
    """

    __tablename__ = "llm_usage"
    __table_args__ = (
        Index("ix_usage_org_created", "organization_id", "created_at"),
        Index("ix_usage_project", "project_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    task_role: Mapped[str] = mapped_column(String(40), nullable=False)
    #: What the router asked for, and what actually served it. They differ
    #: whenever a fallback fired, and the difference is the whole point of
    #: recording both.
    requested_provider: Mapped[str] = mapped_column(String(60), nullable=False)
    requested_model: Mapped[str] = mapped_column(String(120), nullable=False)
    actual_provider: Mapped[str] = mapped_column(String(60), nullable=False)
    actual_model: Mapped[str] = mapped_column(String(120), nullable=False)
    fallback_reason: Mapped[str | None] = mapped_column(String(60), nullable=True)

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=LlmCallStatus.SUCCEEDED.value
    )
    error_type: Mapped[str | None] = mapped_column(String(80), nullable=True)

    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    #: NUMERIC, not float: money. Null when pricing for the model is unknown,
    #: which is honest — a zero would read as "this call was free".
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    #: Which price list produced ``cost_usd``, so a later price change never
    #: silently rewrites history.
    pricing_version: Mapped[str | None] = mapped_column(String(40), nullable=True)

    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
