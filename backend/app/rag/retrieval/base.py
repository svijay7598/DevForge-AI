"""Types and protocols for the retrieval pipeline.

Phase 4 retrieved in one shot: embed, search, threshold, answer or refuse.
There was no way for the system to notice that it had retrieved badly, and
no second attempt if it had. Phase 5a adds the two missing steps -- *grade
what came back* and *try again with a better query* -- and a way to say
afterwards what it did.

Everything here is a protocol so the service layer can depend on retrieval
without importing any implementation. That is the same arrangement
``AnswerGenerator`` already uses, and it is what keeps import contract C3
("services stay free of AI concerns") true while an opt-in LLM reranker
exists inside this package.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from app.vectorstore.pgvector import RetrievedChunk


class RetrievalGrade(StrEnum):
    """How much the retrieved set is worth answering from."""

    #: Enough to answer. The ordinary outcome.
    SUFFICIENT = "sufficient"
    #: Something came back, but weakly. Worth one reformulated retry before
    #: committing to it -- not worth refusing over, because a weak match is
    #: still often the right one.
    WEAK = "weak"
    #: Nothing worth citing. Refusing is the honest answer.
    INSUFFICIENT = "insufficient"


@dataclass(frozen=True, slots=True)
class GradedRetrieval:
    """A grade and the reason for it.

    The reason is written for a person to read in the UI, not for code to
    branch on. "Insufficient evidence" with no explanation is the complaint
    Phase 4 left behind.
    """

    grade: RetrievalGrade
    reason: str


@dataclass(frozen=True, slots=True)
class RetrievalOutcome:
    """Everything one question's retrieval produced, including how.

    Carries the provenance the chat UI renders: which query actually ran,
    how many attempts it took, and which arms found each chunk. An answer
    that surprises its reader should be explainable without a log dive.
    """

    chunks: list[RetrievedChunk]
    grade: RetrievalGrade
    reason: str
    #: The query retrieval ran, which is not always the one the user typed.
    query: str
    #: What the user typed, when it differs from :attr:`query`.
    original_query: str | None = None
    attempts: int = 1
    #: ``hybrid-rrf``, ``vector``, or ``hybrid-rrf+llm`` when reranked, with
    #: ``+lexical`` appended when routing weighted an arm.
    strategy: str = "vector"
    #: How the question was classified, when routing ran. ``None`` means
    #: routing was disabled, so no class was ever decided -- which is not
    #: the same as having decided "conceptual".
    query_class: str | None = None

    @property
    def reformulated(self) -> bool:
        return self.original_query is not None and self.original_query != self.query

    @property
    def answerable(self) -> bool:
        """Whether there is anything worth asking a model about.

        ``WEAK`` counts. A weak match that the generator then refuses to use
        is a better outcome than a refusal that never showed the user the
        passage at all.
        """
        return bool(self.chunks) and self.grade is not RetrievalGrade.INSUFFICIENT


@dataclass(slots=True)
class FusedCandidate:
    """One chunk and its position in each arm that found it."""

    chunk: RetrievedChunk
    #: Arm name -> 1-based rank within that arm's own result list.
    ranks: dict[str, int] = field(default_factory=dict)
    fused_score: float = 0.0

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(sorted(self.ranks))


@dataclass(frozen=True, slots=True)
class ArmHit:
    """One chunk as a single arm ranked it, before anything was fused."""

    #: 1-based position within this arm's own result list.
    rank: int
    chunk: RetrievedChunk


@dataclass(frozen=True, slots=True)
class FusedHit:
    """One chunk after fusion, with the arithmetic that put it there."""

    rank: int
    chunk: RetrievedChunk
    fused_score: float
    #: Arm name -> that arm's 1-based rank. An arm missing from this map did
    #: not return the chunk at all, which is different from ranking it last.
    ranks: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class RetrievalTrace:
    """What one pass through the arms actually did.

    One pass, not one question: a reformulated retry is a second pass and
    gets its own trace, because the whole point of looking is to see what
    the rewrite changed.
    """

    query: str
    #: Arm name -> its ranked hits. An arm that abstained is present with an
    #: empty list; an arm that never ran is absent.
    arms: Mapping[str, list[ArmHit]]
    #: Weights fusion applied. Empty means every arm counted equally.
    weights: Mapping[str, float]
    #: Empty when hybrid retrieval is disabled and no fusion ran. That is
    #: not the same as fusion running and finding nothing.
    fused: list[FusedHit]


@dataclass(frozen=True, slots=True)
class RetrievalExplanation:
    """An outcome plus the working that produced it."""

    outcome: RetrievalOutcome
    #: One per attempt, in order. The second exists only if the retry ran,
    #: and its result may still have been discarded -- compare
    #: ``outcome.query`` to each trace's ``query`` to see which was kept.
    passes: list[RetrievalTrace]


class Retriever(Protocol):
    """Finds passages worth answering a question from."""

    async def retrieve(
        self,
        *,
        project_id: uuid.UUID,
        question: str,
        document_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
    ) -> RetrievalOutcome: ...


class RetrievalExplainer(Protocol):
    """Runs retrieval and reports how, for diagnostics.

    Deliberately a separate protocol from :class:`Retriever` rather than an
    optional argument on it. The answer path must not be able to ask for a
    trace it does not need, and the diagnostics service must not be able to
    reach anything else on the pipeline.
    """

    async def explain(
        self,
        *,
        project_id: uuid.UUID,
        question: str,
        document_ids: Sequence[uuid.UUID] | None = None,
        top_k: int | None = None,
    ) -> RetrievalExplanation: ...


class RetrievalGrader(Protocol):
    """Judges whether a retrieved set is worth answering from."""

    def grade(self, *, question: str, chunks: Sequence[RetrievedChunk]) -> GradedRetrieval: ...


class QueryReformulator(Protocol):
    """Rewrites a question that retrieved badly.

    Returns ``None`` when it has nothing better to offer, which the pipeline
    treats as "stop trying". A reformulator that always produces *something*
    would guarantee a wasted second search on every hard question.
    """

    async def reformulate(self, *, project_id: uuid.UUID, question: str) -> str | None: ...


class Reranker(Protocol):
    """Reorders fused candidates. Optional, and off by default."""

    async def rerank(
        self, *, question: str, chunks: Sequence[RetrievedChunk], top_k: int
    ) -> list[RetrievedChunk]: ...
