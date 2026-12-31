"""The deterministic anchoring eval.

The companion to :mod:`tests.unit.test_requirement_eval`, measuring the
other half of the promise in ``docs/AGENT_DESIGN.md``: extraction is graded
on whether it finds what a document states, and analysis on whether an
invented finding can survive.

What it protects is a regression ordinary unit tests do not catch.
``test_anchoring.py`` asserts each rule in isolation; this runs a
hand-written set of findings — the kind a real model produces, good and bad
mixed — through the real guard in one pass and checks every verdict. A
relaxation that looks harmless rule by rule shows up here as an invented
conflict landing in the database.

No model, no network, no database, so it runs in the ordinary suite rather
than nightly. The page text comes from the extraction eval's golden file,
so the two cannot drift: a quote that must ground is checked against the
same pages the extractor reads.

Every file in the directory is picked up automatically, so adding a
document is adding a file.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from app.models.enums import FindingKind, FindingSeverity
from app.schemas.analysis import ProposedFinding, RequirementView
from app.schemas.extraction import SourcePage
from app.services.anchoring import (
    REASON_NO_REQUIREMENT,
    REASON_NO_TITLE,
    REASON_QUOTE_MISSING,
    REASON_QUOTE_NOT_FOUND,
    REASON_TOO_FEW_REQUIREMENTS,
    REASON_UNANCHORED_GAP,
    REASON_UNKNOWN_REQUIREMENT,
    REASON_WRONG_REQUIREMENT_COUNT,
    Anchored,
    Refused,
    anchor,
)
from app.services.grounding import PageIndex

EVAL_DIR = Path(__file__).resolve().parents[2].parent / "datasets" / "eval" / "requirements"
FINDINGS_DIR = EVAL_DIR / "findings"

#: The fixture names a refusal reason; the guard returns a sentence. Mapped
#: rather than compared loosely so a reworded message does not silently
#: stop a case from testing what it was written to test.
REASONS = {
    "no_title": REASON_NO_TITLE,
    "unknown_requirement": REASON_UNKNOWN_REQUIREMENT,
    "too_few_requirements": REASON_TOO_FEW_REQUIREMENTS,
    "wrong_requirement_count": REASON_WRONG_REQUIREMENT_COUNT,
    "no_requirement": REASON_NO_REQUIREMENT,
    "quote_missing": REASON_QUOTE_MISSING,
    "quote_not_found": REASON_QUOTE_NOT_FOUND,
    "unanchored_gap": REASON_UNANCHORED_GAP,
}


def eval_files() -> list[Path]:
    if not FINDINGS_DIR.is_dir():  # pragma: no cover - the directory is in the repo
        return []
    return sorted(FINDINGS_DIR.glob("*.json"))


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def pages_of(fixture: dict[str, Any]) -> list[SourcePage]:
    """The pages the quotes are checked against, read from the extraction eval.

    Deliberately not duplicated into this fixture. A quote that must ground
    has to ground against the text the extractor actually reads, and a
    second copy of that text is a second thing to forget to update.
    """
    golden = load(EVAL_DIR / Path(fixture["source"]).name)
    document_id = uuid.uuid5(uuid.NAMESPACE_URL, golden["source"])
    return [
        SourcePage(
            document_id=document_id,
            document_filename=golden["document_filename"],
            pagination_fidelity=golden["pagination_fidelity"],
            page_number=page["page_number"],
            text=page["text"],
        )
        for page in golden["pages"]
    ]


def requirements_of(fixture: dict[str, Any]) -> dict[str, RequirementView]:
    """One view per listed requirement, keyed by the reference the cases use.

    The identifiers are generated here, so a case can only reach one by
    naming its reference — which is the same constraint the analyst's
    handle mapping puts on a model.
    """
    views: dict[str, RequirementView] = {}
    for entry in fixture["requirements"]:
        ref = entry["external_ref"]
        views[ref] = RequirementView(
            requirement_id=uuid.uuid5(uuid.NAMESPACE_URL, f"{fixture['name']}:{ref}"),
            external_ref=ref,
            statement=entry["statement"],
            kind="functional",
            category=entry.get("category"),
            priority="must",
            status="proposed",
        )
    return views


def proposal_for(case: dict[str, Any], views: dict[str, RequirementView]) -> ProposedFinding:
    """Turn a case into what an analyst would hand the service.

    An entry in ``unknown_refs`` becomes a freshly generated identifier,
    which is exactly what ``app/agents/requirements/analyst.py`` does with a
    handle it did not issue. The eval therefore exercises the real path
    rather than a special case for unknown references.
    """
    named = [views[ref].requirement_id for ref in case["refs"]]
    named += [uuid.uuid4() for _ in case.get("unknown_refs", ())]
    return ProposedFinding(
        kind=FindingKind(case["kind"]),
        title=case["title"],
        detail=case["detail"],
        requirement_ids=tuple(named),
        severity=FindingSeverity.MEDIUM,
        scope=case.get("scope"),
        quote=case.get("quote"),
    )


def verdicts(path: Path) -> list[tuple[dict[str, Any], Anchored | Refused]]:
    fixture = load(path)
    views = requirements_of(fixture)
    index = PageIndex(pages_of(fixture))
    categories = tuple({view.category for view in views.values() if view.category})

    return [
        (
            case,
            anchor(
                proposal_for(case, views),
                requirements={view.requirement_id: view for view in views.values()},
                index=index,
                categories=categories,
            ),
        )
        for case in fixture["cases"]
    ]


@pytest.mark.parametrize("path", eval_files(), ids=lambda path: path.stem)
class TestTheAnchoringEval:
    def test_every_case_gets_the_verdict_it_should(self, path: Path) -> None:
        """The whole set in one pass — the assertion that catches a relaxation."""
        wrong = [
            case["name"]
            for case, result in verdicts(path)
            if isinstance(result, Anchored) is not case["anchors"]
        ]

        assert wrong == []

    def test_every_refusal_names_the_rule_that_was_broken(self, path: Path) -> None:
        """ "Unanchored" alone tells nobody whether an id was invented or a
        sentence paraphrased, and those call for different responses."""
        mismatched = [
            (case["name"], result.reason)
            for case, result in verdicts(path)
            if isinstance(result, Refused) and result.reason != REASONS[case["reason"]]
        ]

        assert mismatched == []

    def test_a_finding_is_grounded_only_where_the_fixture_says_so(self, path: Path) -> None:
        """A span is attached when a quote was supplied *and* verified."""
        wrong = [
            case["name"]
            for case, result in verdicts(path)
            if isinstance(result, Anchored) and (result.span is not None) is not case["grounded"]
        ]

        assert wrong == []

    def test_an_unverifiable_quote_on_a_judgement_is_dropped_not_kept(self, path: Path) -> None:
        """Where the quote is decoration it goes; where it is the claim the
        finding goes. Nothing unverified is ever stored either way."""
        wrong = [
            case["name"]
            for case, result in verdicts(path)
            if isinstance(result, Anchored)
            and result.dropped_quote is not case.get("dropped_quote", False)
        ]

        assert wrong == []

    def test_the_set_still_contains_what_it_claims_to(self, path: Path) -> None:
        """Guards the eval itself.

        A fixture quietly reduced to three easy cases would pass everything
        above. The counts are what make "the eval passes" mean something.
        """
        fixture = load(path)
        thresholds = fixture["thresholds"]
        cases = fixture["cases"]

        assert len(cases) == thresholds["cases"]
        assert sum(1 for case in cases if case["anchors"]) == thresholds["must_anchor"]
        assert sum(1 for case in cases if not case["anchors"]) == thresholds["must_refuse"]

    def test_every_kind_is_represented(self, path: Path) -> None:
        """Each kind is checked differently, so each needs cases."""
        kinds = {case["kind"] for case in load(path)["cases"]}

        assert kinds == {kind.value for kind in FindingKind}
