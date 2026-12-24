"""The rule that separates "still working" from "stranded".

A document short of INDEXED used to be reported as pending regardless of
whether anything was actually going to move it. The UI rendered that as
"still processing -- questions will work once they finish", which for a
document uploaded before indexing existed was a promise that could never
land. These tests pin the distinction rather than the wording.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.models.document import INDEXING_STALE_AFTER, indexing_is_stalled
from app.models.enums import ChunkStatus, DocumentStatus

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
JUST_NOW = NOW - timedelta(seconds=5)
LONG_AGO = NOW - INDEXING_STALE_AFTER - timedelta(minutes=1)


def stalled(status: str, indexing: str, updated: datetime) -> bool:
    return indexing_is_stalled(status=status, indexing_status=indexing, updated_at=updated, now=NOW)


@pytest.mark.parametrize("doc_status", [s.value for s in DocumentStatus])
def test_an_indexed_document_is_never_stalled(doc_status: str) -> None:
    """Whatever extraction did, the corpus has it. Nothing is owed."""
    assert stalled(doc_status, ChunkStatus.INDEXED.value, LONG_AGO) is False


@pytest.mark.parametrize("doc_status", [s.value for s in DocumentStatus])
def test_a_failed_index_is_never_stalled(doc_status: str) -> None:
    """Failure is already reported, and has its own affordance. Counting it
    as stalled too would show the user the same document twice."""
    assert stalled(doc_status, ChunkStatus.FAILED.value, LONG_AGO) is False


def test_a_fresh_upload_is_in_flight_not_stalled() -> None:
    assert stalled(DocumentStatus.PENDING.value, ChunkStatus.PENDING.value, JUST_NOW) is False


def test_a_document_being_extracted_right_now_is_in_flight() -> None:
    assert stalled(DocumentStatus.PROCESSING.value, ChunkStatus.CHUNKING.value, JUST_NOW) is False


def test_a_document_stuck_in_processing_is_stalled_once_it_goes_cold() -> None:
    """The lost-task case: the worker died between BRPOP and completion, so
    the row says PROCESSING and no job exists to finish it."""
    assert stalled(DocumentStatus.PROCESSING.value, ChunkStatus.PENDING.value, LONG_AGO) is True


def test_a_document_that_extracted_but_was_never_indexed_is_stalled() -> None:
    """The case that prompted all of this: uploaded before indexing existed.
    READY, extracted perfectly, and invisible to every question."""
    assert stalled(DocumentStatus.READY.value, ChunkStatus.PENDING.value, JUST_NOW) is True


def test_being_recently_touched_does_not_rescue_a_ready_document() -> None:
    """Recency only means anything while extraction could still be running.
    A READY document has nowhere left to go on its own, so the clock is
    irrelevant -- otherwise re-saving a row would hide the problem."""
    assert stalled(DocumentStatus.READY.value, ChunkStatus.EMBEDDING.value, NOW) is True


def test_a_failed_extraction_pending_index_is_stalled() -> None:
    assert stalled(DocumentStatus.FAILED.value, ChunkStatus.PENDING.value, JUST_NOW) is True


def test_the_boundary_is_not_stalled_until_it_is_passed() -> None:
    """Exactly at the threshold the document is still given the benefit of
    the doubt; a second later it is not."""
    edge = NOW - INDEXING_STALE_AFTER
    assert stalled(DocumentStatus.PROCESSING.value, ChunkStatus.PENDING.value, edge) is True
    inside = edge + timedelta(seconds=1)
    assert stalled(DocumentStatus.PROCESSING.value, ChunkStatus.PENDING.value, inside) is False


def test_the_window_is_generous_enough_to_never_libel_a_live_job() -> None:
    """Processing takes seconds. If this is ever tightened to the point of
    racing a slow worker, the banner starts lying in the other direction."""
    assert timedelta(minutes=5) <= INDEXING_STALE_AFTER
