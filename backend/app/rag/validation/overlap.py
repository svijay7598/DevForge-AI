"""Does the passage actually say what the sentence citing it says?

A citation has meant one thing since Phase 4: *this passage was retrieved
and the model referenced it*. It has never meant *this passage supports this
claim*. The UI renders the two identically, beside a product whose whole
pitch is that every claim is traceable to the page it came from, so the gap
is worth closing even with a crude check.

This is the crude check. No model, no network, no credentials: compare the
words of the sentence against the words of the passage it points at.

**The asymmetry is the design.** A wrong "unsupported" on a correct answer
costs more than a missing one, because a reader who sees one false alarm
stops believing the rest of them. So:

- *supported* needs real overlap **and** every number in the claim present.
- *unsupported* is reserved for the two cases that are hard to argue with:
  a figure stated that the passage does not contain, or a sentence sharing
  almost nothing with the passage it cites.
- everything else is *unchecked*, which is an honest answer and the one
  this module reaches for whenever it is unsure.

Numbers are weighted far above words on purpose. "The refund window is
thirty calendar days" and "The refund window is fourteen calendar days"
share every content term but one, and the one is the entire answer.
"""

from __future__ import annotations

import re

from app.core.config import Settings, get_settings
from app.models.enums import CitationSupport
from app.rag.retrieval.grading import content_terms
from app.schemas.generation import Passage, SupportVerdict

#: Sentence boundaries, approximately. A citation marker is attached to the
#: sentence it appears in, so the split only has to be good enough to keep
#: one claim away from the next.
_SENTENCE = re.compile(r"(?<=[.!?])\s+")

#: ``[1]``, the marker the model is asked to cite with.
_MARKER = re.compile(r"\[(\d{1,3})\]")

#: Digit runs. Spelled-out numbers ("thirty") are ordinary content terms and
#: are caught by the overlap check instead.
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


class OverlapValidator:
    """Verdicts from term and number overlap. Deterministic and free."""

    def __init__(self, *, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.min_overlap = self.settings.citation_support_min_overlap

    async def validate(
        self,
        *,
        answer: str,
        passages: list[Passage],
        cited_ordinals: tuple[int, ...],
    ) -> dict[int, SupportVerdict]:
        if not cited_ordinals:
            # The model cited nothing, so every retrieved passage was
            # recorded for the reader to check against -- not as a claim
            # that any of them supports the answer. Judging them would
            # invent an assertion nobody made.
            return {}

        claims = claims_by_ordinal(answer)
        by_ordinal = {passage.ordinal: passage for passage in passages}

        verdicts: dict[int, SupportVerdict] = {}
        for ordinal in cited_ordinals:
            passage = by_ordinal.get(ordinal)
            sentences = claims.get(ordinal, [])
            if passage is None or not sentences:
                verdicts[ordinal] = SupportVerdict(
                    CitationSupport.UNCHECKED, "No claim was attached to this passage."
                )
                continue
            verdicts[ordinal] = self._judge(" ".join(sentences), passage)
        return verdicts

    def _judge(self, claim: str, passage: Passage) -> SupportVerdict:
        haystack = passage.text.lower()
        claim_terms = set(content_terms(claim))
        if not claim_terms:
            return SupportVerdict(CitationSupport.UNCHECKED, "The sentence has nothing to compare.")

        missing_numbers = sorted(
            number for number in set(_NUMBER.findall(claim)) if number not in haystack
        )
        if missing_numbers:
            # The sharpest signal available without a model. Two sentences
            # can share every word and differ only in the figure, and the
            # figure is usually the answer.
            return SupportVerdict(
                CitationSupport.UNSUPPORTED,
                f"This passage does not contain {_join(missing_numbers)}.",
            )

        present = {term for term in claim_terms if term in haystack}
        ratio = len(present) / len(claim_terms)
        if ratio >= self.min_overlap:
            return SupportVerdict(CitationSupport.SUPPORTED)
        if ratio < self.min_overlap / 2:
            return SupportVerdict(
                CitationSupport.UNSUPPORTED,
                "This passage has almost nothing in common with the sentence citing it.",
            )
        return SupportVerdict(
            CitationSupport.UNCHECKED,
            "This passage only partly matches the sentence citing it.",
        )


def claims_by_ordinal(answer: str) -> dict[int, list[str]]:
    """Map each cited ordinal to the sentence that references it.

    Public because the opt-in model validator needs exactly the same split;
    two implementations of "which sentence is this citation attached to"
    would be two chances to disagree about what was being judged.

    Markers are walked rather than sentences split, because a model puts the
    marker *after* the full stop -- "…thirty calendar days. [1]" -- so
    splitting on sentence boundaries strands every citation in a fragment of
    its own, divorced from the claim it belongs to.

    Only the **last** sentence before a marker is taken. A model that writes
    three sentences and cites once has attributed all three, but judging all
    three against one passage dilutes the overlap and risks accusing a
    correct answer. Checking less is the cheaper mistake.
    """
    claims: dict[int, list[str]] = {}
    cursor = 0
    claim = ""
    for match in _MARKER.finditer(answer):
        # Nothing but another marker since the last one means a run like
        # "[1][2]": one sentence, cited from two passages. Keep the claim.
        claim = _last_sentence(answer[cursor : match.start()]) or claim
        cursor = match.end()
        if not claim:
            continue
        attached = claims.setdefault(int(match.group(1)), [])
        if claim not in attached:
            attached.append(claim)
    return claims


def _last_sentence(text: str) -> str:
    """The final complete sentence in a run of text, if there is one."""
    parts = [part.strip() for part in _SENTENCE.split(text) if part.strip()]
    return parts[-1] if parts else ""


def _join(values: list[str]) -> str:
    if len(values) == 1:
        return values[0]
    return ", ".join(values[:-1]) + f" or {values[-1]}"
