"""The one thing the service sees: an extractor.

Behind this class sit the rule engine and two agents; in front of it sits
:class:`~app.schemas.extraction.RequirementExtractor`, a protocol with a
single method. The service does not know how many engines ran, which model
answered, or whether anything failed — it knows it was handed candidates,
unresolved items and possibly an error, which is everything it needs to
decide what to write down.

Order matters and is not arbitrary.

1. **Rules first, always.** They need no credentials and cannot fail, so
   whatever else happens there is already a grounded result to keep. Every
   later step either enriches that or is skipped.
2. **The BRD agent next**, if a model is configured. It may add
   requirements the conventions missed, and it reads the business context.
3. **The analysis agent last**, over the merged list, because classifying
   is cheaper and more accurate on a settled set than on each engine's
   output separately.

A failure at step 2 or 3 is recorded and the run continues. That is the
agent contract — failures are returned, not raised — and it is the
difference between "the provider timed out, here are the forty
requirements the rules found" and losing the lot.
"""

from __future__ import annotations

from app.agents.base import AgentOutcome
from app.agents.requirements import rules
from app.agents.requirements.analysis_agent import RequirementAnalysisAgent, batch_candidates
from app.agents.requirements.brd_agent import BrdExtractionAgent, batch_pages
from app.agents.requirements.merge import apply_analysis, merge_candidates, unmatched_analysis
from app.agents.requirements.schemas import (
    BrdExtraction,
    ExtractedRequirement,
    RequirementAnalysis,
    UnresolvedNote,
)
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.client import get_chat_model
from app.models.enums import RequirementSource, TaskRole
from app.schemas.extraction import (
    ExtractionOutcome,
    RequirementCandidate,
    SourcePage,
    UnresolvedItem,
)

logger = get_logger(__name__)

#: Reported when an agent step failed. Names the step, never the provider's
#: raw error: provider errors quote the prompt, and the prompt is document
#: content.
_BRD_FAILED = "The document-reading agent did not complete, so only rule-based extraction ran."
_ANALYSIS_FAILED = (
    "The classification agent did not complete, so requirements are unclassified where "
    "the rules could not tell."
)


