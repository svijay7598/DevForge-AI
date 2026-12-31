"""Combining what the rules found with what the agents concluded.

Two engines read the same documents and neither is authoritative on its
own. The rule engine is precise about *where* — it matched a specific span
on a specific page — and poor at interpretation. The agents read prose and
are good at interpretation and bad at offsets. Merging them is therefore
not tie-breaking between rivals; it is combining two partial views, and
every rule below says which view is being trusted for what.

The conflict policy, stated once:

* **Identity** is decided by the quote. Two candidates are the same
  requirement when their normalised quotes are equal or one contains the
  other, or when both carry the same document-assigned reference.
* **Provenance** is additive: a requirement both engines found is recorded
  as ``BOTH``, which is the strongest signal available short of a human
  reading it.
* **Classification**: a stated answer beats ``UNKNOWN``. When both are
  stated and they disagree, the document's own prefix wins — ``NFR-4``
  means the author classified it and no model outranks that — and
  otherwise the agent's reading wins, because the rule engine's fallback
  was a heuristic over a modal verb and the agent actually read the
  sentence.
* **References and dependencies from a model are accepted only if they
  appear in the quote.** This is the one place a model could fabricate
  something that looks authoritative — a neat ``REQ-017`` that no document
  ever assigned — and the check costs a substring search.
* **Acceptance criteria** come from the agent alone; the rules have no
  opinion and inventing one would be worse than having none.
"""

from __future__ import annotations

from app.agents.requirements.rules import LABEL, PREFIX_KINDS
from app.agents.requirements.schemas import AnalysedRequirement, RequirementAnalysis
from app.models.enums import RequirementKind, RequirementPriority, RequirementSource
from app.schemas.extraction import RequirementCandidate
from app.utils.text import normalise_for_match

#: Below this, "one quote contains the other" stops being evidence of the
#: same requirement and starts being evidence of a common phrase.
MIN_CONTAINMENT_CHARS = 25


def merge_candidates(
    rule_candidates: list[RequirementCandidate],
    model_candidates: list[RequirementCandidate],
) -> list[RequirementCandidate]:
    """One list, in rule order first, with model-only findings appended.

    Rule order is document order, which is the order a reviewer expects.
    Requirements only the agent found go after them rather than being
    interleaved at a guessed position: a list that claims to be in document
    order and is not is worse than one that is honestly in two parts.
    """
    merged = list(rule_candidates)
    keys = [_key(candidate) for candidate in merged]

    for proposal in model_candidates:
        position = _find(keys, _key(proposal), merged, proposal)
        if position is None:
            merged.append(proposal)
            keys.append(_key(proposal))
            continue
        merged[position] = _combine(merged[position], proposal)

    return merged


def apply_analysis(
    candidates: list[RequirementCandidate],
    analysis: RequirementAnalysis,
) -> list[RequirementCandidate]:
    """Fold agent #3's verdicts onto the candidates they describe.

    An item whose quote matches nothing is dropped rather than appended.
    The analysis agent was told it is classifying, not searching; an item
    that corresponds to no input is either a mismatch or an invention, and
    in both cases the honest action is to ignore it. It is not silently
    lost — the caller counts the drops.
    """
    updated = list(candidates)
    keys = [_key(candidate) for candidate in updated]

    for item in analysis.items:
        wanted = normalise_for_match(item.quote)
        position = _find(keys, wanted, updated, None)
        if position is None:
            continue
        updated[position] = _analysed(updated[position], item)

    return updated


def unmatched_analysis(
    candidates: list[RequirementCandidate],
    analysis: RequirementAnalysis,
) -> list[AnalysedRequirement]:
    """Analysis items that described no candidate. Reported, not discarded."""
    keys = [_key(candidate) for candidate in candidates]
    return [
        item
        for item in analysis.items
        if _find(keys, normalise_for_match(item.quote), candidates, None) is None
    ]


# ----------------------------------------------------------------- matching


def _key(candidate: RequirementCandidate) -> str:
    return normalise_for_match(candidate.quote)


def _find(
    keys: list[str],
    wanted: str,
    candidates: list[RequirementCandidate],
    proposal: RequirementCandidate | None,
) -> int | None:
    """Position of the candidate ``wanted`` refers to, if any."""
    if not wanted:
        return None

    for position, key in enumerate(keys):
        if key == wanted:
            return position

    # A document-assigned reference both sides agree on is strong enough on
    # its own -- but only when the *rule* engine assigned it, since a rule
    # reference was read off the page.
    if proposal is not None and proposal.external_ref:
        for position, candidate in enumerate(candidates):
            if candidate.external_ref == proposal.external_ref:
                return position

    if len(wanted) >= MIN_CONTAINMENT_CHARS:
        for position, key in enumerate(keys):
            if len(key) >= MIN_CONTAINMENT_CHARS and (wanted in key or key in wanted):
                return position

    return None


# ------------------------------------------------------------------ combine


