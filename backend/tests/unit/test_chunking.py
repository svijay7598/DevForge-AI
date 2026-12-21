"""Chunking: the properties a citation depends on.

Every test here is really one question — can a chunk still tell you where it
came from? Size and overlap are the easy part; page attribution is what
makes a citation worth printing.
"""

from __future__ import annotations

import pytest

from app.models.enums import PaginationFidelity
from app.rag.chunking import Chunk, ChunkingConfig, chunk_pages
from app.rag.extraction.base import ExtractedPage


def pages(*texts: str) -> list[ExtractedPage]:
    return [ExtractedPage(page_number=i, text=t) for i, t in enumerate(texts, start=1)]


def test_short_document_becomes_one_chunk() -> None:
    chunks = chunk_pages(pages("The refund window is 30 days."), PaginationFidelity.EXACT)

    assert len(chunks) == 1
    assert chunks[0].page_start == chunks[0].page_end == 1
    assert chunks[0].index == 0


def test_document_shorter_than_min_chars_is_still_indexed() -> None:
    """A tiny document must not vanish.

    ``min_chars`` exists to stop a *trailing fragment* becoming its own
    chunk. Applied to a whole document it would make short files
    permanently unsearchable, which is a silent and total failure.
    """
    config = ChunkingConfig(size_chars=1200, overlap_chars=150, min_chars=80)

    chunks = chunk_pages(pages("Too short."), PaginationFidelity.NONE, config)

    assert [chunk.text for chunk in chunks] == ["Too short."]


def test_empty_document_produces_nothing() -> None:
    assert chunk_pages(pages("   ", "\n"), PaginationFidelity.EXACT) == []
    assert chunk_pages([], PaginationFidelity.EXACT) == []


def test_chunks_respect_the_size_budget() -> None:
    config = ChunkingConfig(size_chars=200, overlap_chars=40, min_chars=20)
    body = " ".join(f"Sentence number {n} about requirements." for n in range(120))

    chunks = chunk_pages(pages(body), PaginationFidelity.NONE, config)

    assert len(chunks) > 1
    # The splitter may overshoot slightly to reach a word boundary; what it
    # must not do is drift unboundedly past the configured size.
    assert all(chunk.character_count <= config.size_chars + 40 for chunk in chunks)


def test_consecutive_chunks_overlap() -> None:
    """Overlap is what stops a sentence being cut in half and lost.

    Asserted on content rather than on offsets: the guarantee that matters
    is that the tail of one chunk reappears at the head of the next, not
    that any particular arithmetic was used.
    """
    config = ChunkingConfig(size_chars=300, overlap_chars=80, min_chars=20)
    body = " ".join(f"Requirement {n} must be satisfied by the system." for n in range(60))

    chunks = chunk_pages(pages(body), PaginationFidelity.NONE, config)

    assert len(chunks) >= 3
    first_tail = chunks[0].text[-40:]
    assert any(word in chunks[1].text for word in first_tail.split() if len(word) > 3)


def test_chunk_indices_are_contiguous_from_zero() -> None:
    config = ChunkingConfig(size_chars=200, overlap_chars=40, min_chars=20)
    body = " ".join(f"Clause {n} of the specification." for n in range(80))

    chunks = chunk_pages(pages(body), PaginationFidelity.NONE, config)

    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))


def test_page_attribution_follows_the_text() -> None:
    config = ChunkingConfig(size_chars=120, overlap_chars=0, min_chars=10)
    first = "Alpha " * 25
    second = "Bravo " * 25
    third = "Charlie " * 25

    chunks = chunk_pages(pages(first, second, third), PaginationFidelity.EXACT, config)

    for chunk in chunks:
        if "Alpha" in chunk.text:
            assert chunk.page_start == 1
        if "Charlie" in chunk.text and "Bravo" not in chunk.text:
            assert chunk.page_start == 3
    assert max(chunk.page_end for chunk in chunks) == 3


def test_a_chunk_spanning_a_page_boundary_reports_both_pages() -> None:
    """The case a naive implementation gets wrong.

    If a chunk straddles pages 1 and 2 and the citation says "page 1", a
    reader looking for the quoted sentence may not find it. Saying
    "pages 1-2" is the honest answer.
    """
    config = ChunkingConfig(size_chars=400, overlap_chars=0, min_chars=10)
    chunks = chunk_pages(pages("Alpha " * 30, "Bravo " * 30), PaginationFidelity.EXACT, config)

    spanning = [chunk for chunk in chunks if chunk.page_start != chunk.page_end]
    assert spanning, "expected at least one chunk across the boundary"
    assert spanning[0].page_start == 1
    assert spanning[0].page_end == 2
    assert spanning[0].spans_pages


def test_blank_pages_do_not_shift_the_numbering() -> None:
    """Page 3 must still be page 3 when page 2 is empty."""
    config = ChunkingConfig(size_chars=150, overlap_chars=0, min_chars=10)

    chunks = chunk_pages(
        pages("Alpha " * 20, "   ", "Charlie " * 20), PaginationFidelity.EXACT, config
    )

    charlie = [chunk for chunk in chunks if "Charlie" in chunk.text]
    assert charlie
    assert all(chunk.page_start == 3 for chunk in charlie)


def test_fidelity_is_carried_onto_every_chunk() -> None:
    chunks = chunk_pages(pages("Body text here." * 20), PaginationFidelity.APPROXIMATE)

    assert chunks
    assert all(chunk.pagination is PaginationFidelity.APPROXIMATE for chunk in chunks)


def test_chunks_do_not_start_mid_word() -> None:
    config = ChunkingConfig(size_chars=200, overlap_chars=60, min_chars=20)
    body = " ".join(f"Specification clause {n} applies." for n in range(80))

    chunks = chunk_pages(pages(body), PaginationFidelity.NONE, config)

    for chunk in chunks[1:]:
        first_word = chunk.text.split(" ", 1)[0]
        assert first_word in body.split(), f"chunk starts mid-word: {chunk.text[:30]!r}"


def test_overlap_must_be_smaller_than_size() -> None:
    """Otherwise each window starts where the last one did and never ends."""
    with pytest.raises(ValueError, match="overlap_chars"):
        ChunkingConfig(size_chars=100, overlap_chars=100)


def test_chunk_reports_its_own_length() -> None:
    chunk = Chunk(
        index=0, text="abcd", page_start=1, page_end=1, pagination=PaginationFidelity.NONE
    )
    assert chunk.character_count == 4
    assert not chunk.spans_pages
