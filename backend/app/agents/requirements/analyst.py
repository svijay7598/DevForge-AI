"""The one thing the analysis service sees: an analyst.

Behind this class sit agents #5 and #6; in front of it sits
:class:`~app.schemas.analysis.RequirementAnalyst`, a protocol with a single
method. The service does not know how many agents ran, which model answered
or whether either failed — it is handed proposals, and it checks every one
of them against the real requirement set before writing anything down.

Three properties this module is responsible for, in order of importance.

**Handles are resolved here, and an unknown one is not forgiven.** The
agents reference requirements as ``R1``, ``R2`` — run-local labels this
module issues and this module alone can interpret. A reference it did not
issue resolves to a freshly generated identifier that cannot match any row,
so the anchoring check refuses the whole finding. The alternative —
dropping the unresolvable reference and keeping the rest — would turn "a
conflict between R2 and R9" into "a conflict involving R2", which is a
different and unexamined claim.

**Both agents run, and either may fail alone.** A provider outage during
risk analysis must not discard the gaps the other agent found. Errors
accumulate; the run comes back partial.

**An agent is never trusted about what exists.** Everything crossing this
boundary is a *proposal*. Display references are read back from our own
requirement records rather than from the reply, so a model that writes
``REQ-999`` beside handle ``R1`` cannot relabel REQ-010 in the UI.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence

from app.agents.base import AgentOutcome, _identify
from app.agents.requirements.analysis_payload import batch_requirements, handle_for
from app.agents.requirements.analysis_schemas import (
    GapAnalysis,
    ProposedClarification,
    ProposedIssue,
    ProposedRisk,
    RiskAnalysis,
)
from app.agents.requirements.gap_agent import GapAnalysisAgent
from app.agents.requirements.risk_agent import RiskAnalysisAgent
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.client import get_chat_model
from app.models.enums import FindingKind, TaskRole
from app.schemas.analysis import (
    AnalysisInput,
    AnalysisOutcome,
    ProposedFinding,
    ProposedQuestion,
    RequirementView,
)

logger = get_logger(__name__)

#: Said when the configured provider is the offline stand-in. It is not an
#: error in the usual sense -- nothing broke -- but an empty finding list
#: here means "nothing read this", and a reviewer who takes it to mean
#: "nothing is wrong" has been misled by silence. The run is reported as
#: having failed to analyse, which is what happened.
NO_MODEL = (
    "No reasoning model is configured, so nothing analysed these requirements. "
    "An empty result here means 'not analysed', not 'nothing found'."
)
#: Named by step, never by provider error text: provider errors quote the
#: prompt, and the prompt is requirement text out of an uploaded document.
GAP_FAILED = (
    "The gap analysis agent did not complete, so gaps, ambiguities and conflicts may be missing."
)
RISK_FAILED = "The risk analysis agent did not complete, so risks may be missing."


class AgentRequirementAnalyst:
    """Agents #5 and #6, with their references resolved and nothing trusted."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        gap_agent: GapAnalysisAgent | None = None,
        risk_agent: RiskAnalysisAgent | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.gap_agent = gap_agent or GapAnalysisAgent(settings=self.settings)
        self.risk_agent = risk_agent or RiskAnalysisAgent(settings=self.settings)

    async def analyse(
        self,
        *,
        payload: AnalysisInput,
        project_preferences: dict[str, object] | None = None,
    ) -> AnalysisOutcome:
        preferences = dict(project_preferences or {})
        handle = get_chat_model(
            TaskRole.REASONING, settings=self.settings, project_preferences=preferences
        )

        findings: list[ProposedFinding] = []
        questions: list[ProposedQuestion] = []
        errors: list[str] = []
        prompt_versions: dict[str, str] = {}
        used_gap = False
        used_risk = False

        # The agents run even against the stand-in. Nothing is spent, the
        # whole path -- build, invoke, parse, resolve, anchor -- is
        # exercised offline in every test, and the caveat below is what
        # stops the empty result reading as a clean bill of health.
        for batch in batch_requirements(payload.requirements):
            registry = {handle_for(position): view for position, view in enumerate(batch)}
            slice_ = _slice(payload, batch)

            gap = await self.gap_agent.run(payload=slice_, project_preferences=preferences)
            used_gap = used_gap or gap.result is not None
            _record_version(prompt_versions, "gap_analysis", gap)
            if gap.result is None:
                _note(errors, GAP_FAILED)
            else:
                findings.extend(_as_finding(issue, registry) for issue in gap.result.findings)
                questions.extend(_as_question(item, registry) for item in gap.result.questions)

            risk = await self.risk_agent.run(payload=slice_, project_preferences=preferences)
            used_risk = used_risk or risk.result is not None
            _record_version(prompt_versions, "risk_analysis", risk)
            if risk.result is None:
                _note(errors, RISK_FAILED)
            else:
                findings.extend(_as_risk(item, registry) for item in risk.result.risks)

        if handle.is_mock:
            # Deliberately first: it is the fact that explains the rest.
            errors.insert(0, NO_MODEL)
            logger.info("analysis.no_model", requirements=len(payload.requirements))

        return AnalysisOutcome(
            findings=tuple(findings),
            questions=tuple(questions),
            used_gap_agent=used_gap,
            used_risk_agent=used_risk,
            model_id=_identify(handle.actual_provider, handle.actual_model) or None,
            prompt_versions=prompt_versions,
            error=" ".join(errors) or None,
        )


