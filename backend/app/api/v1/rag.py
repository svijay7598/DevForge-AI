"""Retrieval chat endpoints.

Thin, like the rest of the API layer: validate, delegate, serialise. The one
thing this module decides for itself is *which generator the service gets* —
the service cannot import the LLM layer, so the wiring has to happen here.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import and_, func, not_, select

from app.api.deps import (
    AnswerGeneratorDep,
    AuthContextDep,
    CitationValidatorDep,
    CorrelationIdDep,
    EmbedderDep,
    RetrieverDep,
    SessionDep,
)
from app.core.logging import get_logger
from app.models.document import INDEXING_STALE_AFTER, Document
from app.models.enums import ChunkStatus, DocumentStatus, MessageRole, RagAnswerStatus
from app.models.rag import RagCitation, RagMessage
from app.schemas.rag import (
    AskRequest,
    AskResponse,
    CitationResponse,
    ConversationListResponse,
    ConversationResponse,
    ConversationSummary,
    MessageResponse,
    ProjectIndexStatus,
)
from app.services.rag_service import RagService

logger = get_logger(__name__)

router = APIRouter(prefix="/projects/{project_id}/rag", tags=["rag"])
#: Conversations addressed by their own id, so a client holding one does not
#: need to remember which project it belongs to.
conversation_router = APIRouter(prefix="/rag/conversations", tags=["rag"])

#: Any citation marker, not just ``[1]``: a model that cited only the
#: second passage has still tied its answer to a source.
_CITATION_MARKER = re.compile(r"\[\d{1,3}\]")


def _service(
    session: SessionDep,
    context: AuthContextDep,
    embedder: EmbedderDep,
    generator: AnswerGeneratorDep,
    retriever: RetrieverDep,
    validator: CitationValidatorDep,
) -> RagService:
    return RagService(
        session,
        context,
        embedder=embedder,
        generator=generator,
        retriever=retriever,
        validator=validator,
    )


@router.post("/ask", response_model=AskResponse, summary="Ask a question")
async def ask(
    project_id: uuid.UUID,
    payload: AskRequest,
    session: SessionDep,
    context: AuthContextDep,
    embedder: EmbedderDep,
    generator: AnswerGeneratorDep,
    retriever: RetrieverDep,
    validator: CitationValidatorDep,
    correlation_id: CorrelationIdDep,
) -> AskResponse:
    service = _service(session, context, embedder, generator, retriever, validator)
    result = await service.ask(
        project_id=project_id,
        question=payload.question,
        conversation_id=payload.conversation_id,
        document_ids=payload.document_ids,
        top_k=payload.top_k,
        correlation_id=correlation_id,
    )
    await session.commit()
    # Committed above with expire_on_commit=False, so the instances still
    # hold their values; refreshed anyway because `created_at` is set by the
    # database and would otherwise serialise as whatever Python guessed.
    await session.refresh(result.answer)
    await session.refresh(result.question)

    answer = _message(result.answer, result.citations)
    return AskResponse(
        conversation_id=result.conversation.id,
        question=_message(result.question),
        answer=answer,
        status=result.status,
        # The model cited specific passages only when the citation count is
        # smaller than what was retrieved, or when it matched exactly and the
        # answer text carries markers. The service records which happened by
        # citing everything when nothing was cited, so compare the two.
        grounded=_is_grounded(result.answer.content, len(result.citations)),
        retrieved=result.retrieved,
    )


@router.get(
    "/conversations",
    response_model=ConversationListResponse,
    summary="List conversations",
)
async def list_conversations(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    embedder: EmbedderDep,
    generator: AnswerGeneratorDep,
    retriever: RetrieverDep,
    validator: CitationValidatorDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ConversationListResponse:
    service = _service(session, context, embedder, generator, retriever, validator)
    items, total = await service.list_conversations(
        project_id=project_id, limit=limit, offset=offset
    )
    return ConversationListResponse(
        items=[ConversationSummary.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/status", response_model=ProjectIndexStatus, summary="Index status")
async def index_status(
    project_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    embedder: EmbedderDep,
    generator: AnswerGeneratorDep,
    retriever: RetrieverDep,
    validator: CitationValidatorDep,
) -> ProjectIndexStatus:
    """Whether this project can be asked anything, and with what.

    Exists so the chat page can say "no indexed content yet" instead of
    letting a user type a question into a void and receive a refusal.
    """
    service = _service(session, context, embedder, generator, retriever, validator)
    chunk_count = await service.corpus_size(project_id)

    # Counted in SQL rather than by loading the rows: a project's document
    # count is unbounded and this runs on every chat page load.
    #
    # ``pending`` and ``stalled`` are both "short of INDEXED" and were a single
    # number until it turned out that number was being rendered as a promise.
    # The split is the same rule ``indexing_is_stalled`` applies per document;
    # see its docstring for why the distinction has to exist.
    threshold = datetime.now(UTC) - INDEXING_STALE_AFTER
    unindexed = Document.indexing_status.notin_(
        [ChunkStatus.INDEXED.value, ChunkStatus.FAILED.value]
    )
    in_flight = and_(
        Document.status.in_([DocumentStatus.PENDING.value, DocumentStatus.PROCESSING.value]),
        Document.updated_at > threshold,
    )
    counts = await session.execute(
        select(
            func.count().filter(Document.indexing_status == ChunkStatus.INDEXED.value),
            func.count().filter(and_(unindexed, in_flight)),
            func.count().filter(and_(unindexed, not_(in_flight))),
            func.count().filter(Document.indexing_status == ChunkStatus.FAILED.value),
        )
        .select_from(Document)
        .where(Document.organization_id == context.organization_id)
        .where(Document.project_id == project_id)
        .where(Document.deleted_at.is_(None))
    )
    indexed, pending, stalled, failed = counts.one()
    return ProjectIndexStatus(
        project_id=project_id,
        chunk_count=chunk_count,
        indexed_documents=int(indexed),
        pending_documents=int(pending),
        stalled_documents=int(stalled),
        failed_documents=int(failed),
        embedding_model=embedder.model_id,
        semantic=embedder.carries_semantics,
    )


@conversation_router.get(
    "/{conversation_id}",
    response_model=ConversationResponse,
    summary="Read a conversation",
)
async def get_conversation(
    conversation_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    embedder: EmbedderDep,
    generator: AnswerGeneratorDep,
    retriever: RetrieverDep,
    validator: CitationValidatorDep,
) -> ConversationResponse:
    service = _service(session, context, embedder, generator, retriever, validator)
    conversation = await service.get_conversation(conversation_id)

    response = ConversationResponse.model_validate(conversation)
    response.messages = [
        MessageResponse.model_validate(message) for message in conversation.messages
    ]
    return response


@conversation_router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation",
)
async def delete_conversation(
    conversation_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    embedder: EmbedderDep,
    generator: AnswerGeneratorDep,
    retriever: RetrieverDep,
    validator: CitationValidatorDep,
    correlation_id: CorrelationIdDep,
) -> None:
    service = _service(session, context, embedder, generator, retriever, validator)
    await service.delete_conversation(conversation_id, correlation_id=correlation_id)
    await session.commit()


def _message(message: RagMessage, citations: Sequence[RagCitation] = ()) -> MessageResponse:
    """Serialise a message with its citations supplied explicitly.

    Not ``model_validate(message)``: that reads every field named on the
    schema, including the ``citations`` relationship, and the rows written
    moments ago in this request are not loaded on the instance. Under
    asyncio a lazy load there does not merely cost a query — it raises
    ``MissingGreenlet``, because the implicit IO happens outside the
    greenlet SQLAlchemy needs. Passing the citations in keeps the whole
    response built from what the service already returned.

    The cost of being explicit is that a field added to ``MessageResponse``
    and not added here serialises as its default instead of failing --
    which is how the Phase 5 retrieval fields first shipped as blank.
    ``tests/integration/test_hybrid_retrieval.py`` asserts them over the
    wire for that reason.
    """
    return MessageResponse(
        id=message.id,
        role=MessageRole(message.role),
        content=message.content,
        status=RagAnswerStatus(message.status) if message.status else None,
        model=message.model,
        embedding_model=message.embedding_model,
        latency_ms=message.latency_ms,
        prompt_tokens=message.prompt_tokens,
        completion_tokens=message.completion_tokens,
        error_message=message.error_message,
        retrieval_query=message.retrieval_query,
        retrieval_attempts=message.retrieval_attempts,
        retrieval_strategy=message.retrieval_strategy,
        retrieval_grade_reason=message.retrieval_grade_reason,
        query_class=message.query_class,
        created_at=message.created_at,
        citations=[
            CitationResponse.model_validate(citation)
            for citation in sorted(citations, key=lambda c: c.ordinal)
        ],
    )


def _is_grounded(answer: str, citation_count: int) -> bool:
    """Did the answer tie itself to its evidence?

    Reads the answer text rather than trusting the citation count, because
    the service records every retrieved passage when the model cited none —
    which is deliberately indistinguishable by count alone from a model that
    happened to cite all of them.
    """
    if citation_count == 0:
        return False
    return _CITATION_MARKER.search(answer) is not None
