"""Requirement extraction, grounding and review.

The division is the one import contract C3 demands and, again, the one the
design wanted anyway. Everything that decides *who may ask*, *what counts as
evidence* and *what gets written down* is here. Everything that reads prose
lives behind :class:`~app.schemas.extraction.RequirementExtractor`, is
injected from the API layer, and is replaced by a short fake in tests — so
authorisation, isolation, grounding and the review state machine are all
exercised with no credentials, no network and no model.

The invariant this module exists to maintain, stated once:

    **Every requirement traces to something outside the model: either an
    evidence row naming the document, page and verbatim span it came from,
    or a named person who asserted it.**

Nothing else in the system enforces that. An extractor can propose whatever
it likes; this is where a proposal either earns a citation or is filed as an
unresolved question for a person. ``UNRESOLVED`` rows are kept rather than
dropped on purpose — a list that silently omits what the system could not
source is a list that reads as more complete than it is, which is the
expensive failure ``docs/AGENT_DESIGN.md`` warns about.

The second half of that invariant is Phase 6b's. A clarification answer
promoted to a requirement has no document behind it and cannot have an
evidence row — ``requirement_evidence.document_id`` is not nullable, and
inventing a span for it would be exactly the laundering this module exists
to prevent. It carries ``source_engine = HUMAN`` instead, which is a
stronger provenance than a citation, not a weaker one: a person put their
name to it. That is the only case in which a requirement may be approved
with no evidence rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger
from app.models.document import Document
from app.models.enums import (
    Permission,
    ProjectRole,
    RequirementKind,
    RequirementPriority,
    RequirementRunStatus,
    RequirementSource,
    RequirementStatus,
)
from app.models.project import Project
from app.models.requirement import Requirement, RequirementEvidence, RequirementRun
from app.repositories.audit_repository import AuditRepository
from app.repositories.document_repository import (
    DocumentPageRepository,
    DocumentRepository,
)
from app.repositories.project_repository import ProjectMemberRepository, ProjectRepository
from app.repositories.requirement_repository import (
    RequirementRepository,
    RequirementRunRepository,
)
from app.schemas.extraction import (
    ExtractionOutcome,
    RequirementCandidate,
    RequirementExtractor,
    SourcePage,
    UnresolvedItem,
)
from app.services.authorization import AuthContext
from app.services.grounding import MIN_QUOTE_CHARS as MIN_GROUNDING_CHARS
from app.services.grounding import (
    REASON_NOT_FOUND,
    REASON_TOO_SHORT,
    GroundedSpan,
    PageIndex,
)
from app.services.source_pages import load_source_pages, readable_documents
from app.utils.text import normalise_for_match

logger = get_logger(__name__)

#: Documents read in one run.
MAX_DOCUMENTS_PER_RUN = 200

#: Pages read in one run. A bound exists because a run holds its pages in
#: memory to ground against them, and because an unbounded run is an
#: unbounded bill. Exceeded, the run reports what it covered rather than
#: silently truncating.
MAX_PAGES_PER_RUN = 1200

#: Requirements one run may write. A model looping on a malformed document
#: should hit a ceiling and be reported, not fill a table.
MAX_REQUIREMENTS_PER_RUN = 1000

#: Shown when a run has nothing to read. Phrased to distinguish "no
#: documents" from "documents that failed to process", because the two need
#: different actions from the user.
NO_DOCUMENTS = (
    "This project has no processed documents to read. Upload a requirements document "
    "and wait for it to finish processing, then start a run."
)


@dataclass(frozen=True, slots=True)
class RunSummary:
    """A completed run and the counts a reviewer reads first."""

    run: RequirementRun
    requirements: list[Requirement]

    @property
    def grounded(self) -> int:
        return sum(1 for item in self.requirements if item.status != RequirementStatus.UNRESOLVED)


class RequirementsService:
    def __init__(
        self,
        session: AsyncSession,
        context: AuthContext,
        *,
        extractor: RequirementExtractor | None = None,
        correlation_id: str | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self.extractor = extractor
        self.correlation_id = correlation_id

        organization_id = context.organization_id
        self.projects = ProjectRepository(session, organization_id)
        # Not tenant-scoped: membership rows carry no organization_id, and
        # the project they point at has already been resolved through a
        # scoped repository before this is consulted.
        self.project_members = ProjectMemberRepository(session)
        self.documents = DocumentRepository(session, organization_id)
        self.pages = DocumentPageRepository(session, organization_id)
        self.runs = RequirementRunRepository(session, organization_id)
        self.requirements = RequirementRepository(session, organization_id)
        self.audit = AuditRepository(session)

    # --------------------------------------------------------------- runs

    async def start_run(self, project_id: uuid.UUID) -> RequirementRun:
        """Queue an extraction run. Does not do the work.

        Refuses a second concurrent run over the same project. Two runs
        would each read every page and each write a full set of
        requirements — twice the cost to produce a duplicate list that a
        reviewer then has to tell apart.
        """
        await self._require_project(project_id, Permission.REQUIREMENT_EXTRACT)

        active = await self.runs.active_for_project(project_id)
        if active is not None:
            raise ConflictError(
                "An extraction run is already in progress for this project. "
                "Wait for it to finish before starting another."
            )

        documents = await self._readable_documents(project_id)
        if not documents:
            raise ValidationError(NO_DOCUMENTS)

        run = RequirementRun(
            organization_id=self.context.organization_id,
            project_id=project_id,
            status=RequirementRunStatus.QUEUED.value,
            document_count=len(documents),
            requested_by_id=self.context.user_id,
        )
        self.runs.add(run)
        await self.runs.flush()

        self.audit.record(
            action="requirements.run.started",
            resource_type="requirement_run",
            resource_id=str(run.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=self.correlation_id,
            detail={"project_id": str(project_id), "documents": len(documents)},
        )
        return run

    async def execute_run(self, run_id: uuid.UUID) -> RunSummary:
        """Do the reading, the grounding and the writing.

        Called from the worker, never from a request. Returns a summary
        rather than raising on an extraction failure: the run row carries
        the status, and a partial result is a real outcome worth keeping.
        """
        if self.extractor is None:
            raise ValidationError("No requirement extractor is configured.")

        run = await self.runs.get(run_id)
        if run is None:
            raise NotFoundError(f"Extraction run {run_id} was not found.")

        run.status = RequirementRunStatus.RUNNING.value
        run.started_at = datetime.now(UTC)
        await self.session.flush()

        pages = await self._load_pages(run.project_id)
        if not pages:
            return self._finish(run, [], error=NO_DOCUMENTS, status=RequirementRunStatus.FAILED)

        preferences: dict[str, object] = {}
        outcome = await self.extractor.extract(pages=pages, project_preferences=preferences)

        decided = await self._previous_decisions(run)
        written = self._write(run, outcome, pages, decided)
        status = self._status_for(outcome, written)
        return self._finish(run, written, error=outcome.error, status=status, outcome=outcome)

    async def list_runs(
        self, project_id: uuid.UUID, *, limit: int = 20
    ) -> Sequence[RequirementRun]:
        await self._require_project(project_id, Permission.REQUIREMENT_READ)
        return await self.runs.list_for_project(project_id, limit=limit)

    async def get_run(self, run_id: uuid.UUID) -> RequirementRun:
        run = await self.runs.get(run_id)
        if run is None:
            raise NotFoundError(f"Extraction run {run_id} was not found.")
        await self._require_project(run.project_id, Permission.REQUIREMENT_READ)
        return run

    # ------------------------------------------------------- requirements

    async def list_requirements(
        self,
        project_id: uuid.UUID,
        *,
        status: RequirementStatus | None = None,
        kind: RequirementKind | None = None,
        run_id: uuid.UUID | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[Sequence[Requirement], int, dict[str, int]]:
        await self._require_project(project_id, Permission.REQUIREMENT_READ)

        # A project's requirements are the ones its most recent run produced.
        #
        # Without this, a second extraction appends rather than replaces: the
        # reviewer is shown REQ-010 twice -- once approved, once freshly
        # proposed -- and has no way to tell which list is current. Earlier
        # runs stay readable, but only by asking for one by id, because that
        # is a deliberate look at history rather than the working list.
        scope = run_id
        if scope is None:
            latest = await self.runs.latest_for_project(project_id)
            if latest is None:
                return [], 0, {}
            scope = latest.id

        items = await self.requirements.list_for_project(
            project_id, status=status, kind=kind, run_id=scope, limit=limit, offset=offset
        )
        total = await self.requirements.count_for_project(
            project_id, status=status, kind=kind, run_id=scope
        )
        counts = await self.requirements.count_by_status(project_id, run_id=scope)
        return items, total, counts

    async def get_requirement(self, requirement_id: uuid.UUID) -> Requirement:
        requirement = await self.requirements.get_with_evidence(requirement_id)
        if requirement is None:
            raise NotFoundError(f"Requirement {requirement_id} was not found.")
        await self._require_project(requirement.project_id, Permission.REQUIREMENT_READ)
        return requirement

    # ------------------------------------------------------------- review

    async def approve(self, requirement_id: uuid.UUID, *, note: str | None = None) -> Requirement:
        """Accept a requirement. Only ever one that is grounded.

        An ``UNRESOLVED`` entry cannot be approved. It records something the
        system noticed and could not source, and approving it would turn an
        open question into an authorised requirement that later phases
        generate architecture and code from — the precise path by which an
        invention becomes a feature.
        """
        requirement = await self._for_review(requirement_id)

        if requirement.status == RequirementStatus.UNRESOLVED:
            raise ValidationError(
                "This entry is unresolved: nothing in the documents was found to support it. "
                "It cannot be approved. Resolve it in the source document and run extraction "
                "again, or reject it."
            )
        if not requirement.evidence and requirement.source_engine != RequirementSource.HUMAN:
            raise ValidationError(
                "This requirement has no supporting evidence recorded and cannot be approved."
            )

        return self._decide(requirement, RequirementStatus.APPROVED, note)

    async def reject(self, requirement_id: uuid.UUID, *, note: str | None = None) -> Requirement:
        """Dismiss a requirement. Allowed from any status, including unresolved."""
        requirement = await self._for_review(requirement_id)
        return self._decide(requirement, RequirementStatus.REJECTED, note)

    async def edit(
        self,
        requirement_id: uuid.UUID,
        *,
        statement: str | None = None,
        kind: RequirementKind | None = None,
        priority: RequirementPriority | None = None,
        category: str | None = None,
        acceptance_criteria: list[str] | None = None,
    ) -> Requirement:
        """Amend a requirement, keeping what the extractor produced.

        ``original_statement`` is never touched, so the evidence span —
        which was verified against the *original* text — stays meaningful. A
        reviewer can always see what the document said next to what the
        requirement now says.

        An edit to an already-approved requirement returns it to
        ``PROPOSED``. The approval was given for different words; carrying
        it over would silently extend a human decision to text that human
        never read.
        """
        requirement = await self._for_review(requirement_id)

        if statement is not None:
            cleaned = statement.strip()
            if not cleaned:
                raise ValidationError("A requirement statement cannot be empty.")
            requirement.statement = cleaned
        if kind is not None:
            requirement.kind = kind.value
        if priority is not None:
            requirement.priority = priority.value
        if category is not None:
            requirement.category = category.strip() or None
        if acceptance_criteria is not None:
            requirement.acceptance_criteria = [
                criterion.strip() for criterion in acceptance_criteria if criterion.strip()
            ]

        changed = [
            name
            for name, value in (
                ("statement", statement),
                ("kind", kind),
                ("priority", priority),
                ("category", category),
                ("acceptance_criteria", acceptance_criteria),
            )
            if value is not None
        ]
        requirement.edited_at = datetime.now(UTC)
        if requirement.status == RequirementStatus.APPROVED:
            requirement.status = RequirementStatus.PROPOSED.value
            requirement.reviewed_by_id = None
            requirement.reviewed_at = None

        self.audit.record(
            action="requirements.edited",
            resource_type="requirement",
            resource_id=str(requirement.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=self.correlation_id,
            # The requirement text itself is not logged: it is document
            # content, and audit logs are read far more widely than
            # documents are.
            detail={"project_id": str(requirement.project_id), "fields": changed},
        )
        await self.session.flush()
        return requirement

    # --------------------------------------------------------- extraction

    def _write(
        self,
        run: RequirementRun,
        outcome: ExtractionOutcome,
        pages: list[SourcePage],
        decided: Mapping[str, Requirement] | None = None,
    ) -> list[Requirement]:
        """Ground every candidate, then persist. This is the guard.

        A candidate whose quote is found becomes a requirement with an
        evidence row. One whose quote is not found becomes an ``UNRESOLVED``
        entry naming that as the reason. Nothing is written without one
        outcome or the other, and nothing is quietly discarded.
        """
        index = PageIndex(pages)
        written: list[Requirement] = []
        ordinal = 0

        for candidate in outcome.candidates[:MAX_REQUIREMENTS_PER_RUN]:
            span = index.ground(candidate.quote, candidate.locator)
            requirement = self._requirement(run, candidate, ordinal, span)
            _carry_forward(requirement, (decided or {}).get(_match_key(requirement)))
            written.append(requirement)
            ordinal += 1

        for item in outcome.unresolved[: MAX_REQUIREMENTS_PER_RUN - len(written)]:
            written.append(self._unresolved(run, item, ordinal, index))
            ordinal += 1

        return written

    def _requirement(
        self,
        run: RequirementRun,
        candidate: RequirementCandidate,
        ordinal: int,
        span: GroundedSpan | None,
    ) -> Requirement:
        grounded = span is not None
        statement = candidate.statement.strip() or candidate.quote.strip()

        requirement = Requirement(
            organization_id=run.organization_id,
            project_id=run.project_id,
            run_id=run.id,
            ordinal=ordinal,
            external_ref=candidate.external_ref,
            statement=statement,
            original_statement=statement,
            kind=candidate.kind.value,
            category=candidate.category,
            priority=candidate.priority.value,
            status=(
                RequirementStatus.PROPOSED.value if grounded else RequirementStatus.UNRESOLVED.value
            ),
            source_engine=candidate.source.value,
            confidence=candidate.confidence,
            acceptance_criteria=list(candidate.acceptance_criteria),
            dependencies=list(candidate.dependencies),
            unresolved_reason=None if grounded else _why_ungrounded(candidate),
        )
        self.session.add(requirement)

        if span is not None:
            requirement.evidence.append(_evidence(run.organization_id, span))
        return requirement

    def _unresolved(
        self,
        run: RequirementRun,
        item: UnresolvedItem,
        ordinal: int,
        index: PageIndex,
    ) -> Requirement:
        """An open question, recorded as one.

        Status is ``UNRESOLVED`` regardless of whether its quote grounds.
        Evidence is attached when it does — knowing *where* the system got
        confused is most of what a reviewer needs — but a grounded quote
        does not promote an open question into a requirement.
        """
        statement = item.note.strip() or "An unresolved point was recorded."
        requirement = Requirement(
            organization_id=run.organization_id,
            project_id=run.project_id,
            run_id=run.id,
            ordinal=ordinal,
            statement=statement,
            original_statement=statement,
            kind=RequirementKind.UNKNOWN.value,
            priority=RequirementPriority.UNKNOWN.value,
            status=RequirementStatus.UNRESOLVED.value,
            source_engine=RequirementSource.RULE.value,
            unresolved_reason=item.reason.strip() or "No reason was given.",
        )
        self.session.add(requirement)

        if item.quote:
            span = index.ground(item.quote)
            if span is not None:
                requirement.evidence.append(_evidence(run.organization_id, span))
        return requirement

    async def _previous_decisions(self, run: RequirementRun) -> dict[str, Requirement]:
        """Decisions from the run before this one, keyed by statement.

        Keyed on the *text*, normalised the same way grounding and merging
        normalise it, rather than on ``external_ref``. That is the whole
        decision: matching on REQ-010 would carry an approval across
        exactly the rewording where it should not survive, because the
        reviewer approved a sentence, not a number.

        Only ``APPROVED`` and ``REJECTED`` are carried. A rejection is a
        decision about the same sentence and re-proposing it makes the
        reviewer redo work they have done. ``UNRESOLVED`` is never carried:
        it is a property of the run, recomputed every time.
        """
        recent = await self.runs.list_for_project(run.project_id, limit=2)
        previous = next((item for item in recent if item.id != run.id), None)
        if previous is None:
            return {}

        earlier = await self.requirements.list_for_project(
            previous.project_id, run_id=previous.id, limit=MAX_REQUIREMENTS_PER_RUN
        )
        decided: dict[str, Requirement] = {}
        for item in earlier:
            if item.status not in (RequirementStatus.APPROVED, RequirementStatus.REJECTED):
                continue
            # First wins: a document stating the same sentence twice gets
            # one decision, not whichever copy happened to be read last.
            decided.setdefault(_match_key(item), item)
        return decided

    def _finish(
        self,
        run: RequirementRun,
        written: list[Requirement],
        *,
        error: str | None,
        status: RequirementRunStatus,
        outcome: ExtractionOutcome | None = None,
    ) -> RunSummary:
        unresolved = [item for item in written if item.status == RequirementStatus.UNRESOLVED]
        ungrounded = [
            item
            for item in unresolved
            if item.unresolved_reason in (REASON_NOT_FOUND, REASON_TOO_SHORT)
        ]

        run.status = status.value
        run.finished_at = datetime.now(UTC)
        run.error_message = error
        run.requirement_count = len(written) - len(unresolved)
        run.unresolved_count = len(unresolved)
        run.ungrounded_count = len(ungrounded)

        if outcome is not None:
            run.used_rules = outcome.used_rules
            run.used_model = outcome.used_model
            run.model_id = outcome.model_id
            run.prompt_versions = dict(outcome.prompt_versions)
            run.brd_profile = dict(outcome.brd_profile)

        logger.info(
            "requirements.run_finished",
            run_id=str(run.id),
            status=status.value,
            requirements=run.requirement_count,
            unresolved=run.unresolved_count,
            ungrounded=run.ungrounded_count,
            used_model=run.used_model,
        )
        return RunSummary(run=run, requirements=written)

    @staticmethod
    def _status_for(outcome: ExtractionOutcome, written: list[Requirement]) -> RequirementRunStatus:
        if outcome.error and not written:
            return RequirementRunStatus.FAILED
        if outcome.error:
            return RequirementRunStatus.PARTIAL
        return RequirementRunStatus.SUCCEEDED

    # ------------------------------------------------------------- guards

    async def _for_review(self, requirement_id: uuid.UUID) -> Requirement:
        requirement = await self.requirements.get_with_evidence(requirement_id)
        if requirement is None:
            raise NotFoundError(f"Requirement {requirement_id} was not found.")
        await self._require_project(requirement.project_id, Permission.REQUIREMENT_REVIEW)
        return requirement

    def _decide(
        self, requirement: Requirement, status: RequirementStatus, note: str | None
    ) -> Requirement:
        requirement.status = status.value
        requirement.reviewed_by_id = self.context.user_id
        requirement.reviewed_at = datetime.now(UTC)
        requirement.review_note = (note or "").strip() or None

        self.audit.record(
            action=f"requirements.{status.value}",
            resource_type="requirement",
            resource_id=str(requirement.id),
            organization_id=self.context.organization_id,
            actor_user_id=self.context.user_id,
            correlation_id=self.correlation_id,
            detail={
                "project_id": str(requirement.project_id),
                "external_ref": requirement.external_ref,
            },
        )
        return requirement

    async def _require_project(self, project_id: uuid.UUID, permission: Permission) -> Project:
        """Organisation permission, then the project-level narrowing.

        Same shape as ``RagService._require_project`` and
        ``DocumentService._require_project``, kept separate for the same
        reason they are kept separate from each other: the three will
        diverge, and an abstraction over a coincidence costs more than the
        repetition.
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

    async def _readable_documents(self, project_id: uuid.UUID) -> list[Document]:
        return await readable_documents(self.documents, project_id, limit=MAX_DOCUMENTS_PER_RUN)

    async def _load_pages(self, project_id: uuid.UUID) -> list[SourcePage]:
        return await load_source_pages(
            self.documents, self.pages, project_id, max_pages=MAX_PAGES_PER_RUN
        )


