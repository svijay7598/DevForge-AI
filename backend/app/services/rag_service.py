"""Retrieval-augmented question answering.

The split in this module is the one the import contracts demand and, as it
turns out, the one the design wanted anyway. Everything that decides *who
may ask*, *what may be retrieved* and *what gets written down* lives here.
Everything that talks to a model lives behind
:class:`~app.schemas.generation.AnswerGenerator`, is injected from the API
layer, and is replaced by a three-line fake in tests — so the authorisation,
isolation and citation logic is all exercised with no credentials, no
network and no model.

Three outcomes are first-class, not error cases:

* **answered** — passages were found and the model used them.
* **insufficient evidence** — either nothing was retrieved above the
  distance threshold, or the model said the passages do not answer the
  question. Both are recorded as answers with that status, because "I do not
  know" is a correct response to many questions about a specification and
  must not look like a malfunction.
* **failed** — the provider could not be reached. The turn is still written
  down; a conversation that silently loses a question is worse than one that
  shows a failure.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import NotFoundError, ValidationError
from app.core.logging import get_logger
from app.models.enums import (
    LlmCallStatus,
    MessageRole,
    Permission,
    ProjectRole,
    RagAnswerStatus,
    TaskRole,
)
from app.models.project import Project
from app.models.rag import LlmUsage, RagCitation, RagConversation, RagMessage
from app.rag.embeddings.base import Embedder, EmbeddingError
from app.rag.retrieval.base import RetrievalOutcome, Retriever
from app.repositories.audit_repository import AuditRepository
from app.repositories.project_repository import (
    ProjectMemberRepository,
    ProjectRepository,
    ProjectSettingsRepository,
)
from app.repositories.rag_repository import (
    LlmUsageRepository,
    RagCitationRepository,
    RagConversationRepository,
    RagMessageRepository,
)
from app.schemas.generation import (
    AnswerGenerator,
    CitationValidator,
    GeneratedAnswer,
    Passage,
    SupportVerdict,
    Turn,
)
from app.services.authorization import AuthContext
from app.vectorstore.pgvector import (
    EmbeddingSpaceMismatchError,
    PgVectorStore,
    RetrievedChunk,
)

logger = get_logger(__name__)

#: Longest question accepted. Not a safety control — the prompt's containment
#: is what guards injection — but a question longer than this is pasted
#: document text, and the right answer to "answer this whole document" is to
#: upload it.
MAX_QUESTION_CHARS = 2000

#: What the user is told when retrieval found nothing close enough. Phrased
#: to distinguish "your documents do not cover this" from "something broke",
#: because users act very differently on the two.
NO_EVIDENCE_MESSAGE = (
    "Nothing in this project's documents is close enough to that question to "
    "answer it. Try rephrasing, or upload the document that covers it."
)


@dataclass(frozen=True, slots=True)
class AnswerResult:
    """A completed turn: the question, the answer, and what it cited."""

    conversation: RagConversation
    question: RagMessage
    answer: RagMessage
    citations: list[RagCitation]
    retrieved: int

    @property
    def status(self) -> RagAnswerStatus:
        # An assistant message always carries a status; the column is
        # nullable only because a *user* message has none to carry.
        return RagAnswerStatus(self.answer.status or RagAnswerStatus.FAILED.value)


class RagService:
    def __init__(
        self,
        session: AsyncSession,
        context: AuthContext,
        *,
        embedder: Embedder,
        generator: AnswerGenerator,
        retriever: Retriever,
        validator: CitationValidator | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self.embedder = embedder
        self.generator = generator
        #: Injected for the same reason as ``generator``: the service decides
        #: who may ask and what gets written down, never how passages are
        #: found. It is also what keeps the optional LLM reranker out of this
        #: module's import graph.
        self.retriever = retriever
        #: Optional for the same reason the reranker is: a deployment that
        #: turns citation checking off must still answer questions, and the
        #: service must not care which implementation does the checking.
        self.validator = validator
        self.settings = settings or get_settings()

        self.conversations = RagConversationRepository(session, context.organization_id)
        self.messages = RagMessageRepository(session, context.organization_id)
        self.citations = RagCitationRepository(session, context.organization_id)
        self.usage = LlmUsageRepository(session)
        self.projects = ProjectRepository(session, context.organization_id)
        self.project_members = ProjectMemberRepository(session)
        self.project_settings = ProjectSettingsRepository(session)
        self.audit = AuditRepository(session)
        self.vectors = PgVectorStore(session, context.organization_id, settings=self.settings)

    # ------------------------------------------------------------ conversations

    async def list_conversations(
        self, *, project_id: uuid.UUID, limit: int = 50, offset: int = 0
    ) -> tuple[Sequence[RagConversation], int]:
        await self._require_project(project_id, Permission.RAG_READ)
        items = await self.conversations.list_for_project(
            project_id=project_id, limit=limit, offset=offset
        )
        total = await self.conversations.count_for_project(project_id)
        return items, total

    async def get_conversation(self, conversation_id: uuid.UUID) -> RagConversation:
        conversation = await self.conversations.get_with_messages(conversation_id)
        if conversation is None:
            raise NotFoundError(f"Conversation {conversation_id} was not found.")
        await self._require_project(conversation.project_id, Permission.RAG_READ)
        return conversation

    async def delete_conversation(
        self, conversation_id: uuid.UUID, *, correlation_id: str | None = None
    ) -> None:
        conversation = await self.conversations.get(conversation_id)
        if conversation is None:
            raise NotFoundError(f"Conversation {conversation_id} was not found.")
        # Deleting a conversation is a RAG_QUERY-level act, not a read: it
        # destroys a record someone else in the project may be relying on.
        await self._require_project(conversation.project_id, Permission.RAG_QUERY)

        conversation.deleted_at = datetime.now(UTC)
        await self.session.flush()
        self.audit.record(
            action="rag.conversation.delete",
            resource_type="rag_conversation",
            resource_id=str(conversation_id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=correlation_id,
        )

    # -------------------------------------------------------------------- ask

    async def ask(
        self,
        *,
        project_id: uuid.UUID,
        question: str,
        conversation_id: uuid.UUID | None = None,
        document_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
        correlation_id: str | None = None,
    ) -> AnswerResult:
        """Ask one question and record the whole turn."""
        await self._require_project(project_id, Permission.RAG_QUERY)
        question = self._clean_question(question)

        conversation = await self._conversation_for(
            project_id=project_id, conversation_id=conversation_id, question=question
        )
        asked = self._add_message(
            conversation, role=MessageRole.USER, content=question, status=None
        )
        await self.session.flush()

        outcome = await self._retrieve(
            project_id=project_id,
            question=question,
            document_ids=document_ids,
            top_k=top_k,
        )
        retrieved = outcome.chunks

        if not outcome.answerable:
            answer_row = self._add_message(
                conversation,
                role=MessageRole.ASSISTANT,
                content=NO_EVIDENCE_MESSAGE,
                status=RagAnswerStatus.INSUFFICIENT_EVIDENCE,
            )
            answer_row.embedding_model = self.embedder.model_id
            self._record_retrieval(answer_row, outcome)
            await self.session.flush()
            # No model call was made, so there is no usage to record. An
            # llm_usage row with zero tokens would be a lie about a call
            # that never happened.
            logger.info(
                "rag_no_evidence",
                project_id=str(project_id),
                conversation_id=str(conversation.id),
                grade=outcome.grade.value,
                attempts=outcome.attempts,
                reformulated=outcome.reformulated,
            )
            return AnswerResult(conversation, asked, answer_row, [], 0)

        passages = [
            Passage(
                ordinal=index,
                text=chunk.text,
                document_filename=chunk.document_filename,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                pagination_fidelity=chunk.pagination_fidelity,
            )
            for index, chunk in enumerate(retrieved, start=1)
        ]
        history = await self._history(conversation.id, exclude=asked.id)
        preferences = await self._preferences(project_id)

        generated = await self.generator.generate(
            question=question,
            passages=passages,
            history=history,
            project_preferences=preferences,
        )

        answer_row = self._add_message(
            conversation,
            role=MessageRole.ASSISTANT,
            content=generated.text,
            status=generated.status,
        )
        answer_row.model = generated.actual_model
        answer_row.embedding_model = self.embedder.model_id
        answer_row.latency_ms = generated.latency_ms
        answer_row.prompt_tokens = generated.prompt_tokens
        answer_row.completion_tokens = generated.completion_tokens
        answer_row.error_message = generated.error_message
        self._record_retrieval(answer_row, outcome)
        await self.session.flush()

        verdicts = await self._validate(generated, passages)
        citations = self._record_citations(answer_row, generated, retrieved, question, verdicts)
        self._record_usage(project_id=project_id, conversation=conversation, generated=generated)
        await self.session.flush()

        logger.info(
            "rag_answered",
            project_id=str(project_id),
            conversation_id=str(conversation.id),
            status=generated.status.value,
            retrieved=len(retrieved),
            cited=len(citations),
            grade=outcome.grade.value,
            attempts=outcome.attempts,
            strategy=outcome.strategy,
            provider=generated.actual_provider,
            fallback_reason=generated.fallback_reason,
        )
        return AnswerResult(conversation, asked, answer_row, citations, len(retrieved))

    # -------------------------------------------------------------- retrieval

    async def corpus_size(self, project_id: uuid.UUID) -> int:
        await self._require_project(project_id, Permission.RAG_READ)
        return await self.vectors.count(project_id)

    async def _retrieve(
        self,
        *,
        project_id: uuid.UUID,
        question: str,
        document_ids: Sequence[uuid.UUID] | None,
        top_k: int | None,
    ) -> RetrievalOutcome:
        """Hand the question to the retriever and translate its failures.

        The two errors turned into ``ValidationError`` here are both
        configuration problems wearing a runtime disguise -- a deployment
        pointed at a model it cannot load, or a corpus embedded by a
        different model than the query uses. A 500 would say "we broke";
        a 4xx with the message says what to change.
        """
        try:
            return await self.retriever.retrieve(
                project_id=project_id,
                question=question,
                document_ids=document_ids,
                top_k=top_k,
            )
        except EmbeddingError as exc:
            raise ValidationError(str(exc)) from exc
        except EmbeddingSpaceMismatchError as exc:
            raise ValidationError(str(exc)) from exc

    # ---------------------------------------------------------------- writing

    def _record_retrieval(self, message: RagMessage, outcome: RetrievalOutcome) -> None:
        """Write down how the passages were found.

        Recorded on every turn, answered or refused. A refusal is exactly
        when a user most wants to know what was searched for -- Phase 4's
        bare "insufficient evidence" gave them nothing to act on.
        """
        message.retrieval_query = outcome.query
        message.retrieval_attempts = outcome.attempts
        message.retrieval_strategy = outcome.strategy
        message.retrieval_grade_reason = outcome.reason
        message.query_class = outcome.query_class

    async def _validate(
        self, generated: GeneratedAnswer, passages: list[Passage]
    ) -> dict[int, SupportVerdict]:
        """Judge the answer's claims against the passages they cite.

        Never allowed to break the turn. A citation check is a quality
        improvement, and losing an answer the model already produced -- and
        that the user is waiting for -- because the check failed would be a
        far worse outcome than not checking.
        """
        if self.validator is None or not generated.cited_ordinals:
            return {}
        try:
            return await self.validator.validate(
                answer=generated.text,
                passages=passages,
                cited_ordinals=generated.cited_ordinals,
            )
        except Exception as exc:  # noqa: BLE001 - deliberate: see docstring
            logger.warning("citation_validation_error", error=str(exc))
            return {}

    def _record_citations(
        self,
        message: RagMessage,
        generated: GeneratedAnswer,
        retrieved: Sequence[RetrievedChunk],
        question: str,
        verdicts: dict[int, SupportVerdict] | None = None,
    ) -> list[RagCitation]:
        """Persist what the answer was built from.

        If the model cited specific passages, those are the citations. If it
        cited none, every retrieved passage is recorded instead — not as a
        claim that the answer used them, but so the reader can check the
        answer against the same evidence the model saw. The API exposes
        which of the two happened; pretending an uncited answer was grounded
        would be the dishonest option.
        """
        if generated.status is RagAnswerStatus.FAILED:
            return []

        ordinals = generated.cited_ordinals or tuple(range(1, len(retrieved) + 1))
        checked = verdicts or {}
        rows: list[RagCitation] = []
        for position, ordinal in enumerate(ordinals, start=1):
            chunk = retrieved[ordinal - 1]
            verdict = checked.get(ordinal)
            row = RagCitation(
                organization_id=self.context.organization_id,
                message_id=message.id,
                ordinal=position,
                chunk_id=chunk.chunk_id,
                document_id=chunk.document_id,
                # Denormalised on purpose: an answer given today must still
                # say what it cited after the document is deleted.
                document_filename=chunk.document_filename,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                pagination_fidelity=chunk.pagination_fidelity,
                snippet=_snippet(chunk.text, question),
                # None for a lexical-only hit. See RagCitation.distance.
                distance=chunk.distance,
                retrieval_sources=",".join(chunk.sources) or None,
                # Left NULL when nothing looked. That is not the same as
                # having looked and been unable to tell, and the UI says so.
                support=verdict.support.value if verdict else None,
                support_detail=verdict.detail if verdict else None,
            )
            self.citations.add(row)
            rows.append(row)
        return rows

    def _record_usage(
        self,
        *,
        project_id: uuid.UUID,
        conversation: RagConversation,
        generated: GeneratedAnswer,
    ) -> LlmUsage:
        """One row per model call, successful or not.

        Cost is left NULL. Prices are resolved from the model registry in
        Phase 10, and a zero here would read as "this call was free" rather
        than "we have not priced it yet".
        """
        usage = LlmUsage(
            organization_id=self.context.organization_id,
            project_id=project_id,
            user_id=self.context.user_id,
            task_role=TaskRole.RAG_ANSWER.value,
            requested_provider=generated.requested_provider,
            requested_model=generated.requested_model,
            actual_provider=generated.actual_provider,
            actual_model=generated.actual_model,
            fallback_reason=generated.fallback_reason,
            status=(
                LlmCallStatus.FAILED.value
                if generated.status is RagAnswerStatus.FAILED
                else LlmCallStatus.SUCCEEDED.value
            ),
            error_type=generated.error_type,
            prompt_tokens=generated.prompt_tokens,
            completion_tokens=generated.completion_tokens,
            total_tokens=generated.total_tokens,
            latency_ms=generated.latency_ms,
            detail={**generated.detail, "conversation_id": str(conversation.id)},
        )
        self.usage.add(usage)
        return usage

    def _add_message(
        self,
        conversation: RagConversation,
        *,
        role: MessageRole,
        content: str,
        status: RagAnswerStatus | None,
    ) -> RagMessage:
        message = RagMessage(
            organization_id=self.context.organization_id,
            conversation_id=conversation.id,
            role=role.value,
            content=content,
            status=status.value if status is not None else None,
        )
        self.messages.add(message)
        return message

    async def _conversation_for(
        self,
        *,
        project_id: uuid.UUID,
        conversation_id: uuid.UUID | None,
        question: str,
    ) -> RagConversation:
        if conversation_id is None:
            conversation = RagConversation(
                organization_id=self.context.organization_id,
                project_id=project_id,
                title=_title_from(question),
                created_by_id=self.context.user_id,
            )
            self.conversations.add(conversation)
            await self.session.flush()
            return conversation

        existing = await self.conversations.get(conversation_id)
        if existing is None:
            raise NotFoundError(f"Conversation {conversation_id} was not found.")
        if existing.project_id != project_id:
            # Not merely a mismatch to tolerate: continuing another project's
            # conversation would mix two projects' evidence in one thread.
            raise ValidationError("That conversation belongs to a different project.")
        return existing

    async def _history(self, conversation_id: uuid.UUID, *, exclude: uuid.UUID) -> list[Turn]:
        turns = await self.messages.recent_turns(
            conversation_id, limit=self.settings.rag_history_turns
        )
        return [
            Turn(role=MessageRole(turn.role), content=turn.content)
            for turn in turns
            if turn.id != exclude and turn.content
        ]

    # ------------------------------------------------------------------ guards

    async def _require_project(self, project_id: uuid.UUID, permission: Permission) -> Project:
        """Organisation permission, then the project-level narrowing.

        Identical in shape to ``DocumentService._require_project``; kept
        separate rather than shared because the two will diverge when
        project-level RAG policy arrives, and a premature abstraction here
        would be an abstraction over a coincidence.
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
        return project

    async def _preferences(self, project_id: uuid.UUID) -> dict[str, object]:
        """The project's LLM preferences, or an empty mapping.

        Loaded separately from the project rather than through a relationship
        because a project created before Phase 2's settings row existed, or
        one whose settings were never written, must behave as "no opt-in"
        rather than raise.
        """
        settings = await self.project_settings.get_for_project(project_id)
        return dict(settings.llm_preferences) if settings is not None else {}

    def _clean_question(self, question: str) -> str:
        cleaned = question.strip()
        if not cleaned:
            raise ValidationError("A question is required.")
        if len(cleaned) > MAX_QUESTION_CHARS:
            raise ValidationError(f"Questions are limited to {MAX_QUESTION_CHARS} characters.")
        return cleaned


