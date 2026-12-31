"""The data region both analysis agents read, and the handles they use.

Agents #5 and #6 are shown the same thing — the requirement set — and
differ only in what they are asked to say about it. Rendering it twice
would be two places for the handle format to drift, and a handle the prompt
spells differently from the one the analyst resolves is a finding silently
refused. One module, one format.

Everything here is pure. No model, no session, no settings.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.agents.requirements.brd_agent import sanitise
from app.schemas.analysis import RequirementView

#: Requirements shown in one call. Deliberately high: an analysis agent
#: shown half a set reports the other half as missing, and a conflict
#: between the first requirement and the last is invisible to both halves
#: of a split. Batching is the exception here, not the design -- unlike
#: page batching in extraction, every boundary loses real information.
MAX_BATCH_ITEMS = 120


def handle_for(position: int) -> str:
    """``R1``, ``R2``... — run-local, and meaningless outside this call.

    One function so the handle the prompt shows and the handle the analyst
    resolves can never disagree. See
    :mod:`app.agents.requirements.analysis_schemas` for why handles rather
    than identifiers.
    """
    if position < 0:
        raise ValueError("position must not be negative.")
    return f"R{position + 1}"


def batch_requirements(
    requirements: Sequence[RequirementView], *, max_items: int = MAX_BATCH_ITEMS
) -> list[tuple[RequirementView, ...]]:
    """Split a set too large for one call.

    Returns one empty batch for an empty set rather than no batches: the
    caller still asks the question, and "there are no requirements" is a
    thing an analyst may legitimately be asked about.
    """
    if max_items <= 0:
        raise ValueError("max_items must be positive.")
    if not requirements:
        return [()]
    return [
        tuple(requirements[start : start + max_items])
        for start in range(0, len(requirements), max_items)
    ]


def render_requirements(requirements: Sequence[RequirementView]) -> str:
    """The data region: every requirement, handled, delimited and neutralised.

    Requirement statements came out of an uploaded document. They are
    quoted content, the same as page text in extraction, and
    :func:`~app.agents.requirements.brd_agent.sanitise` strips what could
    close the region early. The prompt says so too; neither alone is
    sufficient.
    """
    if not requirements:
        return "<requirements>\n(none)\n</requirements>"
    rows = [
        _render_one(handle_for(position), requirement)
        for position, requirement in enumerate(requirements)
    ]
    return "<requirements>\n" + "\n\n".join(rows) + "\n</requirements>"


def render_categories(categories: Sequence[str]) -> str:
    """The vocabulary a gap may claim something is missing from.

    Empty when the run recorded no categories, which is a real state: the
    anchoring layer then refuses every gap that names no requirement,
    because there is nothing to anchor it to.
    """
    if not categories:
        return ""
    listed = ", ".join(sanitise(category) for category in categories)
    return f"<categories>\n{listed}\n</categories>"


def render_objectives(objectives: Sequence[str]) -> str:
    """Business objectives, as context for judging what the system is for.

    Not a vocabulary. See :class:`~app.schemas.analysis.AnalysisInput` for
    why a scope may not be drawn from these.
    """
    if not objectives:
        return ""
    stated = "\n".join(f"- {sanitise(objective)}" for objective in objectives)
    return f"<objectives>\n{stated}\n</objectives>"


def _render_one(handle: str, requirement: RequirementView) -> str:
    """One requirement, labelled with its handle and its display reference.

    The external reference is shown because a reviewer reads ``REQ-010``
    and a finding mentioning it is easier to follow. The handle is what the
    model must reference, because the handle is the one that cannot point
    outside this call -- and the stored display reference is taken from our
    own record, never from what the model echoed back.
    """
    attributes = (
        f'handle="{handle}" ref="{_attribute(requirement.external_ref or "unnumbered")}" '
        f'kind="{_attribute(requirement.kind)}" priority="{_attribute(requirement.priority)}"'
    )
    if requirement.category:
        attributes += f' category="{_attribute(requirement.category)}"'

    body = sanitise(requirement.statement)
    if requirement.acceptance_criteria:
        criteria = "\n".join(f"  - {sanitise(item)}" for item in requirement.acceptance_criteria)
        body = f"{body}\n  Acceptance criteria:\n{criteria}"
    if requirement.dependencies:
        depends = ", ".join(sanitise(item) for item in requirement.dependencies)
        body = f"{body}\n  Stated dependencies: {depends}"

    return f"<requirement {attributes}>\n{body}\n</requirement>"


def _attribute(value: str) -> str:
    """Keep a value from breaking out of the attribute it sits in."""
    return value.replace('"', "'").replace("<", "(").replace(">", ")")
