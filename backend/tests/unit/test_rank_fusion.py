"""Reciprocal Rank Fusion.

The property these tests exist to protect is the one that motivated choosing
RRF over score normalisation: **an arm that returns nothing must contribute
nothing**. Full-text search returns zero rows for any question containing a
typo -- measured, not hypothetical -- and under a score-averaging scheme a
zero from that arm drags down a perfectly good vector hit.
"""

from __future__ import annotations

import uuid

import pytest

from app.rag.retrieval.fusion import reciprocal_rank_fusion
from app.vectorstore.pgvector import RetrievedChunk


def chunk(n: int, *, distance: float | None = None, source: str = "vector") -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.UUID(int=n),
        document_id=uuid.UUID(int=100),
        document_filename="srs.pdf",
        chunk_index=n,
        text=f"passage {n}",
        page_start=1,
        page_end=1,
        pagination_fidelity="exact",
        embedding_model="m",
        distance=distance,
        sources=(source,),
        score=distance,
    )


def test_an_arm_that_found_nothing_changes_nothing() -> None:
    """The whole reason for rank fusion rather than score fusion."""
    a, b = chunk(1, distance=0.2), chunk(2, distance=0.4)

    alone = reciprocal_rank_fusion({"vector": [a, b]})
    with_dead_arm = reciprocal_rank_fusion({"vector": [a, b], "keyword": [], "fuzzy": []})

    assert [c.chunk.chunk_id for c in alone] == [c.chunk.chunk_id for c in with_dead_arm]
    assert [c.fused_score for c in alone] == [c.fused_score for c in with_dead_arm]


def test_two_arms_agreeing_beats_one_arm_ranking_first() -> None:
    """Agreement between methods that fail differently is evidence."""
    top_of_vector = chunk(1, distance=0.2)
    agreed = chunk(2, distance=0.4)

    fused = reciprocal_rank_fusion({"vector": [top_of_vector, agreed], "keyword": [agreed]})

    assert fused[0].chunk.chunk_id == agreed.chunk_id
    assert fused[0].sources == ("keyword", "vector")


def test_a_chunk_records_every_arm_that_found_it() -> None:
    shared = chunk(7, distance=0.3)
    fused = reciprocal_rank_fusion({"vector": [shared], "keyword": [shared], "fuzzy": [shared]})

    assert fused[0].sources == ("fuzzy", "keyword", "vector")
    assert fused[0].ranks == {"vector": 1, "keyword": 1, "fuzzy": 1}


def test_a_measured_distance_survives_arriving_from_a_lexical_arm_too() -> None:
    """The same chunk can arrive with a distance and without one.

    Losing the measurement because the lexical copy happened to be iterated
    second would make a real match look unmeasured, and the citation would
    render without the distance a reviewer uses to judge it.
    """
    measured = chunk(3, distance=0.25, source="vector")
    lexical = chunk(3, distance=None, source="keyword")

    for arms in (
        {"vector": [measured], "keyword": [lexical]},
        {"keyword": [lexical], "vector": [measured]},
    ):
        fused = reciprocal_rank_fusion(arms)
        assert fused[0].chunk.distance == pytest.approx(0.25)
        assert fused[0].sources == ("keyword", "vector")


def test_scores_are_ignored_only_order_counts() -> None:
    """Arms score on incomparable scales; RRF must not read them."""
    good = chunk(1, distance=0.01)
    poor = chunk(2, distance=1.90)

    # Same order, wildly different scores -> identical fused scores.
    fused = reciprocal_rank_fusion({"vector": [good, poor]})
    swapped = reciprocal_rank_fusion({"vector": [poor, good]})

    assert fused[0].fused_score == swapped[0].fused_score
    assert fused[0].chunk.chunk_id == good.chunk_id
    assert swapped[0].chunk.chunk_id == poor.chunk_id


def test_the_ordering_is_stable_across_runs() -> None:
    """Equal fused scores must not order by dict iteration chance.

    Without an explicit tie-break the same question could answer with the
    passages in a different order on each call, and citation ordinals would
    wander between identical requests.
    """
    a, b, c = chunk(1, distance=0.3), chunk(2, distance=0.3), chunk(3, distance=0.3)
    runs = [
        [f.chunk.chunk_id for f in reciprocal_rank_fusion({"vector": [a, b, c]})] for _ in range(5)
    ]
    assert all(run == runs[0] for run in runs)