def _match_key(requirement: Requirement) -> str:
    """What makes two requirements "the same requirement" across runs.

    The extractor's own words, normalised. ``original_statement`` rather
    than ``statement`` so a reviewer's edit does not detach a requirement
    from the sentence the document actually contains.
    """
    return normalise_for_match(requirement.original_statement)


def _carry_forward(requirement: Requirement, previous: Requirement | None) -> None:
    """Inherit a decision already made about this exact sentence.

    Three properties, each deliberate:

    * **Only unchanged text carries.** A reworded requirement is a
      different requirement and comes back ``PROPOSED``.
    * **The reviewer and the date carry too.** An approval shown as though
      it were made this run is the same class of dishonesty as an
      ungrounded requirement — so the original name and timestamp travel
      with it, and ``carried_from_id`` lets the screen say "carried
      forward" rather than implying somebody looked at this today.
    * **Nothing carries onto an unresolved entry.** It was not sourced this
      time; an old approval cannot vouch for that.
    """
    if previous is None or requirement.status == RequirementStatus.UNRESOLVED:
        return
    requirement.status = previous.status
    requirement.reviewed_by_id = previous.reviewed_by_id
    requirement.reviewed_at = previous.reviewed_at
    requirement.review_note = previous.review_note
    requirement.carried_from_id = previous.id


def _evidence(organization_id: uuid.UUID, span: GroundedSpan) -> RequirementEvidence:
    return RequirementEvidence(
        organization_id=organization_id,
        document_id=span.document_id,
        page_start=span.page_number,
        page_end=span.page_number,
        pagination_fidelity=span.pagination_fidelity,
        char_start=span.char_start,
        char_end=span.char_end,
        quote=span.quote,
    )


def _why_ungrounded(candidate: RequirementCandidate) -> str:
    """Which grounding failure this was, in words for a reviewer."""
    if len(" ".join(candidate.quote.split())) < MIN_GROUNDING_CHARS:
        return REASON_TOO_SHORT
    return REASON_NOT_FOUND
