"""Requirement request and response schemas.

Two shapes are worth reading before the rest.

:class:`EvidenceResponse` is why the feature is trustworthy. Every
requirement the API returns carries the document, the page, the fidelity of
that page number and the verbatim span it was taken from — so a reviewer
never has to take the system's word for anything. It is the same discipline
``CitationResponse`` applies to answers, applied to requirements.

:class:`RequirementResponse` carries ``status``, ``unresolved_reason`` and
``original_statement`` together on purpose. A client can therefore always
distinguish three things that look alike in a list and mean very different
things: a requirement the documents state, a requirement a person has since
reworded, and an open question the system could not source at all.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    PaginationFidelity,
    RequirementKind,
    RequirementPriority,
    RequirementRunStatus,
    RequirementSource,
    RequirementStatus,
)

MAX_STATEMENT_CHARS = 2000
MAX_NOTE_CHARS = 1000


class EvidenceResponse(BaseModel):
    """Where a requirement came from, precisely enough to go and check."""

    model_config = ConfigDict(from_attributes=True)

    document_id: uuid.UUID
    page_start: int
    page_end: int
    #: How much the page number can be trusted. See ADR-0009 — a page
    #: number presented with more confidence than it deserves is the
    #: failure that convention exists to avoid.
    pagination_fidelity: PaginationFidelity
    char_start: int
    char_end: int
    #: The document's own words, verified present at these offsets before
    #: this row was written.
    quote: str


class RequirementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    ordinal: int
    #: The identifier the document used, or ``None`` when it did not number
    #: this requirement. Never generated.
    external_ref: str | None
    statement: str
    #: What the extractor produced, kept unchanged through every edit so the
    #: evidence span stays meaningful.
    original_statement: str
    kind: RequirementKind
    category: str | None
    priority: RequirementPriority
    status: RequirementStatus
    source_engine: RequirementSource
    confidence: float | None
    acceptance_criteria: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    #: Set only when ``status`` is ``unresolved``, and always set then. This
    #: is the channel that keeps an unsourced proposal visible instead of
    #: silently dropped.
    unresolved_reason: str | None
    reviewed_at: datetime | None
    review_note: str | None
    edited_at: datetime | None
    #: Set when this requirement inherited its decision from the same
    #: sentence in an earlier run. A client must say "carried forward"
    #: rather than present an inherited approval as a fresh one — nobody
    #: reviewed this today, and showing otherwise is the same class of
    #: problem as an ungrounded requirement.
    carried_from_id: uuid.UUID | None = None
    evidence: list[EvidenceResponse] = Field(default_factory=list)


class RequirementListResponse(BaseModel):
    items: list[RequirementResponse]
    total: int
    #: Totals per status across the whole project, not just this page — the
    #: review screen's summary needs the project's position, not the page's.
    counts: dict[str, int] = Field(default_factory=dict)


class RunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    status: RequirementRunStatus
    #: Whether the agents ran at all. ``False`` is a supported
    #: configuration — the rule engine needs no credentials — and a client
    #: should say so rather than implying the prose was read.
    used_model: bool
    used_rules: bool
    model_id: str | None
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    document_count: int
    requirement_count: int
    unresolved_count: int
    #: Proposals whose supporting quote was not found in any page. The
    #: number that says whether the grounding check is doing anything.
    ungrounded_count: int
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    #: Objectives, stakeholders and processes the BRD agent reported.
    #: Context for a reviewer; nothing downstream depends on its shape.
    brd_profile: dict[str, object] = Field(default_factory=dict)


class RunListResponse(BaseModel):
    items: list[RunResponse]


class StartRunResponse(BaseModel):
    run: RunResponse
    #: Whether the job reached the broker. A run that was recorded but not
    #: queued is a real state and the UI must not spin forever on it.
    queued: bool


class ReviewRequest(BaseModel):
    note: str | None = Field(default=None, max_length=MAX_NOTE_CHARS)


class EditRequest(BaseModel):
    """Every field optional; absent means "leave this alone".

    Deliberately cannot change ``external_ref``, ``original_statement`` or
    the evidence. Those record what the document said, and a review that
    could rewrite the source would make the provenance decorative.
    """

    statement: str | None = Field(default=None, min_length=1, max_length=MAX_STATEMENT_CHARS)
    kind: RequirementKind | None = None
    priority: RequirementPriority | None = None
    category: str | None = Field(default=None, max_length=60)
    acceptance_criteria: list[str] | None = Field(default=None, max_length=20)
