"""Hybrid retrieval against a real Postgres: FTS, trigram, and the loop.

Two things can only be proved here and not in a unit test.

**The typo case.** ``refnud`` matches *no lexeme at all* -- a misspelling
is not a word the corpus contains -- while ``word_similarity('refnud',
'refund')`` measures 0.429 on this fixture, above the 0.4 floor the fuzzy
arm uses. That gap is the reason the fuzzy arm exists, and a fake store
would let it be asserted into existence rather than measured.

**That full text answers a question at all.** ``plainto_tsquery`` ANDs every
term it produces, so "What does REQ-010 say?" matched nothing in a corpus
that plainly contains REQ-010 -- no chunk also contains "say". Only a real
Postgres shows that; the arm looked fine in every unit test.

**Tenant isolation on two new SQL paths.** ``lexical.py`` adds the first new
ways into ``document_chunks`` since Phase 4. Both are asserted the way Phase 4
asserted the vector path: a second organisation retrieves *zero*, from the
store itself, not from a filter applied somewhere downstream.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.database.session import session_scope
from app.models.rag import DocumentChunk
from app.vectorstore.lexical import PgLexicalStore
from tests.integration.helpers import Account, create_project, register

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "documents"
SRS = "srs_payments.pdf"


async def upload_and_index(
    client: AsyncClient, account: Account, project_id: str, *, name: str = SRS
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": (name, (FIXTURES / name).read_bytes(), "application/pdf")},
        params={"kind": "srs"},
        headers=account.auth,
    )
    assert response.status_code == 201, response.text
    document_id = response.json()["id"]

    settled = await client.get(f"/api/v1/documents/{document_id}", headers=account.auth)
    assert settled.status_code == 200, settled.text
    assert settled.json()["status"] == "ready"
    return settled.json()


async def ask(
    client: AsyncClient, account: Account, project_id: str, question: str, **extra: Any
) -> Any:
    return await client.post(
        f"/api/v1/projects/{project_id}/rag/ask",
        json={"question": question, **extra},
        headers=account.auth,
    )


@pytest.fixture
async def indexed(document_client: AsyncClient) -> tuple[Account, str]:
    """One organisation with the SRS uploaded and indexed."""
    account = await register(
        document_client, email="owner@orchid.example.com", organization_name="Orchid"
    )
    project = await create_project(document_client, account, "Payments Platform")
    await upload_and_index(document_client, account, project["id"])
    return account, project["id"]


def store_for(session: Any, account: Account) -> PgLexicalStore:
    return PgLexicalStore(session, organization_id=uuid.UUID(account.organization_id))


class TestGeneratedColumn:
    async def test_existing_chunks_became_searchable_without_a_backfill(
        self, indexed: tuple[Account, str]
    ) -> None:
        """``text_search`` is a STORED generated column, so indexing writes
        it as a side effect of writing ``text``. If that were ever changed to
        an application-populated column, this is what would notice."""
        async with session_scope() as session:
            populated = await session.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(DocumentChunk.text_search.is_not(None))
            )
            total = await session.scalar(select(func.count()).select_from(DocumentChunk))

        assert total and total > 0
        assert populated == total


class TestTheTypoCase:
    async def test_full_text_finds_the_correctly_spelled_query(
        self, indexed: tuple[Account, str]
    ) -> None:
        account, project_id = indexed
        async with session_scope() as session:
            hits = await store_for(session, account).search_fulltext(
                query="refund window", project_id=uuid.UUID(project_id)
            )

        assert hits, "REQ-010 is literally about the refund window"

    async def test_full_text_has_nothing_to_say_about_a_misspelling(
        self, indexed: tuple[Account, str]
    ) -> None:
        """Not 'fewer results' -- none at all. A typo is not a lexeme, so
        full text cannot rank it however the query is built."""
        account, project_id = indexed
        async with session_scope() as session:
            hits = await store_for(session, account).search_fulltext(
                query="refnud", project_id=uuid.UUID(project_id)
            )

        assert hits == []

    async def test_trigram_survives_the_typo(self, indexed: tuple[Account, str]) -> None:
        """Same word, same corpus, same instant -- the other arm finds it."""
        account, project_id = indexed
        async with session_scope() as session:
            hits = await store_for(session, account).search_fuzzy(
                query="refnud", project_id=uuid.UUID(project_id)
            )

        assert hits, "word_similarity should still match the misspelling"
        assert all("fuzzy" in hit.sources for hit in hits)

    async def test_lexical_hits_do_not_pretend_to_have_a_distance(
        self, indexed: tuple[Account, str]
    ) -> None:
        """A ``ts_rank`` is not a cosine distance. Reporting one as the other
        would put a number in the UI that means nothing."""
        account, project_id = indexed
        async with session_scope() as session:
            hits = await store_for(session, account).search_fulltext(
                query="refund", project_id=uuid.UUID(project_id)
            )

        assert hits
        assert all(hit.distance is None for hit in hits)


class TestIdentifiers:
    async def test_a_natural_language_question_still_reaches_full_text(
        self, indexed: tuple[Account, str]
    ) -> None:
        """The regression that shipped silently: under ``plainto_tsquery``
        alone this returned nothing, because no chunk contains "say"."""
        account, project_id = indexed
        async with session_scope() as session:
            hits = await store_for(session, account).search_fulltext(
                query="What does REQ-010 say?", project_id=uuid.UUID(project_id)
            )

        assert hits, "an arm that abstains on every question is not an arm"
        assert "REQ-010" in hits[0].text, "the best-ranked chunk should be the one asked about"

    async def test_full_text_matches_an_exact_identifier(
        self, indexed: tuple[Account, str]
    ) -> None:
        """``REQ-010`` is the case the vector arm is weak on: an identifier
        carries no meaning for an embedding model to match."""
        account, project_id = indexed
        async with session_scope() as session:
            hits = await store_for(session, account).search_fulltext(
                query="REQ-010", project_id=uuid.UUID(project_id)
            )

        assert hits
        assert any("REQ-010" in hit.text for hit in hits)


class TestTenantIsolation:
    """A second organisation must retrieve zero from both new SQL paths."""

    @pytest.fixture
    async def outsider(self, document_client: AsyncClient) -> Account:
        return await register(
            document_client, email="outsider@rival.example.com", organization_name="Rival"
        )

    async def test_full_text_returns_nothing_across_organizations(
        self, indexed: tuple[Account, str], outsider: Account
    ) -> None:
        _, project_id = indexed
        async with session_scope() as session:
            hits = await store_for(session, outsider).search_fulltext(
                query="refund window", project_id=uuid.UUID(project_id)
            )

        assert hits == []

    async def test_fuzzy_returns_nothing_across_organizations(
        self, indexed: tuple[Account, str], outsider: Account
    ) -> None:
        _, project_id = indexed
        async with session_scope() as session:
            hits = await store_for(session, outsider).search_fuzzy(
                query="refund window", project_id=uuid.UUID(project_id)
            )

        assert hits == []

    async def test_vocabulary_does_not_leak_corpus_terms(
        self, indexed: tuple[Account, str], outsider: Account
    ) -> None:
        """Reformulation repairs a typo by reading terms out of the corpus.
        Doing that across a tenant boundary would leak another organisation's
        vocabulary one word at a time -- quietly, and without any document
        ever being returned."""
        _, project_id = indexed
        async with session_scope() as session:
            theirs = await store_for(session, outsider).vocabulary(
                project_id=uuid.UUID(project_id), terms=["refnud", "merchnat"]
            )

        assert theirs == {}

    async def test_the_ask_endpoint_refuses_a_foreign_project(
        self, document_client: AsyncClient, indexed: tuple[Account, str], outsider: Account
    ) -> None:
        _, project_id = indexed

        response = await ask(document_client, outsider, project_id, "refund window")

        assert response.status_code in (403, 404), response.text


class TestTheLoop:
    async def test_a_misspelled_question_is_repaired_and_answered(
        self, document_client: AsyncClient, indexed: tuple[Account, str]
    ) -> None:
        """The whole phase in one assertion: a question full-text alone
        cannot match comes back answered, and the response says why."""
        account, project_id = indexed

        response = await ask(document_client, account, project_id, "How long is the refnud window?")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "answered"
        assert "thirty calendar days" in body["answer"]["content"]

    async def test_the_response_reports_what_retrieval_did(
        self, document_client: AsyncClient, indexed: tuple[Account, str]
    ) -> None:
        account, project_id = indexed

        response = await ask(document_client, account, project_id, "How long is the refund window?")

        body = response.json()
        answer = body["answer"]
        assert answer["retrieval_strategy"] == "hybrid-rrf"
        assert answer["retrieval_attempts"] >= 1
        assert answer["citations"]
        assert answer["citations"][0]["retrieval_sources"]

    async def test_an_unanswerable_question_still_refuses_with_a_reason(
        self, document_client: AsyncClient, indexed: tuple[Account, str]
    ) -> None:
        """Hybrid search must not turn 'no evidence' into a confident answer.
        Three arms mean three ways to surface something irrelevant."""
        account, project_id = indexed

        response = await ask(
            document_client,
            account,
            project_id,
            "What is the airspeed velocity of an unladen swallow?",
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "insufficient_evidence"
        assert body["answer"]["retrieval_grade_reason"]

    async def test_the_phase_four_milestone_still_holds(
        self, document_client: AsyncClient, indexed: tuple[Account, str]
    ) -> None:
        """Hybrid retrieval changes what reaches the model. The citation that
        made Phase 4's milestone checkable has to survive that."""
        account, project_id = indexed

        response = await ask(document_client, account, project_id, "How long is the refund window?")

        citation = response.json()["answer"]["citations"][0]
        assert citation["document_filename"] == SRS
        assert citation["page_start"] <= 2 <= citation["page_end"]
        assert citation["pagination_fidelity"] == "exact"
