"""The contract between the service layer and whatever analyses requirements.

The same arrangement :mod:`app.schemas.extraction` uses, for the same
reason: ``app.services`` may not import ``app.agents`` or ``app.llm`` at all
(import contract C3), so the service depends on :class:`RequirementAnalyst`
— an interface a short fake satisfies — and the real implementation in
``app.agents.requirements`` is injected from the API layer. Every
authorisation, isolation, anchoring and review test therefore runs with no
credentials and no network.

**Findings are proposals, not facts.** Nothing an analyst returns is
trusted. It says "I think these requirements conflict, and here is the
wording I am talking about"; the service checks both halves of that against
the real requirement set and the real page text before any row is written.
An analyst cannot reach the database and cannot assert that a requirement
exists — it can only name one, and be checked.

The input is deliberately a *rendered view* of the requirement set rather
than ORM objects: an analyst gets statements, identifiers and the metadata
it needs to reason, and has no session, no repository and no way to reach
anything else. Containment by construction, the same argument
``app/rag/answering/generator.py`` makes for binding no tools.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.models.enums import FindingKind, FindingSeverity


@dataclass(frozen=True, slots=True)
class RequirementView:
    """One requirement, as an analyst sees it.

    ``requirement_id`` is the real primary key and is what an analyst must
    quote back to anchor a finding. ``external_ref`` is carried too because
    a model reasons far better about ``REQ-010`` than about a UUID — but
    the UUID is what the anchor check uses, so a model that invents a
    plausible ``REQ-999`` has invented nothing that can be stored.
    """

    requirement_id: uuid.UUID
    external_ref: str | None
    statement: str
    kind: str
    category: str | None
    priority: str
    status: str
    acceptance_criteria: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AnalysisInput:
    """Everything an analyst is given. There is nothing else.

    ``categories`` is the vocabulary a ``GAP`` finding may draw its
    ``scope`` from when it names no requirement. Supplying it is not a hint
    — it is the boundary of what the analyst may claim something is missing
    from.

    ``objectives`` is context for reasoning and is deliberately *not* part
    of that vocabulary: objectives are free-text sentences, and matching a
    short scope against a sentence means substring or stemming games, which
    is the fuzzy matching this codebase refuses. See
    ``app/services/anchoring.py``.
    """

    requirements: tuple[RequirementView, ...] = ()
    #: Business objectives the extraction run recorded, from ``brd_profile``.
    objectives: tuple[str, ...] = ()
    #: Categories that requirements in this run actually carry.
    categories: tuple[str, ...] = ()
    project_name: str = ""


@dataclass(frozen=True, slots=True)
class ProposedFinding:
    """A problem an analyst believes it has found.

    Two fields carry the burden of proof, and which one matters depends on
    ``kind``:

    * ``requirement_ids`` — who this is about. Checked against the run.
    * ``quote`` — what they say. Checked against the page text, verbatim,
      by the same index extraction uses.

    ``scope`` is the third, for gaps, and is checked against the vocabulary
    in :class:`AnalysisInput`. See ``app/services/anchoring.py`` for which
    kind needs which.
    """

    kind: FindingKind
    title: str
    detail: str
    requirement_ids: tuple[uuid.UUID, ...] = ()
    #: The identifiers the model used, for display. Never used to resolve.
    external_refs: tuple[str, ...] = ()
    severity: FindingSeverity = FindingSeverity.UNKNOWN
    recommendation: str | None = None
    scope: str | None = None
    category: str | None = None
    quote: str | None = None


@dataclass(frozen=True, slots=True)
class ProposedQuestion:
    """Something the documents left open.

    ``requirement_id`` is optional on purpose: the questions worth asking
    are often about what is not in the documents at all, and requiring an
    anchor would suppress exactly those.
    """

    question: str
    why_it_matters: str | None = None
    requirement_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class AnalysisOutcome:
    """Everything one analysis pass produced, including its failures.

    ``error`` is set rather than raised, per the agent contract. A caller
    that sees findings *and* an error has a partial result — the gap agent
    failing must not discard the risks the other one found.
    """

    findings: tuple[ProposedFinding, ...] = ()
    questions: tuple[ProposedQuestion, ...] = ()

    used_gap_agent: bool = False
    used_risk_agent: bool = False
    model_id: str | None = None
    prompt_versions: dict[str, str] = field(default_factory=dict)

    error: str | None = None

    @property
    def partial(self) -> bool:
        """Something failed, but something was still produced."""
        return self.error is not None and bool(self.findings or self.questions)


@runtime_checkable
class RequirementAnalyst(Protocol):
    """Reads a requirement set and reports what is wrong with it.

    Must not raise. An analyst that cannot do its job returns an
    :class:`AnalysisOutcome` carrying ``error`` — possibly alongside
    whatever it did manage.
    """

    async def analyse(
        self,
        *,
        payload: AnalysisInput,
        project_preferences: dict[str, object] | None = None,
    ) -> AnalysisOutcome: ...
