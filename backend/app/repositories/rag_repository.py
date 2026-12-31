"""Repositories for the retrieval corpus and the conversation record.

Tenant scoping comes from :class:`TenantScopedRepository`; nothing here
re-implements it. What these classes add is the handful of operations that
are easy to get subtly wrong when written inline at a call site — replacing a
document's chunks atomically, and appending a citation with a stable ordinal.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.orm import selectinload

from app.models.rag import (
    DocumentChunk,
    LlmUsage,
    RagCitation,
    RagConversation,
    RagMessage,
)
from app.repositories.base import Repository, TenantScopedRepository


class DocumentChunkRepository(TenantScopedRepository[DocumentChunk]):
    model = DocumentChunk

    async def delete_for_document(self, document_id: uuid.UUID) -> int:
        """Drop a document's chunks.

        Scoped to the organisation even though ``document_id`` is already
        unique: a stray id from another tenant must delete nothing rather
        than silently succeed.
        """
        stmt = (
            delete(DocumentChunk)
            .where(DocumentChunk.organization_id == self.organization_id)
            .where(DocumentChunk.document_id == document_id)
        )
        result = await self.session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)

    async def count_for_project(self, project_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.organization_id == self.organization_id)
            .where(DocumentChunk.project_id == project_id)
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def list_for_document(
        self, document_id: uuid.UUID, *, limit: int = 200
    ) -> Sequence[DocumentChunk]:
        """A document's chunks in document order, for the diagnostics view.

        Goes through :meth:`scoped`, so the organisation predicate sits on
        the same statement as the ordering rather than being applied after
        the fact -- the arrangement ADR-0008 requires, and the reason a
        document id belonging to another tenant returns nothing at all.

        Bounded because this returns full chunk *text*: a thousand-chunk
        document would otherwise hand a browser several megabytes to render
        in one go.
        """
        stmt = (
            self.scoped()
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()


class RagConversationRepository(TenantScopedRepository[RagConversation]):
    model = RagConversation

    async def get_with_messages(self, conversation_id: uuid.UUID) -> RagConversation | None:
        stmt = (
            self.scoped()
            .where(RagConversation.id == conversation_id)
            .options(
                selectinload(RagConversation.messages).selectinload(RagMessage.citations),
                selectinload(RagConversation.created_by),
            )
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_project(
        self,
        *,
        project_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[RagConversation]:
        stmt = (
            self.scoped()
            .where(RagConversation.project_id == project_id)
            .order_by(RagConversation.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def count_for_project(self, project_id: uuid.UUID) -> int:
        inner = self.scoped().where(RagConversation.project_id == project_id).subquery()
        result = await self.session.execute(select(func.count()).select_from(inner))
        return int(result.scalar_one())


class RagMessageRepository(TenantScopedRepository[RagMessage]):
    model = RagMessage

    async def list_for_conversation(self, conversation_id: uuid.UUID) -> Sequence[RagMessage]:
        stmt = (
            self.scoped()
            .where(RagMessage.conversation_id == conversation_id)
            .options(selectinload(RagMessage.citations))
            .order_by(RagMessage.created_at)
        )
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def recent_turns(
        self, conversation_id: uuid.UUID, *, limit: int = 6
    ) -> Sequence[RagMessage]:
        """The tail of the conversation, oldest-first.

        Fetched newest-first so the LIMIT keeps the *latest* turns, then
        reversed for prompt construction. Ordering the whole conversation
        and slicing in Python would read an unbounded history into memory.
        """
        stmt = (
            self.scoped()
            .where(RagMessage.conversation_id == conversation_id)
            .order_by(RagMessage.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(reversed(result.scalars().all()))


class RagCitationRepository(TenantScopedRepository[RagCitation]):
    """Citations are written here and read through their message.

    No list method on purpose: a citation out of the context of the answer
    it supports is not a useful thing to fetch, and `RagMessage.citations`
    is eagerly loaded wherever a conversation is read.
    """

    model = RagCitation


class LlmUsageRepository(Repository[LlmUsage]):
    """Usage records.

    Deliberately *not* tenant-scoped on read. Usage is an operational and
    billing record: a platform operator has to be able to total it across
    organisations, and the write path sets ``organization_id`` from the
    caller's context regardless. Reads that serve a tenant pass the filter
    explicitly.
    """

    model = LlmUsage
