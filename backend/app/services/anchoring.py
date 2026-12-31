"""Checking that a finding is about something real.

Phase 6a's guard was one sentence: *the quote must actually appear in one of
the pages that were read.* It cannot be applied here. A gap is an absence;
there is nothing to quote. A guard that cannot be applied is a guard that
quietly stops existing, so the rule is restated rather than dropped, in
terms these outputs can satisfy:

    A finding must name requirements that really exist in the run it is
    about, and a finding that asserts what a requirement *says* must also
    carry a quote that is verbatim in the page text.

The four kinds make different claims, so each is checked differently. Using
one weak check for all four would mean using the weakest one:

=============  ====================  =======================================
kind           requirements          quote
=============  ====================  =======================================
``conflict``   two or more, distinct  required -- the claim *is* the wording
``ambiguity``  exactly one            required -- likewise
``gap``        zero or more           none; anchored by ``scope`` instead
``risk``       one or more            none; a judgement, not a claim
=============  ====================  =======================================

Three rules apply to every kind, and each closes a specific hole:

1. **Every requirement id named must be real, and must be in this run.**
   Not "most of them". A model that names four real requirements and one
   invented one has invented one, and the invented one is the interesting
   part of its finding.
2. **Any quote present must ground**, even for a kind that does not need
   one. The difference is what happens next: where the quote is the claim,
   a failure refuses the finding; where it is decoration, the quote is
   dropped and the finding survives on its anchor. Nothing unverified is
   ever stored.
3. **A gap must name a real requirement or a category this run uses.** A
   gap is the one finding whose entire content is an absence, and without
   this it would be a free-text channel into the database -- "this payments
   platform is missing a flight-booking module" is unfalsifiable and
   useless. Requiring it to be adjacent to something the project actually
   discusses is what makes it a finding rather than a guess.

Objectives are deliberately **not** part of that vocabulary even though the
agent is given them. They are free-text sentences, and matching a short
scope against a sentence means substring or stemming games -- precisely the
fuzzy matching ``grounding.py`` exists to refuse. Categories are labels and
compare exactly.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from app.models.enums import FindingKind
from app.schemas.analysis import ProposedFinding, RequirementView
from app.services.grounding import GroundedSpan, PageIndex
from app.utils.text import normalise_for_match

#: Refusal reasons, phrased for a log and for an operator reading a run that
#: produced several. Each says which rule was broken, because "unanchored"
#: alone tells nobody whether the model invented an id or paraphrased a
#: sentence -- and those call for different responses.
REASON_NO_TITLE = "The finding had no title or no detail, so there was nothing to review."
REASON_UNKNOWN_REQUIREMENT = (
    "The finding named a requirement that is not in this run. It was refused rather "
    "than stored against the requirements it did name correctly."
)
REASON_TOO_FEW_REQUIREMENTS = (
    "A conflict must be between two or more different requirements, and this named fewer."
)
REASON_WRONG_REQUIREMENT_COUNT = (
    "An ambiguity is about the wording of one requirement, and this named a different number."
)
REASON_NO_REQUIREMENT = "A risk must be about at least one requirement, and this named none."
REASON_QUOTE_MISSING = (
    "This kind of finding is a claim about what a requirement says, so it must quote it, "
    "and no quote was given."
)
REASON_QUOTE_NOT_FOUND = (
    "The quoted wording does not appear in any page of this project's documents, so the "
    "finding is about text the source does not contain."
)
REASON_UNANCHORED_GAP = (
    "A gap must say what it is missing from -- either a requirement it sits beside, or a "
    "category this project uses. This named neither."
)


@dataclass(frozen=True, slots=True)
class Anchored:
    """A finding that survived, and what it is anchored to.

    ``requirement_ids`` is deduplicated and ordered as the analyst gave it.
    ``span`` is present only when a quote was supplied *and* verified.
    """

    proposal: ProposedFinding
    requirement_ids: tuple[uuid.UUID, ...]
    external_refs: tuple[str, ...]
    span: GroundedSpan | None = None
    #: True when a quote was supplied on a kind that does not require one
    #: and could not be verified, so it was discarded. Worth surfacing: a
    #: run full of these is a run whose model is paraphrasing.
    dropped_quote: bool = False


@dataclass(frozen=True, slots=True)
class Refused:
    """A finding that did not survive, and which rule it broke."""

    proposal: ProposedFinding
    reason: str


def anchor(
    proposal: ProposedFinding,
    *,
    requirements: Mapping[uuid.UUID, RequirementView],
    index: PageIndex,
    categories: Collection[str],
) -> Anchored | Refused:
    """Apply the table above. Returns the finding, or why it was refused.

    ``requirements`` must contain exactly the requirements of the run being
    analysed -- not the project's, and certainly not every requirement the
    caller can see. Passing a wider map is how a finding ends up anchored
    to another run, or another tenant's work.
    """
    if not proposal.title.strip() or not proposal.detail.strip():
        return Refused(proposal, REASON_NO_TITLE)

    named = _distinct(proposal.requirement_ids)
    if any(requirement_id not in requirements for requirement_id in named):
        return Refused(proposal, REASON_UNKNOWN_REQUIREMENT)

    count_problem = _check_count(proposal.kind, len(named))
    if count_problem is not None:
        return Refused(proposal, count_problem)

    quote = (proposal.quote or "").strip()
    span = index.ground(quote) if quote else None

    if _quote_is_the_claim(proposal.kind):
        if not quote:
            return Refused(proposal, REASON_QUOTE_MISSING)
        if span is None:
            return Refused(proposal, REASON_QUOTE_NOT_FOUND)

    if proposal.kind is FindingKind.GAP and not named and not _known_scope(proposal, categories):
        return Refused(proposal, REASON_UNANCHORED_GAP)

    return Anchored(
        proposal=proposal,
        requirement_ids=named,
        external_refs=_refs(proposal, named, requirements),
        span=span,
        dropped_quote=bool(quote) and span is None,
    )


def _check_count(kind: FindingKind, named: int) -> str | None:
    """How many requirements this kind of claim needs to be about."""
    if kind is FindingKind.CONFLICT and named < 2:
        return REASON_TOO_FEW_REQUIREMENTS
    if kind is FindingKind.AMBIGUITY and named != 1:
        return REASON_WRONG_REQUIREMENT_COUNT
    if kind is FindingKind.RISK and named < 1:
        return REASON_NO_REQUIREMENT
    return None


def _quote_is_the_claim(kind: FindingKind) -> bool:
    """Is the quote the finding's content, or decoration on it?

    For a conflict or an ambiguity the quote is the evidence -- remove it
    and nothing is left but an assertion. For a gap or a risk the content
    is the judgement, and the requirement it is anchored to is what the
    reviewer reads.
    """
    return kind in (FindingKind.CONFLICT, FindingKind.AMBIGUITY)


def _known_scope(proposal: ProposedFinding, categories: Collection[str]) -> bool:
    """Does this gap name a category some requirement in the run carries?

    Exact comparison after the same normalisation grounding uses, so
    "Security" and "security" agree and nothing else does.
    """
    scope = normalise_for_match(proposal.scope or "")
    if not scope:
        return False
    return scope in {normalise_for_match(category) for category in categories if category}


def _distinct(ids: tuple[uuid.UUID, ...]) -> tuple[uuid.UUID, ...]:
    """Deduplicate, preserving order.

    A conflict naming the same requirement twice is not a conflict between
    two requirements, and counting it as one would let the model satisfy
    the two-requirement rule by repeating itself.
    """
    seen: dict[uuid.UUID, None] = {}
    for requirement_id in ids:
        seen.setdefault(requirement_id, None)
    return tuple(seen)


def _refs(
    proposal: ProposedFinding,
    named: tuple[uuid.UUID, ...],
    requirements: Mapping[uuid.UUID, RequirementView],
) -> tuple[str, ...]:
    """Display identifiers, taken from the requirements rather than the model.

    The analyst's own ``external_refs`` are ignored here on purpose. They
    are what it *called* them, and a mismatch between that and the real
    identifier is exactly the kind of near-miss that reads as authoritative
    on a screen. The ids resolved, so the real refs are available; use
    those.
    """
    del proposal
    return tuple(requirements[requirement_id].external_ref or "" for requirement_id in named)
