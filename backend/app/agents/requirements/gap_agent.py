"""Agent #5 — gap analysis.

Reads an extracted requirement set and reports what is wrong with the *set*
rather than with any one requirement: what is missing, what is too vague to
build, and what contradicts something else. It also asks the questions
whose answers the documents do not contain.

``REASONING`` rather than ``EXTRACTION``, per ``docs/AGENT_DESIGN.md``. The
difference is not bookkeeping: extraction is a copying task a cheap model
does well, and this is a judgement task where a cheap model produces
confident, generic output that costs a reviewer more time than it saves.

The containment is the one every agent reading uploaded text uses —
requirements sit in a delimited data region, delimiter breakouts are
neutralised, the prompt states the region is data, and no tools are bound
to the call.
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.base import Agent, AgentCall
from app.agents.requirements.analysis_payload import (
    render_categories,
    render_objectives,
    render_requirements,
)
from app.agents.requirements.analysis_schemas import GapAnalysis
from app.models.enums import TaskRole
from app.schemas.analysis import AnalysisInput

PROMPT_VERSION = "gap_analysis.v1"
SCHEMA_NAME = "gap_analysis"

_TASK = (
    "Report the conflicts, ambiguities and gaps in this requirement set, and "
    "the questions whose answers the documents do not contain. Empty lists are "
    "a correct answer for a sound set."
)
_SCOPE_RULE = (
    "A gap that names no requirement must set `scope` to one of the categories "
    "above, copied exactly. A gap that can do neither is not reportable."
)
_NO_SCOPE_RULE = (
    "This run recorded no categories, so every finding must name at least one requirement handle."
)
_OBJECTIVES_RULE = (
    "The objectives above are context for judging what this system is for. They "
    "are not a list you may set `scope` to."
)


class GapAnalysisAgent(Agent[GapAnalysis]):
    """Finds what the requirement set fails to say."""

    role = TaskRole.REASONING
    prompt_version = PROMPT_VERSION
    output_model = GapAnalysis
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
    """The whole human turn: data region, vocabulary, context, instruction."""
    sections = [render_requirements(payload.requirements)]

    categories = render_categories(payload.categories)
    sections.append(f"{categories}\n{_SCOPE_RULE}" if categories else _NO_SCOPE_RULE)

    objectives = render_objectives(payload.objectives)
    if objectives:
        sections.append(f"{objectives}\n{_OBJECTIVES_RULE}")

    sections.append(_TASK)
    return "\n\n".join(sections)
