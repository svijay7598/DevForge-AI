"""The deterministic eval harness.

``docs/AGENT_DESIGN.md`` promises that agent quality is measured against
golden sets in ``datasets/eval/``, "not by whether the API returned 200",
with the deterministic subset running on every commit. This is that subset:
no model, no network, no database, so it runs in the ordinary suite rather
than nightly.

What it protects is a kind of regression ordinary unit tests do not catch.
A unit test says "this sentence is extracted"; it says nothing about the
twenty that stop being extracted when a regex is tightened. The golden set
is the whole document, and the thresholds are the numbers the engine
already achieves — set any lower and a regression lands unnoticed, which
would leave an eval that exists only to reassure.

Every golden file in the directory is picked up automatically, so adding a
document is adding a file.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from app.agents.requirements.rules import extract_candidates
from app.schemas.extraction import RequirementCandidate, SourcePage
from app.services.grounding import PageIndex
from app.utils.text import normalise_for_match

GOLDEN_DIR = Path(__file__).resolve().parents[2].parent / "datasets" / "eval" / "requirements"


def golden_files() -> list[Path]:
    if not GOLDEN_DIR.is_dir():  # pragma: no cover - the directory is in the repo
        return []
    return sorted(GOLDEN_DIR.glob("*.json"))


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def pages_of(golden: dict[str, Any]) -> list[SourcePage]:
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


@dataclass(frozen=True, slots=True)
class Measurement:
    """One run of the engine over one golden document."""

    golden: dict[str, Any]
    candidates: list[RequirementCandidate]
    unresolved: list[Any]
    index: PageIndex

    @property
    def found_refs(self) -> set[str]:
        return {item.external_ref for item in self.candidates if item.external_ref}

    @property
    def expected_refs(self) -> set[str]:
        return {item["external_ref"] for item in self.golden["requirements"]}

    @property
    def recall(self) -> float:
        expected = self.expected_refs
        return len(self.found_refs & expected) / len(expected) if expected else 1.0

    @property
    def grounding_rate(self) -> float:
        if not self.candidates:
            return 1.0
        grounded = sum(
            1 for item in self.candidates if self.index.ground(item.quote, item.locator) is not None
        )
        return grounded / len(self.candidates)

    @property
    def kind_accuracy(self) -> float:
        expected = {item["external_ref"]: item["kind"] for item in self.golden["requirements"]}
        checked = [item for item in self.candidates if item.external_ref in expected]
        if not checked:
            return 0.0
        correct = sum(1 for item in checked if item.kind.value == expected[item.external_ref])
        return correct / len(checked)

    def threshold(self, name: str) -> float:
        return float(self.golden["thresholds"][name])


@pytest.fixture(params=golden_files(), ids=lambda path: path.stem)
def measured(request: pytest.FixtureRequest) -> Measurement:
    golden = load(request.param)
    pages = pages_of(golden)
    candidates, unresolved = extract_candidates(pages)
    return Measurement(
        golden=golden,
        candidates=candidates,
        unresolved=list(unresolved),
        index=PageIndex(pages),
    )


class TestTheGoldenSetsAreUsable:
    def test_at_least_one_golden_set_exists(self) -> None:
        """An eval directory nobody filled is an eval nobody runs."""
        assert golden_files(), f"no golden sets found in {GOLDEN_DIR}"

    def test_each_golden_set_has_thresholds(self) -> None:
        for path in golden_files():
            golden = load(path)
            for name in ("recall", "precision", "grounding_rate", "kind_accuracy"):
                assert name in golden["thresholds"], f"{path.name} has no {name} threshold"


class TestRecall:
    def test_every_identifier_in_the_document_is_found(self, measured: Measurement) -> None:
        missing = measured.expected_refs - measured.found_refs

        assert not missing, f"not extracted: {sorted(missing)}"

    def test_recall_meets_its_threshold(self, measured: Measurement) -> None:
        assert measured.recall >= measured.threshold("recall")

    def test_no_identifier_is_invented(self, measured: Measurement) -> None:
        """An extracted reference the document never assigned is a fabrication
        wearing the most convincing disguise available."""
        invented = measured.found_refs - measured.expected_refs

        assert not invented, f"identifiers not in the document: {sorted(invented)}"


class TestPrecision:
    def test_nothing_on_the_exclusion_list_is_extracted(self, measured: Measurement) -> None:
        """Sentences that look like requirements and are not.

        This is the half of precision a recall-only eval misses entirely: an
        extractor that got greedier would still score perfectly on recall.
        """
        extracted = [normalise_for_match(item.statement) for item in measured.candidates]

        for forbidden in measured.golden["must_not_extract"]:
            wanted = normalise_for_match(forbidden)
            offending = [item for item in extracted if wanted in item]
            assert not offending, f"should not have been extracted: {forbidden!r}"

    def test_known_obligations_without_identifiers_are_still_found(
        self, measured: Measurement
    ) -> None:
        """Continuation sentences carry real obligations.

        They are neither misses nor false positives, so they are listed
        separately -- but losing them would be a real regression and nothing
        else here would notice.
        """
        extracted = [normalise_for_match(item.statement) for item in measured.candidates]

        for obligation in measured.golden["unlabelled_obligations"]:
            wanted = normalise_for_match(obligation)
            assert any(wanted in item for item in extracted), f"lost: {obligation!r}"


class TestGrounding:
    def test_every_extracted_requirement_can_be_grounded(self, measured: Measurement) -> None:
        """The number that decides how much of a run survives to the database.

        A candidate that cannot be grounded is stored as unresolved, not as a
        requirement — so a drop here is a silent drop in the feature's output.
        """
        ungrounded = [
            item.statement[:60]
            for item in measured.candidates
            if measured.index.ground(item.quote, item.locator) is None
        ]

        assert not ungrounded, f"could not be grounded: {ungrounded}"

    def test_the_grounding_rate_meets_its_threshold(self, measured: Measurement) -> None:
        assert measured.grounding_rate >= measured.threshold("grounding_rate")


class TestClassification:
    def test_kind_accuracy_meets_its_threshold(self, measured: Measurement) -> None:
        """Ratcheted at the current figure, with the shortfall named.

        ``known_misses`` in the golden file says which requirements the rule
        engine classifies wrongly and why each was left alone rather than
        fixed by adding its exact wording to a keyword list — which would be
        fitting the engine to one document and would make this number mean
        nothing.
        """
        assert measured.kind_accuracy >= measured.threshold("kind_accuracy")

    def test_the_known_misses_are_still_the_only_misses(self, measured: Measurement) -> None:
        """A newly wrong classification must not hide behind the ratchet."""
        expected = {item["external_ref"]: item["kind"] for item in measured.golden["requirements"]}
        known = set(measured.golden.get("known_misses", {}))

        wrong = {
            item.external_ref
            for item in measured.candidates
            if item.external_ref in expected and item.kind.value != expected[item.external_ref]
        }

        assert wrong <= known, f"newly misclassified: {sorted(wrong - known)}"


class TestUnresolved:
    def test_no_false_unresolved_items_are_raised(self, measured: Measurement) -> None:
        """An unambiguous document must not produce open questions.

        Unresolved entries are expensive: each one asks a person to go and
        look. An engine that raises them freely trains reviewers to ignore
        them, which disables the one channel that exists to stop a
        fabrication.
        """
        expected = len(measured.golden["unresolved"])

        assert len(measured.unresolved) == expected, [
            item.note[:60] for item in measured.unresolved
        ]


class TestDeterminism:
    def test_the_measurement_is_reproducible(self, measured: Measurement) -> None:
        """A metric that moves on its own is not a metric."""
        pages = pages_of(measured.golden)
        again, _ = extract_candidates(pages)

        assert [item.statement for item in again] == [
            item.statement for item in measured.candidates
        ]