def _title_from(question: str, *, limit: int = 80) -> str:
    """Derive a conversation title.

    Not model-generated. A title is not worth an LLM call, and a truncated
    question is more useful than a confidently wrong summary.
    """
    collapsed = " ".join(question.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "\u2026"


#: Words too common to locate anything.
_SNIPPET_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "be",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "in",
        "is",
        "it",
        "long",
        "many",
        "much",
        "of",
        "on",
        "or",
        "the",
        "to",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
    }
)
_SNIPPET_WORD = re.compile(r"[a-z0-9-]+")


def _snippet(text: str, question: str, *, limit: int = 400) -> str:
    """A window of the chunk centred on what the question asked about.

    Taking the first 400 characters of a 1200-character chunk is the
    obvious implementation and the wrong one: the sentence that answers the
    question is usually in the middle, so the snippet shown next to the
    citation would routinely fail to contain the thing being cited — and a
    citation a reader cannot verify at a glance is barely a citation.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed

    centre = _first_match(collapsed, question)
    if centre is None:
        return collapsed[: limit - 1].rstrip() + "\u2026"

    start = max(0, centre - limit // 3)
    end = min(len(collapsed), start + limit)
    start = max(0, end - limit)

    # Snap to word boundaries so the window never opens or closes mid-word.
    if start > 0:
        space = collapsed.find(" ", start)
        start = space + 1 if space != -1 else start
    if end < len(collapsed):
        space = collapsed.rfind(" ", start, end)
        end = space if space != -1 else end

    window = collapsed[start:end].strip()
    prefix = "\u2026" if start > 0 else ""
    suffix = "\u2026" if end < len(collapsed) else ""
    return f"{prefix}{window}{suffix}"


def _first_match(haystack: str, question: str) -> int | None:
    """Where in the chunk a question term first appears."""
    lowered = haystack.lower()
    terms = [
        word
        for word in _SNIPPET_WORD.findall(question.lower())
        if word not in _SNIPPET_STOP_WORDS and len(word) > 2
    ]
    positions = [lowered.find(term) for term in terms]
    found = [position for position in positions if position != -1]
    return min(found) if found else None