class AgentRequirementExtractor:
    """Rules, then agents, merged — and honest about which parts ran."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        brd_agent: BrdExtractionAgent | None = None,
        analysis_agent: RequirementAnalysisAgent | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.brd_agent = brd_agent or BrdExtractionAgent(settings=self.settings)
        self.analysis_agent = analysis_agent or RequirementAnalysisAgent(settings=self.settings)

    async def extract(
        self,
        *,
        pages: list[SourcePage],
        project_preferences: dict[str, object] | None = None,
    ) -> ExtractionOutcome:
        preferences = dict(project_preferences or {})
        candidates, unresolved = rules.extract_candidates(pages)

        if not self._model_available(preferences):
            # A supported configuration, not a degraded one. Said plainly so
            # a reviewer knows the prose was never read by anything.
            logger.info("requirements.rules_only", pages=len(pages), found=len(candidates))
            return ExtractionOutcome(
                candidates=tuple(candidates),
                unresolved=tuple(unresolved),
                used_rules=True,
                used_model=False,
            )

        errors: list[str] = []
        profile: dict[str, object] = {}
        model_id = ""
        prompt_versions: dict[str, str] = {}

        candidates, profile, model_id, prompt_versions = await self._read_documents(
            pages, candidates, unresolved, preferences, errors, prompt_versions
        )
        candidates, model_id, prompt_versions = await self._classify(
            candidates, unresolved, preferences, errors, model_id, prompt_versions
        )

        return ExtractionOutcome(
            candidates=tuple(candidates),
            unresolved=tuple(unresolved),
            brd_profile=profile,
            used_rules=True,
            used_model=True,
            model_id=model_id or None,
            prompt_versions=prompt_versions,
            # Several steps can fail; the reviewer gets all of it, not the
            # first one.
            error=" ".join(errors) or None,
        )

    # ------------------------------------------------------------- steps

    async def _read_documents(
        self,
        pages: list[SourcePage],
        candidates: list[RequirementCandidate],
        unresolved: list[UnresolvedItem],
        preferences: dict[str, object],
        errors: list[str],
        prompt_versions: dict[str, str],
    ) -> tuple[list[RequirementCandidate], dict[str, object], str, dict[str, str]]:
        collected: dict[str, list[str]] = {
            "objectives": [],
            "stakeholders": [],
            "processes": [],
        }
        model_id = ""
        failures = 0
        batches = batch_pages(pages)

        for batch in batches:
            outcome: AgentOutcome[BrdExtraction] = await self.brd_agent.run(
                pages=batch, project_preferences=preferences
            )
            model_id = outcome.actual_model or model_id
            if outcome.prompt_version:
                prompt_versions["brd_extraction"] = outcome.prompt_version
            if outcome.result is None:
                failures += 1
                continue

            candidates = merge_candidates(
                candidates, [_as_candidate(item) for item in outcome.result.requirements]
            )
            unresolved.extend(_as_unresolved(note, "brd") for note in outcome.result.unresolved)
            _accumulate(collected, outcome.result)

        if failures:
            # Partial coverage is worse than none if nobody is told: a
            # reviewer would read a short list as a short specification.
            errors.append(
                _BRD_FAILED
                if failures == len(batches)
                else (
                    f"{failures} of {len(batches)} document sections could not be read by the "
                    "agent, so requirements from those sections may be missing."
                )
            )
        profile: dict[str, object] = dict(collected)
        return candidates, profile, model_id, prompt_versions

    async def _classify(
        self,
        candidates: list[RequirementCandidate],
        unresolved: list[UnresolvedItem],
        preferences: dict[str, object],
        errors: list[str],
        model_id: str,
        prompt_versions: dict[str, str],
    ) -> tuple[list[RequirementCandidate], str, dict[str, str]]:
        if not candidates:
            return candidates, model_id, prompt_versions

        failures = 0
        batches = batch_candidates(candidates)

        for batch in batches:
            outcome: AgentOutcome[RequirementAnalysis] = await self.analysis_agent.run(
                candidates=batch, project_preferences=preferences
            )
            model_id = outcome.actual_model or model_id
            if outcome.prompt_version:
                prompt_versions["requirement_analysis"] = outcome.prompt_version
            if outcome.result is None:
                failures += 1
                continue

            candidates = apply_analysis(candidates, outcome.result)
            unresolved.extend(
                _as_unresolved(note, "analysis") for note in outcome.result.unresolved
            )
            for orphan in unmatched_analysis(candidates, outcome.result):
                logger.info("requirements.analysis_unmatched", quote_chars=len(orphan.quote))

        if failures:
            errors.append(_ANALYSIS_FAILED)
        return candidates, model_id, prompt_versions

    # ------------------------------------------------------------- helpers

    def _model_available(self, preferences: dict[str, object]) -> bool:
        """Is there a real model behind the extraction role?

        Asked up front rather than discovered per call. Running two agents
        against the mock would produce a rules-shaped result labelled as
        having been read by a model, which is a worse answer than saying
        plainly that no model was configured.
        """
        handle = get_chat_model(
            TaskRole.EXTRACTION,
            settings=self.settings,
            project_preferences=preferences,
        )
        return not handle.is_mock


def _as_candidate(item: ExtractedRequirement) -> RequirementCandidate:
    """An agent's proposal, with no locator — it does not have offsets."""
    return RequirementCandidate(
        statement=item.statement,
        quote=item.quote,
        source=RequirementSource.MODEL,
        external_ref=item.external_ref,
        kind=item.kind,
        category=item.category,
        priority=item.priority,
        rationale=item.rationale,
        locator=None,
    )


def _as_unresolved(note: UnresolvedNote, stage: str) -> UnresolvedItem:
    return UnresolvedItem(
        note=note.note,
        reason=f"{note.reason} (reported during {stage})",
        quote=note.quote,
    )


def _accumulate(collected: dict[str, list[str]], result: BrdExtraction) -> None:
    """Union the business context across batches, preserving order."""
    for field, values in (
        ("objectives", result.objectives),
        ("stakeholders", result.stakeholders),
        ("processes", result.processes),
    ):
        existing = collected[field]
        for value in values:
            if value not in existing:
                existing.append(value)
