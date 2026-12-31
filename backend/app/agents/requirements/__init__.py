"""Requirement intelligence agents.

Agents #2, #3, #5 and #6 of the twelve in ``docs/AGENT_DESIGN.md``, plus the
deterministic rule engine that lets extraction work with no credentials at
all, and the two composites the service layer actually depends on.

Two phases, two questions. Phase 6a asks *what do the documents say?* and
answers it with :class:`AgentRequirementExtractor`. Phase 6b asks *what do
they fail to say?* and answers it with :class:`AgentRequirementAnalyst`.
Analysis reads an extraction's output rather than the documents, so
re-analysing never means re-parsing three hundred pages.
"""

from app.agents.requirements.analysis_agent import RequirementAnalysisAgent
from app.agents.requirements.analyst import AgentRequirementAnalyst
from app.agents.requirements.brd_agent import BrdExtractionAgent
from app.agents.requirements.extractor import AgentRequirementExtractor
from app.agents.requirements.gap_agent import GapAnalysisAgent
from app.agents.requirements.risk_agent import RiskAnalysisAgent

__all__ = [
    "AgentRequirementAnalyst",
    "AgentRequirementExtractor",
    "BrdExtractionAgent",
    "GapAnalysisAgent",
    "RequirementAnalysisAgent",
    "RiskAnalysisAgent",
]