def test_limit_trims_after_fusing_not_before() -> None:
    """Trimming first would discard the agreement that promotes a chunk."""
    first = chunk(1, distance=0.1)
    second = chunk(2, distance=0.2)
    third = chunk(3, distance=0.3)

    fused = reciprocal_rank_fusion({"vector": [first, second, third], "keyword": [third]}, limit=2)

    assert len(fused) == 2
    assert third.chunk_id in {f.chunk.chunk_id for f in fused}


def test_k_damps_the_advantage_of_the_top_position() -> None:
    a, b = chunk(1, distance=0.1), chunk(2, distance=0.2)

    sharp = reciprocal_rank_fusion({"vector": [a, b]}, k=1)
    flat = reciprocal_rank_fusion({"vector": [a, b]}, k=1000)

    sharp_gap = sharp[0].fused_score - sharp[1].fused_score
    flat_gap = flat[0].fused_score - flat[1].fused_score
    assert sharp_gap > flat_gap


def test_a_nonsense_k_is_refused_rather_than_dividing_by_zero() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        reciprocal_rank_fusion({"vector": [chunk(1, distance=0.1)]}, k=0)


def test_fusing_nothing_yields_nothing() -> None:
    assert reciprocal_rank_fusion({"vector": [], "keyword": []}) == []


class TestWeighting:
    """Arm weights, which exist to resolve ties that equal weights create."""

    def test_no_weights_and_unit_weights_rank_identically(self) -> None:
        """The conceptual path must provably not move.

        Routing is on by default, so every ordinary question now flows
        through the weighted code path. If that path were not exactly
        equivalent at 1.0, Phase 5a's behaviour would have changed silently
        for every question that is not an identifier lookup.
        """
        arms = {"vector": [chunk(1), chunk(2), chunk(3)], "keyword": [chunk(3), chunk(1)]}

        plain = reciprocal_rank_fusion(arms)
        explicit = reciprocal_rank_fusion(arms, weights={"vector": 1.0, "keyword": 1.0})
        empty = reciprocal_rank_fusion(arms, weights={})

        for other in (explicit, empty):
            assert [c.chunk.chunk_id for c in other] == [c.chunk.chunk_id for c in plain]
            assert [c.fused_score for c in other] == [c.fused_score for c in plain]

    def test_a_weight_breaks_the_tie_that_equal_weights_produce(self) -> None:
        """The measured defect from ADR-0013, in miniature.

        Two arms disagree symmetrically: each ranks a different chunk first
        and the other third. Unweighted that is an exact tie decided by
        chunk UUID; weighting the keyword arm decides it on evidence.
        """
        vector = [chunk(3), chunk(4), chunk(1)]
        keyword = [chunk(1), chunk(2), chunk(3)]

        tied = reciprocal_rank_fusion({"vector": vector, "keyword": keyword})
        assert tied[0].fused_score == tied[1].fused_score, "expected a genuine tie"

        routed = reciprocal_rank_fusion(
            {"vector": vector, "keyword": keyword}, weights={"keyword": 1.5}
        )
        assert routed[0].chunk.chunk_id == uuid.UUID(int=1)
        assert routed[0].fused_score > routed[1].fused_score

    def test_an_unnamed_arm_keeps_its_full_say(self) -> None:
        """Weighting one arm up must not quietly weight the others down."""
        arms = {"vector": [chunk(1)], "keyword": [chunk(2)]}

        plain = reciprocal_rank_fusion(arms)
        routed = reciprocal_rank_fusion(arms, weights={"keyword": 2.0})

        by_id = {c.chunk.chunk_id: c.fused_score for c in routed}
        base = {c.chunk.chunk_id: c.fused_score for c in plain}
        assert by_id[uuid.UUID(int=1)] == base[uuid.UUID(int=1)]
        assert by_id[uuid.UUID(int=2)] == pytest.approx(2 * base[uuid.UUID(int=2)])

    def test_a_zero_weight_silences_an_arm_without_dropping_its_chunks(self) -> None:
        """A silenced arm still contributes its candidates, just no score.

        That matters: zero is the honest way to say "ignore this arm's
        opinion", not "pretend it found nothing".
        """
        routed = reciprocal_rank_fusion(
            {"vector": [chunk(1)], "keyword": [chunk(2)]}, weights={"keyword": 0.0}
        )

        assert {c.chunk.chunk_id for c in routed} == {uuid.UUID(int=1), uuid.UUID(int=2)}
        assert routed[0].chunk.chunk_id == uuid.UUID(int=1)

    def test_a_negative_weight_is_refused(self) -> None:
        """It would mean "ranked highly by this arm counts against you",
        which would invert a result set rather than reweight it."""
        with pytest.raises(ValueError, match="negative"):
            reciprocal_rank_fusion({"vector": [chunk(1)]}, weights={"vector": -1.0})
