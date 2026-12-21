"""What each task role demands of a model.

Routing is by role. An agent asks for ``TaskRole.RAG_ANSWER`` and never
learns which provider served it, which is what keeps the model map data
(environment, and from Phase 10 the ``llm_routing_rules`` table) instead of
code scattered across twelve agent modules.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models.enums import TaskRole


@dataclass(frozen=True, slots=True)
class RoleProfile:
    """Generation parameters a role needs, independent of provider."""

    temperature: float
    max_output_tokens: int
    #: Why this role exists, in one line. Shown in admin UIs and worth
    #: keeping next to the numbers so a future change has to confront it.
    purpose: str


#: Temperatures are low across the board and lowest where the output is
#: consumed by a parser rather than a person. Nothing here is creative
#: writing: an invented requirement or a hallucinated citation is the
#: failure mode we are designing against.
ROLE_PROFILES: dict[TaskRole, RoleProfile] = {
    TaskRole.EXTRACTION: RoleProfile(0.0, 2048, "Pull structured facts out of a document."),
    TaskRole.CLASSIFICATION: RoleProfile(
        0.0, 256, "Put an item into one of a known set of buckets."
    ),
    TaskRole.LONG_CONTEXT: RoleProfile(0.1, 4096, "Reason over a whole document at once."),
    TaskRole.REASONING: RoleProfile(0.2, 4096, "Analyse gaps, risks and architecture trade-offs."),
    TaskRole.CODE_GENERATION: RoleProfile(0.1, 8192, "Emit code and tests."),
    TaskRole.CRITIQUE: RoleProfile(0.0, 2048, "Judge someone else's output against criteria."),
    TaskRole.RAG_ANSWER: RoleProfile(
        0.1, 1536, "Answer a question using only the passages supplied."
    ),
}


def profile_for(role: TaskRole) -> RoleProfile:
    return ROLE_PROFILES[role]