def _combine(rule: RequirementCandidate, model: RequirementCandidate) -> RequirementCandidate:
    """One requirement, as both engines saw it."""
    kind, category = _resolve_kind(rule, model)
    quote = rule.quote if rule.locator is not None else model.quote
    return RequirementCandidate(
        statement=model.statement or rule.statement,
        # The rule engine's quote comes with verified offsets; keep it.
        quote=quote,
        source=RequirementSource.BOTH,
        external_ref=rule.external_ref or _vouched_ref(model.external_ref, quote),
        kind=kind,
        category=category or rule.category or model.category,
        priority=_resolve(rule.priority, model.priority, RequirementPriority.UNKNOWN),
        confidence=max(rule.confidence or 0.0, model.confidence or 0.0) or None,
        acceptance_criteria=model.acceptance_criteria or rule.acceptance_criteria,
        dependencies=_merge_dependencies(rule, model, quote),
        rationale=model.rationale or rule.rationale,
        # Offsets are only ever the rule engine's; a model does not have them.
        locator=rule.locator or model.locator,
    )


def _analysed(candidate: RequirementCandidate, item: AnalysedRequirement) -> RequirementCandidate:
    """Apply one classification verdict to the candidate it describes."""
    authoritative = _has_authoritative_prefix(candidate)
    kind = (
        candidate.kind
        if authoritative and candidate.kind is not RequirementKind.UNKNOWN
        else _resolve(candidate.kind, item.kind, RequirementKind.UNKNOWN)
    )
    return RequirementCandidate(
        statement=item.statement or candidate.statement,
        quote=candidate.quote,
        source=(
            RequirementSource.BOTH
            if candidate.source is RequirementSource.RULE
            else candidate.source
        ),
        external_ref=candidate.external_ref,
        kind=kind,
        category=item.category or candidate.category,
        priority=_resolve(candidate.priority, item.priority, RequirementPriority.UNKNOWN),
        confidence=item.confidence if item.confidence is not None else candidate.confidence,
        acceptance_criteria=tuple(item.acceptance_criteria),
        dependencies=_vouched_dependencies(
            candidate.dependencies, item.dependencies, candidate.quote
        ),
        rationale=candidate.rationale,
        locator=candidate.locator,
    )


def _resolve[T](rule_value: T, model_value: T, unknown: T) -> T:
    """A stated answer beats ``UNKNOWN``; the agent's reading breaks ties."""
    if model_value == unknown:
        return rule_value
    if rule_value == unknown:
        return model_value
    return model_value


def _resolve_kind(
    rule: RequirementCandidate, model: RequirementCandidate
) -> tuple[RequirementKind, str | None]:
    if _has_authoritative_prefix(rule) and rule.kind is not RequirementKind.UNKNOWN:
        # The document itself said so.
        return rule.kind, rule.category
    return _resolve(rule.kind, model.kind, RequirementKind.UNKNOWN), model.category


def _has_authoritative_prefix(candidate: RequirementCandidate) -> bool:
    """Did the document's own identifier classify this requirement?"""
    reference = candidate.external_ref
    if not reference or "-" not in reference:
        return False
    return reference.split("-", 1)[0].upper() in PREFIX_KINDS


def _vouched_ref(reference: str | None, quote: str) -> str | None:
    """Accept a model's identifier only if the quote really carries it.

    A model that returns ``REQ-017`` for a requirement whose text never
    mentions it has produced the single most convincing kind of fabrication
    this system can emit: a plausible identifier that a reader will take as
    a fact about the document.

    Identifiers in the quote are found with the rule engine's own pattern
    and compared *numerically*, so ``REQ-10`` vouches against a document
    that wrote ``REQ-010``. Zero padding is a formatting choice; refusing
    over it would discard true references, and accepting a plain substring
    would let ``REQ-1`` vouch against ``REQ-17``.
    """
    if not reference:
        return None

    wanted = _canonical(reference)
    if wanted is None:
        # Not identifier-shaped. Accept only if it appears verbatim.
        return reference if normalise_for_match(reference) in normalise_for_match(quote) else None

    for match in LABEL.finditer(quote):
        if (match.group("prefix").upper(), int(match.group("number"))) == wanted:
            return reference
    return None


def _canonical(reference: str) -> tuple[str, int] | None:
    """``"REQ-010"`` and ``"REQ-10"`` both become ``("REQ", 10)``."""
    match = LABEL.fullmatch(reference.strip())
    if match is None:
        return None
    return match.group("prefix").upper(), int(match.group("number"))


def _vouched_dependencies(
    existing: tuple[str, ...], proposed: list[str], quote: str
) -> tuple[str, ...]:
    merged = list(existing)
    for reference in proposed:
        vouched = _vouched_ref(reference, quote)
        if vouched and vouched not in merged:
            merged.append(vouched)
    return tuple(merged)


def _merge_dependencies(
    rule: RequirementCandidate, model: RequirementCandidate, quote: str
) -> tuple[str, ...]:
    return _vouched_dependencies(rule.dependencies, list(model.dependencies), quote)
