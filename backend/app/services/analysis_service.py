"""Requirement analysis: anchoring, review and promotion.

The same division import contract C3 demands of extraction. Everything that
decides *who may ask*, *what counts as an anchor* and *what gets written
down* is here; everything that reasons about requirements lives behind
:class:`~app.schemas.analysis.RequirementAnalyst`, is injected from the API
layer, and is replaced by a short fake in tests — so authorisation,
isolation, anchoring and the review state machine are all exercised with no
credentials, no network and no model.

The invariant this module maintains, stated once:

    **Every finding that is written names requirements that really exist in
    the run it is about, and every finding that asserts what a requirement
    says also carries a quote verified against the page text.**

Phase 6a's guard was the same idea and a different sentence: *the quote
must appear in a page.* It could not simply be reused, because a gap is an
absence and has nothing to quote. ``app/services/anchoring.py`` is where
the restatement lives, per kind; this module is where it is applied and
where what it refuses is counted. A refused finding is **not** silently
dropped — ``unanchored_count`` on the run is the guard's visible output,
the exact counterpart of ``ungrounded_count``.

Two further rules, both about not letting a model's output become a fact.

**Analysis reads an extraction, not documents.** Findings are anchored to
requirement rows that already exist and were already grounded. Nothing here
can introduce a requirement.

**Answering a question and promoting it are two actions.** Answering
records the sentence, who gave it and when. Promoting creates a requirement
marked ``source_engine = HUMAN``, status ``PROPOSED``, which still has to
be approved like anything else. A sentence typed into a box and a
requirement that later phases generate code from should not be the same
keystroke.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.models.enums import (
    AnalysisRunStatus,
    FindingKind,
    FindingSeverity,
    FindingStatus,
    Permission,
    ProjectRole,
    QuestionStatus,
    RequirementKind,
    RequirementPriority,
    RequirementSource,
    RequirementStatus,
)
from app.models.finding import AnalysisRun, ClarificationQuestion, Finding, FindingRequirement
from app.models.project import Project
from app.models.requirement import Requirement, RequirementRun
from app.repositories.audit_repository import AuditRepository
from app.repositories.document_repository import DocumentPageRepository, DocumentRepository
from app.repositories.finding_repository import (
    AnalysisRunRepository,
    ClarificationQuestionRepository,
    FindingRepository,
)
from app.repositories.project_repository import ProjectMemberRepository, ProjectRepository
from app.repositories.requirement_repository import (
    RequirementRepository,
    RequirementRunRepository,
)
from app.schemas.analysis import (
    AnalysisInput,
    AnalysisOutcome,
    ProposedQuestion,
    RequirementAnalyst,
    RequirementView,
)
from app.services.anchoring import Anchored, Refused, anchor
from app.services.authorization import AuthContext
from app.services.grounding import PageIndex
from app.services.source_pages import load_source_pages

logger = get_logger(__name__)

#: Requirements one analysis pass reads. Matches the extraction ceiling:
#: analysing fewer than were extracted would report the remainder as
#: missing, which is the one error mode worse than reporting nothing.
MAX_REQUIREMENTS = 1000

#: Findings and questions one run may write. A model looping should hit a
#: ceiling and be reported, not fill a table.
MAX_FINDINGS = 200
MAX_QUESTIONS = 200

#: Shown when there is nothing to analyse. Phrased to distinguish "no
#: extraction has run" from "the extraction found nothing", because the two
#: need different actions from the user.
NO_EXTRACTION = (
    "This project has no completed requirement extraction to analyse. Run requirement "
    "extraction first, then start an analysis."
)
NO_REQUIREMENTS = (
    "The most recent extraction run produced no requirements, so there is nothing to "
    "analyse. Check the extraction run before starting an analysis."
)


@dataclass(frozen=True, slots=True)
class AnalysisSummary:
    """A completed run and what a reviewer reads first."""

    run: AnalysisRun
    findings: list[Finding]
    questions: list[ClarificationQuestion]
    #: Findings the anchoring check refused, with the rule each broke.
    refused: list[Refused]


class AnalysisService:
    def __init__(
        self,
        session: AsyncSession,
        context: AuthContext,
        *,
        analyst: RequirementAnalyst | None = None,
        correlation_id: str | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self.analyst = analyst
        self.correlation_id = correlation_id

        organization_id = context.organization_id
        self.projects = ProjectRepository(session, organization_id)
        # Not tenant-scoped: membership rows carry no organization_id, and
        # the project they point at has already been resolved through a
        # scoped repository before this is consulted.
        self.project_members = ProjectMemberRepository(session)
        self.documents = DocumentRepository(session, organization_id)
        self.pages = DocumentPageRepository(session, organization_id)
        self.extraction_runs = RequirementRunRepository(session, organization_id)
        self.requirements = RequirementRepository(session, organization_id)
        self.runs = AnalysisRunRepository(session, organization_id)
        self.findings = FindingRepository(session, organization_id)
        self.questions = ClarificationQuestionRepository(session, organization_id)
        self.audit = AuditRepository(session)

    # --------------------------------------------------------------- runs

    async def start_run(self, project_id: uuid.UUID) -> AnalysisRun:
        """Queue an analysis run over the project's latest extraction.

        Refuses a second concurrent run, for the same reason extraction
        does: two passes would spend two sets of model calls to produce two
        copies of the same finding list, which a reviewer then has to tell
        apart.
        """
        await self._require_project(project_id, Permission.REQUIREMENT_ANALYSE)

        active = await self.runs.active_for_project(project_id)
        if active is not None:
            raise ConflictError(
                "An analysis run is already in progress for this project. "
                "Wait for it to finish before starting another."
            )

        source = await self._latest_extraction(project_id)
        requirements = await self._requirements_of(source)
        if not requirements:
            raise ValidationError(NO_REQUIREMENTS)

        run = AnalysisRun(
            organization_id=self.context.organization_id,
            project_id=project_id,
            requirement_run_id=source.id,
            status=AnalysisRunStatus.QUEUED.value,
            requirement_count=len(requirements),
            requested_by_id=self.context.user_id,
        )
        self.runs.add(run)
        await self.runs.flush()

        self.audit.record(
            action="analysis.run.started",
            resource_type="analysis_run",
            resource_id=str(run.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=self.correlation_id,
            detail={
                "project_id": str(project_id),
                "requirement_run_id": str(source.id),
                "requirements": len(requirements),
            },
        )
        return run

    async def execute_run(self, run_id: uuid.UUID) -> AnalysisSummary:
        """Do the reasoning, the anchoring and the writing.

        Called from the worker, never from a request. Returns a summary
        rather than raising on an analyst failure: the run row carries the
        status, and a partial result is a real outcome worth keeping.
        """
        if self.analyst is None:
            raise ValidationError("No requirement analyst is configured.")

        run = await self.runs.get(run_id)
        if run is None:
            raise NotFoundError(f"Analysis run {run_id} was not found.")

        run.status = AnalysisRunStatus.RUNNING.value
        run.started_at = datetime.now(UTC)
        await self.session.flush()

        source = await self.extraction_runs.get(run.requirement_run_id)
        if source is None:
            return self._finish(run, [], [], [], error=NO_EXTRACTION)

        requirements = await self._requirements_of(source)
        if not requirements:
            return self._finish(run, [], [], [], error=NO_REQUIREMENTS)

        payload = await self._payload(source, requirements)
        outcome = await self.analyst.analyse(payload=payload, project_preferences={})

        index = PageIndex(await load_source_pages(self.documents, self.pages, run.project_id))
        kept, refused = self._anchor_all(outcome, requirements, index)
        written = self._write_findings(run, kept)
        asked = self._write_questions(run, outcome.questions, requirements)

        return self._finish(run, written, asked, refused, error=outcome.error, outcome=outcome)

    async def list_runs(self, project_id: uuid.UUID, *, limit: int = 20) -> Sequence[AnalysisRun]:
        await self._require_project(project_id, Permission.REQUIREMENT_READ)
        return await self.runs.list_for_project(project_id, limit=limit)

    async def get_run(self, run_id: uuid.UUID) -> AnalysisRun:
        run = await self.runs.get(run_id)
        if run is None:
            raise NotFoundError(f"Analysis run {run_id} was not found.")
        await self._require_project(run.project_id, Permission.REQUIREMENT_READ)
        return run

    async def latest_run(self, project_id: uuid.UUID) -> AnalysisRun | None:
        await self._require_project(project_id, Permission.REQUIREMENT_READ)
        return await self.runs.latest_for_project(project_id)

    # ----------------------------------------------------------- findings

    async def list_findings(
        self,
        run_id: uuid.UUID,
        *,
        kind: FindingKind | None = None,
        status: FindingStatus | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[Sequence[Finding], int, dict[str, int], dict[str, int]]:
        run = await self.get_run(run_id)
        items = await self.findings.list_for_run(
            run.id, kind=kind, status=status, limit=limit, offset=offset
        )
        total = await self.findings.count_for_run(run.id, kind=kind, status=status)
        return (
            items,
            total,
            await self.findings.count_by_kind(run.id),
            await self.findings.count_by_status(run.id),
        )

    async def get_finding(self, finding_id: uuid.UUID) -> Finding:
        """One finding and the requirements it is anchored to.

        Anchors are always loaded. A finding without them is the thing this
        phase exists to stop anyone seeing, so the read that could produce
        one does not exist.
        """
        finding = await self.findings.get_with_anchors(finding_id)
        if finding is None:
            raise NotFoundError(f"Finding {finding_id} was not found.")
        await self._require_project(finding.project_id, Permission.REQUIREMENT_READ)
        return finding

    async def get_question(self, question_id: uuid.UUID) -> ClarificationQuestion:
        question = await self.questions.get(question_id)
        if question is None:
            raise NotFoundError(f"Question {question_id} was not found.")
        await self._require_project(question.project_id, Permission.REQUIREMENT_READ)
        return question

    async def get_requirement(self, requirement_id: uuid.UUID) -> Requirement:
        """A requirement with its evidence — which a promoted one has none of.

        Here rather than borrowed from ``RequirementsService`` so promotion
        can serialise what it created without this service depending on
        that one. See :meth:`promote` for why the evidence list is empty
        and why that is the honest result.
        """
        requirement = await self.requirements.get_with_evidence(requirement_id)
        if requirement is None:
            raise NotFoundError(f"Requirement {requirement_id} was not found.")
        await self._require_project(requirement.project_id, Permission.REQUIREMENT_READ)
        return requirement

    async def accept(self, finding_id: uuid.UUID, *, note: str | None = None) -> Finding:
        """Agree with a finding. It stays on the list, marked."""
        return self._decide(await self._for_review(finding_id), FindingStatus.ACCEPTED, note)

    async def dismiss(self, finding_id: uuid.UUID, *, note: str | None = None) -> Finding:
        """Disagree with a finding.

        Dismissed rather than deleted. A run that produced six findings of
        which five were wrong is worth knowing about, and a reviewer who
        deletes what they disagree with leaves no trace of having looked.
        """
        return self._decide(await self._for_review(finding_id), FindingStatus.DISMISSED, note)

    # ---------------------------------------------------------- questions

    async def list_questions(
        self,
        run_id: uuid.UUID,
        *,
        status: QuestionStatus | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[Sequence[ClarificationQuestion], dict[str, int]]:
        run = await self.get_run(run_id)
        items = await self.questions.list_for_run(run.id, status=status, limit=limit, offset=offset)
        return items, await self.questions.count_by_status(run.id)

    async def answer(self, question_id: uuid.UUID, *, answer: str) -> ClarificationQuestion:
        """Record what a person said. Writes nothing else.

        In particular it does **not** create a requirement. The answer is a
        sentence somebody typed; a requirement is something the rest of the
        platform designs and generates code from. Promotion is the separate
        act that crosses that line, and it is deliberately a second click.
        """
        question = await self._question_for_review(question_id)

        cleaned = answer.strip()
        if not cleaned:
            raise ValidationError("An answer cannot be empty.")
        if question.status == QuestionStatus.PROMOTED:
            raise ValidationError(
                "This question's answer has already been promoted to a requirement. "
                "Edit that requirement instead."
            )

        question.answer = cleaned
        question.answered_by_id = self.context.user_id
        question.answered_at = datetime.now(UTC)
        question.status = QuestionStatus.ANSWERED.value

        self.audit.record(
            action="analysis.question.answered",
            resource_type="clarification_question",
            resource_id=str(question.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=self.correlation_id,
            # The answer text is not logged. It is project content, and
            # audit logs are read far more widely than projects are.
            detail={"project_id": str(question.project_id)},
        )
        await self.session.flush()
        return question

    async def dismiss_question(self, question_id: uuid.UUID) -> ClarificationQuestion:
        """Decide the question is not worth answering."""
        question = await self._question_for_review(question_id)
        if question.status == QuestionStatus.PROMOTED:
            raise ValidationError(
                "This question's answer has already been promoted to a requirement."
            )
        question.status = QuestionStatus.DISMISSED.value
        await self.session.flush()
        return question

    async def promote(self, question_id: uuid.UUID, *, statement: str | None = None) -> Requirement:
        """Turn an answered question into a requirement a person asserted.

        The requirement lands in the project's **current** extraction run,
        not in the one the analysis read: it is part of the working set a
        reviewer is looking at, and filing it against a historical run
        would hide it.

        It is ``PROPOSED``, never approved — promotion says "this belongs
        in the specification", approval says "and it is right", and those
        are two judgements. It carries ``source_engine = HUMAN``, which is
        the only honest answer to "which document says this?" and the
        marker Phase 8 needs to tell an asserted requirement from a sourced
        one.
        """
        question = await self._question_for_review(question_id)

        if question.status == QuestionStatus.PROMOTED:
            raise ValidationError(
                "This question's answer has already been promoted to a requirement."
            )
        if not question.answer:
            raise ValidationError(
                "This question has no answer yet. Answer it before promoting it to a requirement."
            )

        text = (statement or question.answer).strip()
        if not text:
            raise ValidationError("A requirement statement cannot be empty.")

        target = await self._latest_extraction(question.project_id)
        requirement = Requirement(
            organization_id=self.context.organization_id,
            project_id=question.project_id,
            run_id=target.id,
            ordinal=await self._next_ordinal(target),
            statement=text,
            original_statement=text,
            kind=RequirementKind.UNKNOWN.value,
            priority=RequirementPriority.UNKNOWN.value,
            status=RequirementStatus.PROPOSED.value,
            # No document says this. Saying so is the point.
            source_engine=RequirementSource.HUMAN.value,
        )
        self.session.add(requirement)
        await self.session.flush()

        question.status = QuestionStatus.PROMOTED.value
        question.promoted_requirement_id = requirement.id

        self.audit.record(
            action="analysis.question.promoted",
            resource_type="requirement",
            resource_id=str(requirement.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=self.correlation_id,
            detail={
                "project_id": str(question.project_id),
                "question_id": str(question.id),
                "run_id": str(target.id),
            },
        )
        await self.session.flush()
        return requirement

    # ----------------------------------------------------------- the work

    def _anchor_all(
        self,
        outcome: AnalysisOutcome,
        requirements: Sequence[Requirement],
        index: PageIndex,
    ) -> tuple[list[Anchored], list[Refused]]:
        """Apply the guard to every proposal. This is the phase's point.

        The map passed to :func:`anchor` holds **exactly** the requirements
        of the extraction run being analysed — not the project's, and
        certainly not every requirement this caller could see. A wider map
        is how a finding ends up anchored to another run, or another
        tenant's work.
        """
        views = {item.id: _view(item) for item in requirements}
        categories = {item.category for item in requirements if item.category}

        kept: list[Anchored] = []
        refused: list[Refused] = []
        for proposal in outcome.findings[:MAX_FINDINGS]:
            result = anchor(proposal, requirements=views, index=index, categories=tuple(categories))
            if isinstance(result, Anchored):
                kept.append(result)
            else:
                refused.append(result)
                logger.info(
                    "analysis.finding_refused",
                    kind=str(proposal.kind),
                    reason=result.reason,
                )
        return kept, refused

    def _write_findings(self, run: AnalysisRun, kept: Sequence[Anchored]) -> list[Finding]:
        written: list[Finding] = []

        for ordinal, item in enumerate(kept):
            proposal = item.proposal
            span = item.span
            finding = Finding(
                organization_id=run.organization_id,
                project_id=run.project_id,
                run_id=run.id,
                ordinal=ordinal,
                kind=proposal.kind.value,
                severity=_severity(proposal.severity).value,
                title=proposal.title.strip(),
                detail=proposal.detail.strip(),
                recommendation=proposal.recommendation,
                scope=proposal.scope,
                category=proposal.category,
                status=FindingStatus.OPEN.value,
                document_id=span.document_id if span else None,
                page_start=span.page_number if span else None,
                page_end=span.page_number if span else None,
                pagination_fidelity=span.pagination_fidelity if span else None,
                char_start=span.char_start if span else None,
                char_end=span.char_end if span else None,
                # The document's words, not the model's rendering of them.
                quote=span.quote if span else None,
            )
            self.session.add(finding)

            for requirement_id, external_ref in zip(
                item.requirement_ids, item.external_refs, strict=True
            ):
                finding.anchors.append(
                    FindingRequirement(
                        organization_id=run.organization_id,
                        requirement_id=requirement_id,
                        external_ref=external_ref or None,
                    )
                )
            written.append(finding)

        return written

    def _write_questions(
        self,
        run: AnalysisRun,
        proposed: Sequence[ProposedQuestion],
        requirements: Sequence[Requirement],
    ) -> list[ClarificationQuestion]:
        """Record the open questions, dropping any anchor that is not real.

        A question's anchor is optional, so an identifier that does not
        resolve costs the anchor rather than the question — the opposite of
        the rule for findings, and for a reason: a finding's claim depends
        on *which* requirements it is about, while a question stands on its
        own words.
        """
        known = {item.id for item in requirements}
        written: list[ClarificationQuestion] = []

        for ordinal, item in enumerate(proposed[:MAX_QUESTIONS]):
            text = item.question.strip()
            if not text:
                continue
            anchored = item.requirement_id if item.requirement_id in known else None
            question = ClarificationQuestion(
                organization_id=run.organization_id,
                project_id=run.project_id,
                run_id=run.id,
                ordinal=ordinal,
                question=text,
                why_it_matters=(item.why_it_matters or "").strip() or None,
                requirement_id=anchored,
                status=QuestionStatus.OPEN.value,
            )
            self.session.add(question)
            written.append(question)

        return written

    def _finish(
        self,
        run: AnalysisRun,
        findings: list[Finding],
        questions: list[ClarificationQuestion],
        refused: list[Refused],
        *,
        error: str | None,
        outcome: AnalysisOutcome | None = None,
    ) -> AnalysisSummary:
        run.status = self._status_for(error, findings, questions).value
        run.finished_at = datetime.now(UTC)
        run.error_message = error
        run.finding_count = len(findings)
        run.question_count = len(questions)
        run.unanchored_count = len(refused)

        if outcome is not None:
            run.used_gap_agent = outcome.used_gap_agent
            run.used_risk_agent = outcome.used_risk_agent
            run.model_id = outcome.model_id
            run.prompt_versions = dict(outcome.prompt_versions)

        logger.info(
            "analysis.run_finished",
            run_id=str(run.id),
            status=run.status,
            findings=run.finding_count,
            questions=run.question_count,
            unanchored=run.unanchored_count,
        )
        return AnalysisSummary(run=run, findings=findings, questions=questions, refused=refused)

    @staticmethod
    def _status_for(
        error: str | None,
        findings: Sequence[Finding],
        questions: Sequence[ClarificationQuestion],
    ) -> AnalysisRunStatus:
        """Succeeded, partial or failed — and *not analysed* counts as failed.

        A run that produced nothing because nothing read the requirements
        is reported as failed even though no exception was raised. "Zero
        findings" on a screen reads as "this specification is sound", and
        letting an unanalysed run say that is the same failure as showing
        an ungrounded requirement without its warning.
        """
        if error and not findings and not questions:
            return AnalysisRunStatus.FAILED
        if error:
            return AnalysisRunStatus.PARTIAL
        return AnalysisRunStatus.SUCCEEDED

    # ------------------------------------------------------------- guards

    async def _for_review(self, finding_id: uuid.UUID) -> Finding:
        finding = await self.findings.get_with_anchors(finding_id)
        if finding is None:
            raise NotFoundError(f"Finding {finding_id} was not found.")
        await self._require_project(finding.project_id, Permission.REQUIREMENT_REVIEW)
        return finding

    async def _question_for_review(self, question_id: uuid.UUID) -> ClarificationQuestion:
        question = await self.questions.get(question_id)
        if question is None:
            raise NotFoundError(f"Question {question_id} was not found.")
        await self._require_project(question.project_id, Permission.REQUIREMENT_REVIEW)
        return question

    def _decide(self, finding: Finding, status: FindingStatus, note: str | None) -> Finding:
        finding.status = status.value
        finding.reviewed_by_id = self.context.user_id
        finding.reviewed_at = datetime.now(UTC)
        finding.review_note = (note or "").strip() or None

        self.audit.record(
            action=f"analysis.finding.{status.value}",
            resource_type="finding",
            resource_id=str(finding.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=self.correlation_id,
            detail={"project_id": str(finding.project_id), "kind": finding.kind},
        )
        return finding

    async def _require_project(self, project_id: uuid.UUID, permission: Permission) -> Project:
        """Organisation permission, then the project-level narrowing.

        Same shape as ``RequirementsService._require_project``, and kept
        separate for the same reason that one is kept separate from the
        document service's: the three will diverge, and an abstraction over
        a coincidence costs more than the repetition.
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

    async def _latest_extraction(self, project_id: uuid.UUID) -> RequirementRun:
        run = await self.extraction_runs.latest_for_project(project_id)
        if run is None:
            raise ValidationError(NO_EXTRACTION)
        return run

    async def _requirements_of(self, run: RequirementRun) -> list[Requirement]:
        """The run's requirements, minus the ones nothing supports.

        ``UNRESOLVED`` entries are excluded on purpose. They are open
        questions the extractor could not source, and anchoring a finding
        to one would be reasoning about something that may not be in the
        documents at all — building an inference on top of an admitted
        unknown.
        """
        items = await self.requirements.list_for_project(
            run.project_id, run_id=run.id, limit=MAX_REQUIREMENTS
        )
        return [
            item
            for item in items
            if item.status not in (RequirementStatus.UNRESOLVED, RequirementStatus.REJECTED)
        ]

    async def _payload(
        self, run: RequirementRun, requirements: Sequence[Requirement]
    ) -> AnalysisInput:
        project = await self.projects.get(run.project_id)
        profile = run.brd_profile or {}
        objectives = profile.get("objectives") if isinstance(profile, dict) else None

        return AnalysisInput(
            requirements=tuple(_view(item) for item in requirements),
            objectives=tuple(str(item) for item in objectives or () if str(item).strip()),
            # The vocabulary a gap may claim an absence from: categories
            # requirements in this run actually carry, and nothing else.
            categories=tuple(sorted({item.category for item in requirements if item.category})),
            project_name=project.name if project else "",
        )

    async def _next_ordinal(self, run: RequirementRun) -> int:
        """One past the highest in the run, so the unique constraint holds."""
        existing = await self.requirements.count_for_project(run.project_id, run_id=run.id)
        items = await self.requirements.list_for_project(
            run.project_id, run_id=run.id, limit=max(existing, 1)
        )
        return max((item.ordinal for item in items), default=-1) + 1


def _view(requirement: Requirement) -> RequirementView:
    """One requirement, as an analyst sees it — statements, not ORM rows."""
    return RequirementView(
        requirement_id=requirement.id,
        external_ref=requirement.external_ref,
        statement=requirement.statement,
        kind=requirement.kind,
        category=requirement.category,
        priority=requirement.priority,
        status=requirement.status,
        acceptance_criteria=tuple(requirement.acceptance_criteria or ()),
        dependencies=tuple(requirement.dependencies or ()),
    )


def _severity(severity: FindingSeverity | str) -> FindingSeverity:
    """Tolerate a severity we do not recognise by recording it as unknown.

    An unrecognised value is not a reason to lose a finding, and
    ``UNKNOWN`` is a truthful place to put it — the same argument
    :class:`FindingSeverity` makes for having the member at all.
    """
    try:
        return FindingSeverity(severity)
    except ValueError:
        return FindingSeverity.UNKNOWN
