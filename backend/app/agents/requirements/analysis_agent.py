"""Agent #3 — requirement analysis.

Takes requirements that have already been found and says what sort they
are, what would demonstrate each is met, and what each depends on. It is
given statements rather than whole pages: it is classifying, not searching,
and handing it the document again would invite it to find more requirements
— which is agent #2's job and would make the two indistinguishable in the
provenance record.

Items are matched back to their inputs by quote. Not by index: an index
invites an off-by-one that silently attaches one requirement's acceptance
criteria to a different requirement, and that is the kind of error nobody
finds by reading the output.
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.base import Agent, AgentCall
from app.agents.requirements.brd_agent import sanitise
from app.agents.requirements.schemas import RequirementAnalysis
from app.models.enums import TaskRole
from app.schemas.extraction import RequirementCandidate

PROMPT_VERSION = "requirement_analysis.v1"
SCHEMA_NAME = "requirement_analysis"

#: Requirements classified per call. Classification is cheap per item but
#: the reply grows with it, and a reply that overruns the output budget is
#: truncated JSON -- which fails validation and loses the whole batch.
MAX_BATCH_ITEMS = 25


class RequirementAnalysisAgent(Agent[RequirementAnalysis]):
    """Classifies requirements and proposes checkable acceptance criteria."""

    role = TaskRole.CLASSIFICATION
    prompt_version = PROMPT_VERSION
    output_model = RequirementAnalysis
    schema_name = SCHEMA_NAME

    @property
    def prompt_directory(self) -> str:
        return str(Path(__file__).parent / "prompts")

    def build(self, **kwargs: object) -> AgentCall:
        candidates = kwargs["candidates"]
        if not isinstance(candidates, list):
            raise TypeError("candidates must be a list of RequirementCandidate.")
        return AgentCall(
            messages=[
                SystemMessage(content=self.system_prompt),
                HumanMessage(
                    content=(
                        f"{render_candidates(candidates)}\n\n"
                        "Classify each requirement above. Copy its quote unchanged into "
                        "your answer so the analysis can be matched back to it."
                    )
                ),
            ],
            metadata={"candidates": str(len(candidates))},
        )


def render_candidates(candidates: list[RequirementCandidate]) -> str:
    """The data region: each candidate, delimited and neutralised."""
    blocks = [
        (
            f'<requirement index="{position}">\n'
            f"<statement>{sanitise(candidate.statement)}</statement>\n"
            f"<quote>{sanitise(candidate.quote)}</quote>\n"
            "</requirement>"
        )
        for position, candidate in enumerate(candidates, start=1)
    ]
    return "<requirements>\n" + "\n\n".join(blocks) + "\n</requirements>"


def batch_candidates(
    candidates: list[RequirementCandidate], *, size: int = MAX_BATCH_ITEMS
) -> list[list[RequirementCandidate]]:
    """Split into calls, preserving order."""
    return [candidates[start : start + size] for start in range(0, len(candidates), size)]
