"""Analysis — what an extracted requirement set does *not* say.

Phase 6a answers "what do the documents say?" and guards the answer with a
verbatim span checked against the page text. Phase 6b answers the questions
that come next — what is missing, what contradicts what, what is too vague
to build, what will hurt later — and those answers cannot be guarded the
same way. **A gap is an absence; there is nothing to quote.**

So the rule is restated rather than dropped, in terms these outputs can
satisfy: *a finding must name requirements that really exist in the run it
is about, and a finding that asserts what a requirement* says *must also
carry a verified quote.* ``app/services/anchoring.py`` is the enforcement;
``finding_requirements`` is the schema that makes the anchor a foreign key
rather than a string a model chose.

Four tables:

``requirement_analysis_runs``
    One pass, pointed at the extraction run it read. Analysis never
    re-reads documents — that is the same split ``docs/AGENT_DESIGN.md``
    gives for separating agents 1 and 2, so re-analysing a project does not
    re-parse a 300-page PDF.

``requirement_findings``
    One problem, of one of four kinds, with the evidence its kind demands.

``finding_requirements``
    Which requirements a finding is about. A join table because a conflict
    is, by definition, about two of them.

``clarification_questions``
    A question with an answer lifecycle. Answering records who and when and
    writes nothing else; turning an answer into a requirement is a separate
    act, and the requirement it creates is marked ``source_engine=human``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    DateTime,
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
    AnalysisRunStatus,
    FindingKind,
    FindingSeverity,
    FindingStatus,
    QuestionStatus,
)

if TYPE_CHECKING:
    from app.models.document import Document
    from app.models.identity import Organization, User
    from app.models.project import Project
    from app.models.requirement import Requirement, RequirementRun


class AnalysisRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One analysis pass over one extraction run's requirements.

    Carries what it actually used — which agents ran, which model served
    them, which prompt versions — for the reason every run record in this
    codebase does: a surprising finding is worth re-reading, and re-reading
    it needs to know what produced it.

    ``unanchored_count`` is the one to watch. It is this phase's
    ``ungrounded_count``: the number of findings the model produced that
    could not name a real requirement or quote real text, and were
    therefore refused. A run reporting several is a run whose findings
    deserve more scepticism, and hiding that number would make the guard
    invisible exactly when it mattered.
    """

    __tablename__ = "requirement_analysis_runs"
    __table_args__ = (
        Index("ix_analysis_run_project", "project_id", "created_at"),
        Index("ix_analysis_run_source", "requirement_run_id"),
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
    #: The extraction run whose requirements were analysed. Not nullable:
    #: an analysis with no requirement set behind it has nothing to anchor
    #: to and could only ever produce unanchored findings.
    requirement_run_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirement_runs.id", ondelete="CASCADE"),
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=AnalysisRunStatus.QUEUED.value
    )

    used_gap_agent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    used_risk_agent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    prompt_versions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    requirement_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    finding_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    question_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Findings refused because they could not be anchored. See the class
    #: docstring; this is the guard's visible output.
    unanchored_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    organization: Mapped[Organization] = relationship()
    project: Mapped[Project] = relationship()
    requirement_run: Mapped[RequirementRun] = relationship()
    requested_by: Mapped[User | None] = relationship()
    findings: Mapped[list[Finding]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="Finding.ordinal",
    )
    questions: Mapped[list[ClarificationQuestion]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="ClarificationQuestion.ordinal",
    )


