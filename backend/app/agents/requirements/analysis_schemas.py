"""What the analysis agents are required to return.

Mirrors :mod:`app.agents.requirements.schemas` for the Phase 6b agents, and
splits from it for the same reason ``app/schemas/analysis.py`` splits from
``extraction.py``: extraction reports what a document says, analysis reports
what a requirement set fails to say, and the two will drift.

**Requirements are named by handle, not by identifier.** Each requirement is
shown to the agent as ``R1``, ``R2`` and so on, and a finding references
those. Three reasons, in order of importance:

1. A handle is run-local. ``R7`` means nothing outside the call it was
   issued in, so a finding cannot reference a requirement from another run,
   another project or another tenant even in principle.
2. The mapping from handle to primary key is ours. A model echoing a UUID
   back gets a character wrong and the finding is refused — safe, but the
   reviewer loses a real finding to a typo.
3. Models reason noticeably better about ``R7`` than about
   ``aaaaaaaa-0000-4000-8000-000000000010``, and the whole point of this
   phase is the quality of the reasoning.

An unknown handle is **not** quietly dropped. See
``app/agents/requirements/analyst.py``: it resolves to an identifier that
cannot exist, so the anchoring check refuses the finding rather than
storing it against the handles that did resolve.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import FindingSeverity

#: Findings per call. A model producing more than this about a few dozen
#: requirements is looping, not analysing, and the bound turns that into a
#: validation failure rather than a large insert.
MAX_FINDINGS = 50
MAX_QUESTIONS = 50
MAX_TEXT_CHARS = 2000
MAX_HANDLES = 10


class ProposedIssue(BaseModel):
    """One gap, ambiguity or conflict.

    ``quote`` is mandatory for a conflict or an ambiguity and is checked
    verbatim against the page text. The field is optional here, at the type
    level, because a gap genuinely has nothing to quote; the per-kind rule
    lives in ``app/services/anchoring.py``, where it can say *why* a
    particular finding was refused.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["gap", "ambiguity", "conflict"]
    title: str = Field(max_length=300, description="One line a reviewer can scan.")
    detail: str = Field(max_length=MAX_TEXT_CHARS, description="What the problem actually is.")
    requirement_refs: list[str] = Field(
        default_factory=list,
        max_length=MAX_HANDLES,
        description=(
            "Handles of the requirements this is about, exactly as shown (R1, R2...). "
            "A conflict needs two or more. An ambiguity needs exactly one. Never "
            "invent a handle that was not listed."
        ),
    )
    severity: FindingSeverity = FindingSeverity.UNKNOWN
    recommendation: str | None = Field(
        default=None,
        max_length=MAX_TEXT_CHARS,
        description="What to do about it. Null if you can see the problem but not the fix.",
    )
    scope: str | None = Field(
        default=None,
        max_length=120,
        description=(
            "For a gap that names no requirement: the category it is missing from, "
            "copied exactly from the category list you were given."
        ),
    )
    quote: str | None = Field(
        default=None,
        max_length=MAX_TEXT_CHARS,
        description=(
            "For a conflict or an ambiguity: the requirement wording you are talking "
            "about, copied character-for-character. It is checked against the source "
            "documents and the finding is discarded if it does not appear in them."
        ),
    )


class ProposedClarification(BaseModel):
    """A question whose answer the documents do not contain."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(max_length=MAX_TEXT_CHARS)
    why_it_matters: str | None = Field(
        default=None,
        max_length=MAX_TEXT_CHARS,
        description="What goes wrong if nobody answers. A question with no stated cost is skipped.",
    )
    requirement_ref: str | None = Field(
        default=None,
        max_length=20,
        description="Handle of the requirement this is about, if it is about one.",
    )


class GapAnalysis(BaseModel):
    """Agent #5's output.

    Both lists may be empty, and an empty one is frequently the correct
    answer. The failure mode this phase guards against is a model that
    produces five plausible gaps for a complete specification because it
    was asked for gaps.
    """

    model_config = ConfigDict(extra="forbid")

    findings: list[ProposedIssue] = Field(default_factory=list, max_length=MAX_FINDINGS)
    questions: list[ProposedClarification] = Field(default_factory=list, max_length=MAX_QUESTIONS)


class ProposedRisk(BaseModel):
    """One risk carried by one or more requirements.

    No quote. A risk is a judgement about a requirement rather than a claim
    about its wording, and demanding a quote would only teach the model to
    supply a decorative one.
    """

    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=300)
    detail: str = Field(max_length=MAX_TEXT_CHARS)
    requirement_refs: list[str] = Field(
        default_factory=list,
        max_length=MAX_HANDLES,
        description=(
            "Handles of the requirements that carry this risk, exactly as shown. "
            "At least one. A risk with nothing to point at is an opinion about the "
            "industry and will be discarded."
        ),
    )
    severity: FindingSeverity = FindingSeverity.UNKNOWN
    category: str | None = Field(
        default=None,
        max_length=60,
        description="security, performance, operational, compliance, data, integration...",
    )
    mitigation: str | None = Field(
        default=None,
        max_length=MAX_TEXT_CHARS,
        description="How it could be reduced. Null if you do not know.",
    )


class RiskAnalysis(BaseModel):
    """Agent #6's output. An empty list is a correct answer."""

    model_config = ConfigDict(extra="forbid")

    risks: list[ProposedRisk] = Field(default_factory=list, max_length=MAX_FINDINGS)
