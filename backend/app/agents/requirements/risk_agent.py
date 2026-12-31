"""Agent #6 — risk analysis.

Reads the same requirement set agent #5 reads, and answers a different
question: not "what is wrong with this specification?" but "what about
building this will hurt later?". Storing card numbers is not a gap, an
ambiguity or a conflict — the requirement may be perfectly clear, perfectly
complete, and still the thing a reviewer most needs to see before work
starts.

Separate from #5 rather than one agent with four output lists, because the
two want different instructions. A prompt that asks for both produces risk
framed as gap ("the requirements do not mention encryption") when the
useful statement is the risk ("storing card numbers requires PCI scope that
nothing here plans for"). ``docs/AGENT_DESIGN.md`` splits them for this
reason; so does this module.

No quote is demanded. A risk is a judgement *about* a requirement, not a
claim about its wording, and requiring a quote would only teach the model
to attach a decorative one. The anchor is the requirement itself: a risk
that names none is an opinion about the industry and is refused by
``app/services/anchoring.py``.
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.base import Agent, AgentCall
from app.agents.requirements.analysis_payload import render_objectives, render_requirements
from app.agents.requirements.analysis_schemas import RiskAnalysis
from app.models.enums import TaskRole
from app.schemas.analysis import AnalysisInput

PROMPT_VERSION = "risk_analysis.v1"
SCHEMA_NAME = "risk_analysis"

_TASK = (
    "Report the risks these requirements carry. Every risk must name the "
    "handles of the requirements that carry it. An empty list is a correct "
    "answer for a set that carries no notable risk."
)
_OBJECTIVES_RULE = (
    "The objectives above are context for judging what matters here. A risk is "
    "still about requirements, not about the objectives."
)


class RiskAnalysisAgent(Agent[RiskAnalysis]):
    """Finds what building this requirement set will cost later."""

    role = TaskRole.REASONING
    prompt_version = PROMPT_VERSION
    output_model = RiskAnalysis
    schema_name = SCHEMA_NAME

    @property
    def prompt_directory(self) -> str:
        return str(Path(__file__).parent / "prompts")

    def build(self, **kwargs: object) -> AgentCall:
        payload = kwargs["payload"]
        if not isinstance(payload, AnalysisInput):
            raise TypeError("payload must be an AnalysisInput.")
        return AgentCall(
            messages=[
                SystemMessage(content=self.system_prompt),
                HumanMessage(content=render_request(payload)),
            ],
            metadata={"requirements": str(len(payload.requirements))},
        )


def render_request(payload: AnalysisInput) -> str:
    """The whole human turn.

    No category vocabulary: a risk's ``category`` is its own taxonomy
    (security, performance, operational...) and is advisory, not an anchor.
    The anchor is ``requirement_refs``, which the set above defines.
    """
    sections = [render_requirements(payload.requirements)]

    objectives = render_objectives(payload.objectives)
    if objectives:
        sections.append(f"{objectives}\n{_OBJECTIVES_RULE}")

    sections.append(_TASK)
    return "\n\n".join(sections)
