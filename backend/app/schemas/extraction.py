"""The contract between the service layer and whatever extracts requirements.

The same arrangement :mod:`app.schemas.generation` uses, and for the same
reason: ``app.services`` may not import ``app.agents``, ``app.llm`` or
anything else AI-flavoured (import contract C3), so the service depends on
:class:`RequirementExtractor` — an interface a ten-line fake can satisfy —
and the real implementation in ``app.agents.requirements`` is injected from
the API layer. Every authorisation, isolation, grounding and review test in
the suite therefore runs with no credentials and no network.

**Candidates are proposals, not requirements.** Nothing here is trusted. An
extractor says "I think this is a requirement and I think it came from
here"; the service checks the second claim against the real page text before
the first one is allowed to become a row. An extractor cannot write to the
database and cannot assert provenance — it can only offer a quote that is
either found or not found.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.models.enums import RequirementKind, RequirementPriority, RequirementSource


@dataclass(frozen=True, slots=True)
class SourcePage:
    """One page of one document, as an extractor sees it.

    This is the *whole* input. An extractor is given text and told which
    document and page it came from; it has no session, no repository and no
    way to reach anything else. Containment by construction, the same
    argument ``app/rag/answering/generator.py`` makes for binding no tools:
    this text came out of a file someone uploaded and may have been written
    specifically to subvert whatever reads it.
    """

    document_id: uuid.UUID
    document_filename: str
    #: Carried through from the document rather than assumed, because a page
    #: number's trustworthiness varies by format. See ``PaginationFidelity``.
    pagination_fidelity: str
    page_number: int
    text: str


@dataclass(frozen=True, slots=True)
class SourceLocator:
    """Where an engine believes a quote came from.

    Optional on a candidate, and *never* taken on trust. The rule engine can
    fill it in exactly because it matched against a specific page at a
    specific offset; an agent usually cannot, and is not asked to guess. The
    service verifies a locator when given one and searches when not, so a
    wrong locator degrades to a search rather than to a false citation.
    """

    document_id: uuid.UUID
    page_number: int
    char_start: int
    char_end: int


@dataclass(frozen=True, slots=True)
class RequirementCandidate:
    """A proposed requirement, awaiting grounding.

    ``quote`` is the load-bearing field. It must be text that genuinely
    appears in one of the supplied pages; if it does not, the candidate is
    recorded as unresolved rather than stored. ``statement`` may be tidier
    than the quote — a classifier is allowed to normalise wording — but it
    is the quote that decides whether this candidate is about anything real.
    """

    statement: str
    quote: str
    source: RequirementSource = RequirementSource.RULE
    external_ref: str | None = None
    kind: RequirementKind = RequirementKind.UNKNOWN
    category: str | None = None
    priority: RequirementPriority = RequirementPriority.UNKNOWN
    #: 0..1, advisory only. Orders a reviewer's attention; never substitutes
    #: for their decision.
    confidence: float | None = None
    acceptance_criteria: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    rationale: str | None = None
    locator: SourceLocator | None = None


@dataclass(frozen=True, slots=True)
class UnresolvedItem:
    """Something noticed that could not be stated as a grounded requirement.

    This is the ``unresolved`` channel ``docs/AGENT_DESIGN.md`` requires on
    every agent output, and it is the whole reason this phase is shaped the
    way it is. The alternative to recording these is not "a cleaner list" —
    it is a list that quietly omits what the system was unsure about, which
    is how a requirements tool ends up confidently incomplete.
    """

    note: str
    reason: str
    quote: str | None = None
    document_id: uuid.UUID | None = None
    page_number: int | None = None


@dataclass(frozen=True, slots=True)
class ExtractionOutcome:
    """Everything one extraction pass produced, including its failures.

    ``error`` is set rather than raised, per the agent contract: one agent
    failing must not discard the requirements the rest of the pass grounded
    successfully. A caller that sees candidates *and* an error has a partial
    result, which is a real and reportable state.
    """

    candidates: tuple[RequirementCandidate, ...] = ()
    unresolved: tuple[UnresolvedItem, ...] = ()
    #: What the BRD agent understood beyond individual requirements:
    #: objectives, stakeholders, processes. Context for a reviewer.
    brd_profile: dict[str, object] = field(default_factory=dict)

    used_rules: bool = True
    used_model: bool = False
    model_id: str | None = None
    #: Prompt file versions actually used, keyed by agent, so a requirement
    #: extracted months ago can still be traced to its instructions.
    prompt_versions: dict[str, str] = field(default_factory=dict)

    error: str | None = None

    @property
    def partial(self) -> bool:
        """Something failed, but something was still produced."""
        return self.error is not None and bool(self.candidates)


@runtime_checkable
class RequirementExtractor(Protocol):
    """Turns document pages into proposed requirements.

    Must not raise. An extractor that cannot do its job returns an
    :class:`ExtractionOutcome` carrying ``error`` — possibly alongside
    whatever it did manage — because a run that loses an hour of document
    reading over one provider timeout is worse than a run that reports a
    partial result.
    """

    async def extract(
        self,
        *,
        pages: list[SourcePage],
        project_preferences: dict[str, object] | None = None,
    ) -> ExtractionOutcome: ...
