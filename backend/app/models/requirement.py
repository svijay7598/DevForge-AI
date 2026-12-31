"""Requirements — the first artefact DevForge produces rather than reads.

Three tables, and the third is the point of the other two.

A requirement without provenance is an assertion. ``requirement_evidence``
holds the document, the page and the **verbatim span** a requirement was
taken from, verified against ``document_pages.text`` before the row is
written. That single rule — *grounded or unresolved* — is what turns
``docs/AGENT_DESIGN.md``'s instruction that agents "never invent a missing
business requirement" from a line in a prompt into a property of the
schema: a requirement that cannot name where it came from does not get
stored as one.

The table is called ``requirement_evidence`` rather than
``requirement_sources`` to keep it clear of
:class:`~app.models.enums.RequirementSource`, which answers a different
question — *which engine* produced the requirement, not *which page*
supports it.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import (
    RequirementKind,
    RequirementPriority,
    RequirementRunStatus,
    RequirementSource,
    RequirementStatus,
)

if TYPE_CHECKING:
    from app.models.document import Document
    from app.models.identity import Organization, User
    from app.models.project import Project


class RequirementRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One extraction pass over a project's documents.

    Records *what was actually used*, not what was configured: the model id
    and prompt version here are the ones the agents really ran with, so a
    requirement extracted last month can still be traced to the instructions
    that produced it. The same reasoning as the versioned prompt files in
    ``app/rag/answering/prompts``.
    """

    __tablename__ = "requirement_runs"
    __table_args__ = (Index("ix_requirement_run_project", "project_id", "created_at"),)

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
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=RequirementRunStatus.QUEUED.value
    )

    #: Which engines ran. The rule engine always does — it needs no
    #: credentials — so this is ``True`` on every run and exists to make a
    #: future opt-out visible rather than silent.
    used_rules: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Whether the agents ran. ``False`` on a deployment with no credentials,
    #: which is a supported configuration, not a degraded one.
    used_model: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    prompt_versions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    #: What the BRD agent understood about the business beyond the individual
    #: requirements -- objectives, stakeholders, processes. JSONB rather than
    #: three more tables for the reason ``ProjectSettings.tech_stack`` gives:
    #: the shape is still moving, and columns chosen now would be a migration
    #: later. It is context for a reviewer, never an input to code
    #: generation, so nothing downstream depends on its structure yet.
    brd_profile: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    document_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    requirement_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unresolved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Candidates the model proposed that no page could be found to support.
    #: Counted separately because it is the number that says whether the
    #: grounding guard is doing anything, and a reviewer should see it.
    ungrounded_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Why a run failed or only partly succeeded, in words meant for a person.
    #: Never a traceback: document text can appear in parser errors, and
    #: document text is confidential.
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    organization: Mapped[Organization] = relationship()
    project: Mapped[Project] = relationship()
    requested_by: Mapped[User | None] = relationship()
    requirements: Mapped[list[Requirement]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )

    @property
    def run_status(self) -> RequirementRunStatus:
        return RequirementRunStatus(self.status)


