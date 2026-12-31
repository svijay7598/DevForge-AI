"""Analysis request and response schemas.

Three shapes are worth reading before the rest.

:class:`AnchorResponse` is why the feature is trustworthy, and it is the
analysis counterpart of ``EvidenceResponse``. A finding arrives at the
client already joined to the requirements it is about, by identifier, with
the display reference taken from our own record rather than from whatever
the model wrote. A client cannot render an unanchored finding because the
API cannot produce one.

:class:`FindingResponse` carries ``quote`` *and* ``is_grounded``. Two of
the four kinds must quote the wording they are talking about and the quote
is verified before the row is written; the other two carry a judgement and
no quote. Exposing the distinction lets a reviewer tell "this is what the
document says" from "this is what we think about it" at a glance, instead
of inferring it from the kind.

:class:`AnalysisRunResponse` carries ``unanchored_count``. It is this
phase's ``ungrounded_count``: how many findings the model produced that
could not be tied to anything real and were refused. A client that hides it
hides the guard.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    AnalysisRunStatus,
    FindingKind,
    FindingSeverity,
    FindingStatus,
    PaginationFidelity,
    QuestionStatus,
)

MAX_NOTE_CHARS = 1000
MAX_ANSWER_CHARS = 2000
MAX_STATEMENT_CHARS = 2000


class AnchorResponse(BaseModel):
    """One requirement a finding is about."""

    model_config = ConfigDict(from_attributes=True)

    requirement_id: uuid.UUID
    #: ``REQ-010`` — read back from the requirement record, never from the
    #: model's reply. A near-miss identifier reads as authoritative on a
    #: screen, so the screen is never given the chance.
    external_ref: str | None


class FindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    ordinal: int
    kind: FindingKind
    severity: FindingSeverity
    title: str
    detail: str
    recommendation: str | None
    #: The subject area a gap claims something is missing from. Checked
    #: against the categories this run's requirements actually carry.
    scope: str | None
    category: str | None
    status: FindingStatus
    reviewed_at: datetime | None
    review_note: str | None

    # ---- the verified quote, for the kinds that must carry one ----
    document_id: uuid.UUID | None
    page_start: int | None
    page_end: int | None
    pagination_fidelity: PaginationFidelity | None
    char_start: int | None
    char_end: int | None
    #: The document's own words, verified present before this row was
    #: written. ``None`` for a gap or a risk, which make no claim about
    #: wording.
    quote: str | None
    #: Whether a checked span backs this finding. Derived rather than
    #: stored, so it cannot disagree with the columns above it.
    is_grounded: bool

    anchors: list[AnchorResponse] = Field(default_factory=list)


class FindingListResponse(BaseModel):
    items: list[FindingResponse]
    total: int
    #: Totals across the whole run, not just this page.
    counts_by_kind: dict[str, int] = Field(default_factory=dict)
    counts_by_status: dict[str, int] = Field(default_factory=dict)


class QuestionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    ordinal: int
    question: str
    why_it_matters: str | None
    #: The requirement this is about, when it is about one. Often ``None``:
    #: the questions worth asking are frequently about what the documents
    #: do not cover at all.
    requirement_id: uuid.UUID | None
    status: QuestionStatus
    answer: str | None
    answered_at: datetime | None
    #: Set once someone turned the answer into a requirement. Answering
    #: alone never sets it.
    promoted_requirement_id: uuid.UUID | None


class QuestionListResponse(BaseModel):
    items: list[QuestionResponse]
    total: int
    counts: dict[str, int] = Field(default_factory=dict)


class AnalysisRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    #: The extraction run whose requirements were analysed. Analysis never
    #: re-reads documents, so this is what the findings are *about*.
    requirement_run_id: uuid.UUID
    status: AnalysisRunStatus
    used_gap_agent: bool
    used_risk_agent: bool
    model_id: str | None
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    requirement_count: int
    finding_count: int
    question_count: int
    #: Findings refused because they named a requirement that does not
    #: exist, or quoted wording no page contains. The guard's visible
    #: output; see ADR-0017.
    unanchored_count: int
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class AnalysisRunListResponse(BaseModel):
    items: list[AnalysisRunResponse]


class StartAnalysisResponse(BaseModel):
    run: AnalysisRunResponse
    #: Whether the job reached the broker. A run that was recorded but not
    #: queued is a real state and the UI must not spin forever on it.
    queued: bool


class FindingReviewRequest(BaseModel):
    """Accepting or dismissing a finding. The note is why."""

    note: str | None = Field(default=None, max_length=MAX_NOTE_CHARS)


class AnswerRequest(BaseModel):
    """What a person says about an open question.

    Answering writes the answer, who gave it and when, and nothing else.
    Turning it into a requirement is :class:`PromoteRequest`, a separate
    call — a sentence typed into a box and a requirement the platform
    generates code from should not be the same keystroke.
    """

    answer: str = Field(min_length=1, max_length=MAX_ANSWER_CHARS)


class PromoteRequest(BaseModel):
    """Turn an answered question into a requirement.

    ``statement`` is optional: by default the answer becomes the
    requirement verbatim, which keeps what was promoted identical to what
    was answered. Supplying one lets a reviewer phrase it properly, and the
    answer stays on the question as the record of where it came from.

    The requirement this creates is ``proposed``, never approved, and
    carries ``source_engine = human``. It is the only requirement in the
    system with no document behind it, and it says so.
    """

    statement: str | None = Field(default=None, min_length=1, max_length=MAX_STATEMENT_CHARS)
