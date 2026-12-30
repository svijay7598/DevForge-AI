"""What the requirement agents are required to return.

These are the schemas enforced by ``with_structured_output`` on providers
that support it and by Pydantic validation on those that do not. Two things
about them are deliberate.

**``quote`` is mandatory and has a minimum length.** An agent cannot propose
a requirement without pointing at the text it came from, and the schema
refuses the attempt before the grounding check even runs. This is the
cheapest possible place to stop a fabrication: at the type.

**Every schema carries an ``unresolved`` list.** ``docs/AGENT_DESIGN.md``
requires it, and making it a field rather than a convention means an agent
that noticed an ambiguity has somewhere to put it other than a confident
sentence in the requirement list.

List lengths are bounded. A model looping on a malformed document should
produce a validation failure, not a hundred-megabyte insert.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import RequirementKind, RequirementPriority

#: Mirrors ``app.services.grounding.MIN_QUOTE_CHARS``. Enforced here too so
#: the failure arrives as "the schema was not satisfied" rather than as a
#: silently unresolved requirement further down. A test asserts they agree.
MIN_QUOTE_CHARS = 20

MAX_ITEMS = 200
MAX_STATEMENT_CHARS = 2000


class UnresolvedNote(BaseModel):
    """Something seen that could not be turned into a requirement."""

    model_config = ConfigDict(extra="forbid")

    note: str = Field(max_length=MAX_STATEMENT_CHARS, description="What was noticed.")
    reason: str = Field(
        max_length=MAX_STATEMENT_CHARS,
        description="Why it could not be stated as a requirement.",
    )
    quote: str | None = Field(
        default=None,
        max_length=MAX_STATEMENT_CHARS,
        description="Verbatim text from the document, if there is any.",
    )


class ExtractedRequirement(BaseModel):
    """One requirement an agent believes the document states."""

    model_config = ConfigDict(extra="forbid")

    statement: str = Field(
        max_length=MAX_STATEMENT_CHARS,
        description="The requirement in one sentence.",
    )
    quote: str = Field(
        min_length=MIN_QUOTE_CHARS,
        max_length=MAX_STATEMENT_CHARS,
        description=(
            "Text copied character-for-character from the document that states this "
            "requirement. Must appear in the document exactly as written here."
        ),
    )
    external_ref: str | None = Field(
        default=None,
        max_length=60,
        description=(
            "The identifier the document itself used, such as REQ-010. Null if the "
            "document did not number this requirement. Never invent one."
        ),
    )
    kind: RequirementKind = RequirementKind.UNKNOWN
    category: str | None = Field(default=None, max_length=60)
    priority: RequirementPriority = RequirementPriority.UNKNOWN
    rationale: str | None = Field(default=None, max_length=MAX_STATEMENT_CHARS)


class BrdExtraction(BaseModel):
    """Agent #2's output: the business behind the requirements, and them."""

    model_config = ConfigDict(extra="forbid")

    objectives: list[str] = Field(default_factory=list, max_length=50)
    stakeholders: list[str] = Field(default_factory=list, max_length=50)
    processes: list[str] = Field(default_factory=list, max_length=50)
    requirements: list[ExtractedRequirement] = Field(default_factory=list, max_length=MAX_ITEMS)
    unresolved: list[UnresolvedNote] = Field(default_factory=list, max_length=MAX_ITEMS)


class AnalysedRequirement(BaseModel):
    """Agent #3's verdict on one requirement it was shown.

    Keyed by ``quote`` rather than by an index or an id. An index invites an
    off-by-one that silently attaches one requirement's analysis to another;
    the quote is self-identifying and is already the thing grounding works
    on.
    """

    model_config = ConfigDict(extra="forbid")

    quote: str = Field(min_length=MIN_QUOTE_CHARS, max_length=MAX_STATEMENT_CHARS)
    statement: str = Field(max_length=MAX_STATEMENT_CHARS)
    kind: RequirementKind = RequirementKind.UNKNOWN
    category: str | None = Field(default=None, max_length=60)
    priority: RequirementPriority = RequirementPriority.UNKNOWN
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=20)
    dependencies: list[str] = Field(default_factory=list, max_length=20)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class RequirementAnalysis(BaseModel):
    """Agent #3's output over a batch."""

    model_config = ConfigDict(extra="forbid")

    items: list[AnalysedRequirement] = Field(default_factory=list, max_length=MAX_ITEMS)
    unresolved: list[UnresolvedNote] = Field(default_factory=list, max_length=MAX_ITEMS)