class Requirement(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """One requirement, as extracted and as it now stands after review.

    ``statement`` is what the requirement says today; ``original_statement``
    is what the extractor produced and is never overwritten. An editor can
    therefore always be compared against the source, which matters because
    the evidence span was verified against the *original* text — if an edit
    could silently replace it, the grounding guarantee would quietly expire
    the first time someone fixed a typo.
    """

    __tablename__ = "requirements"
    __table_args__ = (
        UniqueConstraint("run_id", "ordinal", name="uq_requirement_run_ordinal"),
        Index("ix_requirement_project_status", "project_id", "status"),
        Index("ix_requirement_project_ref", "project_id", "external_ref"),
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
        index=True,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirement_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: Position within the run, so a list has a stable order that is not
    #: "whatever the database felt like".
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    #: The identifier the document itself used (``REQ-010``), when it used
    #: one. NULL means the document did not number this requirement — not
    #: that it has no identity, and emphatically not an invitation to
    #: generate a plausible-looking reference.
    external_ref: Mapped[str | None] = mapped_column(String(60), nullable=True)

    statement: Mapped[str] = mapped_column(Text, nullable=False)
    original_statement: Mapped[str] = mapped_column(Text, nullable=False)

    kind: Mapped[str] = mapped_column(
        String(30), nullable=False, default=RequirementKind.UNKNOWN.value
    )
    #: Narrower label within a kind — "security", "performance" — where the
    #: classifier was confident enough to give one. Free text rather than an
    #: enum because the useful set differs per domain and pinning it now
    #: would be guessing.
    category: Mapped[str | None] = mapped_column(String(60), nullable=True)
    priority: Mapped[str] = mapped_column(
        String(20), nullable=False, default=RequirementPriority.UNKNOWN.value
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=RequirementStatus.PROPOSED.value
    )
    source_engine: Mapped[str] = mapped_column(
        String(20), nullable=False, default=RequirementSource.RULE.value
    )
    #: 0..1, and only ever advisory. A reviewer approves or rejects; this
    #: number orders their attention, it does not substitute for it.
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    acceptance_criteria: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    #: External refs this requirement depends on, as written. Deliberately
    #: not foreign keys: a document may reference a requirement that was
    #: never extracted, and losing that fact would hide a real gap that
    #: Phase 6b's gap agent exists to report.
    dependencies: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)

    #: Why this is ``UNRESOLVED``. Required whenever it is, and that is
    #: enforced in the service rather than by a CHECK constraint so the
    #: message can say which of several reasons applied.
    unresolved_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    #: The requirement in an earlier run this one inherited its decision
    #: from (Phase 6b). Set only when the text was byte-for-byte the same
    #: after normalisation, so the inherited approval is an approval of the
    #: same sentence.
    #:
    #: Recorded rather than implied because an approval nobody gave *this
    #: run*, displayed as though they had, is the same class of dishonesty
    #: as a requirement that cannot name its source. The screen says
    #: "carried forward"; this column is what lets it.
    carried_from_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirements.id", ondelete="SET NULL"),
        nullable=True,
    )

    organization: Mapped[Organization] = relationship()
    project: Mapped[Project] = relationship()
    run: Mapped[RequirementRun] = relationship(back_populates="requirements")
    reviewed_by: Mapped[User | None] = relationship()
    carried_from: Mapped[Requirement | None] = relationship(
        remote_side="Requirement.id", foreign_keys=[carried_from_id]
    )
    evidence: Mapped[list[RequirementEvidence]] = relationship(
        back_populates="requirement",
        cascade="all, delete-orphan",
        order_by="RequirementEvidence.page_start",
    )

    @property
    def was_edited(self) -> bool:
        return self.statement.strip() != self.original_statement.strip()

    @property
    def was_carried(self) -> bool:
        """Did this decision come from an earlier run rather than this one?"""
        return self.carried_from_id is not None


class RequirementEvidence(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Where a requirement came from, precisely enough to go and look.

    The ``quote`` is verbatim and was found in ``document_pages.text`` at
    ``char_start`` before this row was written. ``pagination_fidelity`` is
    carried forward from the document rather than recomputed, for the reason
    :class:`~app.models.enums.PaginationFidelity` gives: a page number that
    was invented is worse than no page number at all, so the uncertainty
    travels with the citation instead of being quietly dropped.
    """

    __tablename__ = "requirement_evidence"
    __table_args__ = (
        Index("ix_requirement_evidence_requirement", "requirement_id"),
        Index("ix_requirement_evidence_document", "document_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    requirement_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirements.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )

    page_start: Mapped[int] = mapped_column(Integer, nullable=False)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False)
    pagination_fidelity: Mapped[str] = mapped_column(String(20), nullable=False)

    #: Offsets into the page's text, so a reader can be taken to the exact
    #: sentence rather than to the top of a page.
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)

    organization: Mapped[Organization] = relationship()
    requirement: Mapped[Requirement] = relationship(back_populates="evidence")
    document: Mapped[Document] = relationship()

    @property
    def page_label(self) -> str:
        if self.page_start == self.page_end:
            return f"p. {self.page_start}"
        return f"pp. {self.page_start}-{self.page_end}"