# ----------------------------------------------------------------- mapping


def _slice(payload: AnalysisInput, batch: Sequence[RequirementView]) -> AnalysisInput:
    """One batch, with the whole run's vocabulary still attached.

    Categories and objectives are not narrowed to the batch: they describe
    the project, and a gap in a category none of *these* requirements
    happens to carry is exactly the gap worth reporting.
    """
    return AnalysisInput(
        requirements=tuple(batch),
        objectives=payload.objectives,
        categories=payload.categories,
        project_name=payload.project_name,
    )


def _as_finding(issue: ProposedIssue, registry: Mapping[str, RequirementView]) -> ProposedFinding:
    ids, refs = _resolve(issue.requirement_refs, registry)
    return ProposedFinding(
        kind=FindingKind(issue.kind),
        title=issue.title.strip(),
        detail=issue.detail.strip(),
        requirement_ids=ids,
        external_refs=refs,
        severity=issue.severity,
        recommendation=_clean(issue.recommendation),
        scope=_clean(issue.scope),
        quote=_clean(issue.quote),
    )


def _as_risk(risk: ProposedRisk, registry: Mapping[str, RequirementView]) -> ProposedFinding:
    """A risk, as a finding.

    ``mitigation`` becomes ``recommendation``: the two say the same thing
    for a reviewer, and one column means one place in the UI rather than a
    kind-dependent field nobody remembers to render.
    """
    ids, refs = _resolve(risk.requirement_refs, registry)
    return ProposedFinding(
        kind=FindingKind.RISK,
        title=risk.title.strip(),
        detail=risk.detail.strip(),
        requirement_ids=ids,
        external_refs=refs,
        severity=risk.severity,
        recommendation=_clean(risk.mitigation),
        category=_clean(risk.category),
    )


def _as_question(
    item: ProposedClarification, registry: Mapping[str, RequirementView]
) -> ProposedQuestion:
    """A clarification, anchored to a requirement only if one resolves.

    An unknown handle here drops the anchor rather than refusing the
    question, which is the opposite of the rule for findings — and
    deliberately so. A finding's claim depends on *which* requirements it
    is about; a question stands on its own words, and the questions most
    worth asking are about what is not in the documents at all.
    """
    anchored = registry.get(item.requirement_ref or "")
    return ProposedQuestion(
        question=item.question.strip(),
        why_it_matters=_clean(item.why_it_matters),
        requirement_id=anchored.requirement_id if anchored else None,
    )


def _resolve(
    refs: Sequence[str], registry: Mapping[str, RequirementView]
) -> tuple[tuple[uuid.UUID, ...], tuple[str, ...]]:
    """Handles to identifiers. An unknown handle poisons the finding.

    It resolves to a fresh random identifier, which no requirement row can
    carry, so ``app/services/anchoring.py`` refuses the finding under
    ``REASON_UNKNOWN_REQUIREMENT``. Returning the resolvable subset instead
    would silently restate the model's claim as one it did not make.

    Display references come from our own records. The model's handles are
    carried back only so a refused finding can be read in a log.
    """
    ids: list[uuid.UUID] = []
    seen: list[str] = []
    for ref in refs:
        label = ref.strip()
        if label in seen:
            continue
        seen.append(label)
        view = registry.get(label)
        if view is None:
            logger.info("analysis.unknown_handle", handle=label[:20])
            ids.append(uuid.uuid4())
        else:
            ids.append(view.requirement_id)
    return tuple(ids), tuple(seen)


def _clean(value: str | None) -> str | None:
    """Blank is absent. A column of empty strings is a column of lies."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _note(errors: list[str], message: str) -> None:
    """One message per failing step, however many batches hit it."""
    if message not in errors:
        errors.append(message)


def _record_version(
    versions: dict[str, str],
    key: str,
    outcome: AgentOutcome[GapAnalysis] | AgentOutcome[RiskAnalysis],
) -> None:
    if outcome.prompt_version:
        versions[key] = outcome.prompt_version