class Finding(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """One problem with the requirement set, of one of four kinds.

    The quote columns are nullable because only two of the four kinds can
    have one. A ``CONFLICT`` or an ``AMBIGUITY`` makes a claim about what a
    requirement *says* and must quote it, verified against the page text by
    the same :class:`~app.services.grounding.PageIndex` extraction uses. A
    ``GAP`` or a ``RISK`` is a judgement rather than a claim about wording,
    and demanding a quote would only teach the model to supply a decorative
    one.

    What stops a ``GAP`` becoming a free-text channel is ``scope``: it must
    name an objective the run's ``brd_profile`` recorded, or a category some
    requirement in the run actually carries. A gap has to be *about*
    something the documents raised.
    """

    __tablename__ = "requirement_findings"
    __table_args__ = (
        UniqueConstraint("run_id", "ordinal", name="uq_finding_run_ordinal"),
        Index("ix_finding_project_kind", "project_id", "kind"),
        Index("ix_finding_run_status", "run_id", "status"),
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
    run_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirement_analysis_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    #: Stable order within a run, so a reviewer working down the list and
    #: coming back finds it in the same order.
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    kind: Mapped[str] = mapped_column(String(20), nullable=False, default=FindingKind.GAP.value)
    severity: Mapped[str] = mapped_column(
        String(20), nullable=False, default=FindingSeverity.UNKNOWN.value
    )
    #: One line. The reviewer scans these; the detail is for the one they
    #: stop on.
    title: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    #: What to do about it. Nullable because "I can see the problem and not
    #: the fix" is an honest finding, and inventing a recommendation to fill
    #: the column would be the same mistake as guessing a severity.
    recommendation: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: What subject area this is about. Required for a ``GAP``; see the
    #: class docstring.
    scope: Mapped[str | None] = mapped_column(String(120), nullable=True)
    #: Risk category — security, performance, operational and so on. Free
    #: text rather than an enum because the useful taxonomy is still being
    #: learned, and a wrong enum would force miscategorisation.
    category: Mapped[str | None] = mapped_column(String(60), nullable=True)

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=FindingStatus.OPEN.value
    )
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    # ---- the verified quote, for the kinds that must carry one ----
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=True,
    )
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pagination_fidelity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The text **as it appears in the document**, not as the model rendered
    #: it. Same rule as ``requirement_evidence.quote``.
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)

    organization: Mapped[Organization] = relationship()
    project: Mapped[Project] = relationship()
    run: Mapped[AnalysisRun] = relationship(back_populates="findings")
    reviewed_by: Mapped[User | None] = relationship()
    document: Mapped[Document | None] = relationship()
    anchors: Mapped[list[FindingRequirement]] = relationship(
        back_populates="finding",
        cascade="all, delete-orphan",
        # By the identifier a reviewer reads, not by the primary key. The
        # key is a random UUID, so ordering by it put "About REQ-012,
        # REQ-011" on the screen one load and the other order the next --
        # found by driving the page, not by a test. Unnumbered
        # requirements sort last, which is Postgres's default for NULL
        # ascending and the right place for them.
        order_by="FindingRequirement.external_ref, FindingRequirement.id",
    )

    @property
    def is_grounded(self) -> bool:
        """Does this finding carry a span that was checked against a page?"""
        return self.quote is not None and self.document_id is not None


class FindingRequirement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Which requirement a finding is about.

    The anchor, as a foreign key. A model naming ``REQ-010`` in free text
    proves nothing — the identifier may not exist, may belong to another
    project, or may have been invented to make the finding look specific.
    A row here cannot be written unless the requirement is real, is in the
    run being analysed, and belongs to the same tenant.
    """

    __tablename__ = "finding_requirements"
    __table_args__ = (
        UniqueConstraint("finding_id", "requirement_id", name="uq_finding_requirement"),
        Index("ix_finding_requirement_requirement", "requirement_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    finding_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirement_findings.id", ondelete="CASCADE"),
        nullable=False,
    )
    requirement_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirements.id", ondelete="CASCADE"),
        nullable=False,
    )
    #: The identifier the model used, kept for the screen. ``REQ-010`` is
    #: what a reviewer recognises; the UUID is what makes it true.
    external_ref: Mapped[str | None] = mapped_column(String(60), nullable=True)

    organization: Mapped[Organization] = relationship()
    finding: Mapped[Finding] = relationship(back_populates="anchors")
    requirement: Mapped[Requirement] = relationship()


class ClarificationQuestion(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    """Something the documents left open, and what a person said about it.

    The lifecycle is deliberately two steps. Answering records the answer,
    who gave it and when, and changes nothing else. Promoting the answer to
    a requirement is a second, explicit action — because a sentence typed
    into a box and a requirement the rest of the platform generates code
    from should not be the same keystroke.

    A promoted requirement carries ``source_engine=human`` and has the
    answer itself as its evidence. It is the only requirement in the system
    with no document behind it, and it says so.
    """

    __tablename__ = "clarification_questions"
    __table_args__ = (
        UniqueConstraint("run_id", "ordinal", name="uq_question_run_ordinal"),
        Index("ix_question_run_status", "run_id", "status"),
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
    run_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirement_analysis_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    question: Mapped[str] = mapped_column(Text, nullable=False)
    #: Why answering it matters. A question with no stated consequence is
    #: one a busy reviewer skips, and the agent is asked for it precisely so
    #: that skipping is an informed choice.
    why_it_matters: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The requirement the question is about, when there is one. Nullable
    #: because the most important questions are often about what is *not*
    #: there.
    requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirements.id", ondelete="SET NULL"),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=QuestionStatus.OPEN.value
    )
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_by_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Set when someone turned the answer into a requirement. ``SET NULL``
    #: rather than cascade: deleting the requirement should not erase the
    #: record that the question was once acted on.
    promoted_requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("requirements.id", ondelete="SET NULL"),
        nullable=True,
    )

    organization: Mapped[Organization] = relationship()
    project: Mapped[Project] = relationship()
    run: Mapped[AnalysisRun] = relationship(back_populates="questions")
    requirement: Mapped[Requirement | None] = relationship(foreign_keys=[requirement_id])
    answered_by: Mapped[User | None] = relationship()
    promoted_requirement: Mapped[Requirement | None] = relationship(
        foreign_keys=[promoted_requirement_id]
    )
