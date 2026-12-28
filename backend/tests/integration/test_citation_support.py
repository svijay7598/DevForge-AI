"""Routing and citation support, end to end against a real Postgres.

Two claims this phase makes that only a live stack can settle.

**Routing is wired to a real index.** The question is classified, the
keyword arm is weighted, and the ordinary case does not move. Note what this
file does *not* claim: the ADR-0013 tie cannot be reproduced here, because
it needs a vector arm that disagrees with the keyword arm and the offline
embedder the suite runs does not. That mechanism is pinned in the unit
tests, where the disagreement can be constructed exactly.

**A citation says whether it holds up.** The default answer provider echoes
its passages, so every citation it produces is trivially supported. To test
the interesting case the generator is replaced with one that makes a claim
its passage does not contain — which is exactly the failure a reader cannot
detect unaided, and the one this phase exists to surface.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.deps import get_answer_generator
from app.models.enums import CitationSupport, RagAnswerStatus
from app.schemas.generation import GeneratedAnswer, Passage, Turn
from tests.integration.helpers import Account, create_project, register

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "documents"
SRS = "srs_payments.pdf"


class ScriptedGenerator:
    """Returns a fixed answer, so validation has something to judge."""

    def __init__(self, text: str, cited: tuple[int, ...]) -> None:
        self.text = text
        self.cited = cited

    async def generate(
        self,
        *,
        question: str,
        passages: list[Passage],
        history: list[Turn],
        project_preferences: dict[str, object] | None = None,
    ) -> GeneratedAnswer:
        return GeneratedAnswer(
            text=self.text,
            status=RagAnswerStatus.ANSWERED,
            cited_ordinals=self.cited,
            requested_provider="stub",
            requested_model="stub:test",
            actual_provider="stub",
            actual_model="stub:test",
        )


async def upload(client: AsyncClient, account: Account, project_id: str) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": (SRS, (FIXTURES / SRS).read_bytes(), "application/pdf")},
        params={"kind": "srs"},
        headers=account.auth,
    )
    assert response.status_code == 201, response.text
    document_id = response.json()["id"]
    settled = await client.get(f"/api/v1/documents/{document_id}", headers=account.auth)
    assert settled.json()["status"] == "ready", settled.text
    return settled.json()


async def ask(client: AsyncClient, account: Account, project_id: str, question: str) -> Any:
    return await client.post(
        f"/api/v1/projects/{project_id}/rag/ask",
        json={"question": question},
        headers=account.auth,
    )


@pytest.fixture
async def indexed(document_client: AsyncClient) -> tuple[Account, str]:
    account = await register(
        document_client, email="owner@orchid.example.com", organization_name="Orchid"
    )
    project = await create_project(document_client, account, "Payments Platform")
    await upload(document_client, account, project["id"])
    return account, project["id"]


class TestRouting:
    async def test_an_identifier_question_surfaces_the_right_requirement(
        self, document_client: AsyncClient, indexed: tuple[Account, str]
    ) -> None:
        """A regression guard, and deliberately not billed as more.

        This passes with routing switched off, and that was worth finding
        out: the suite runs the offline ``hashed-bow-v1`` embedder, whose
        vector arm already ranks the REQ-010 chunk first, so both arms agree
        and weighting changes the scores without changing the order. The tie
        ADR-0013 recorded needs an embedder whose vector arm *disagrees* --
        it was measured against Azure embeddings on the live stack.

        The mechanism is therefore proved where the disagreement can be
        constructed: ``test_rank_fusion.TestWeighting`` and
        ``test_retrieval_pipeline.TestRouting``. What this asserts is that
        the wiring reaches a real index and does not break the ordinary
        case -- which is exactly what an integration test should carry.
        """
        account, project_id = indexed

        response = await ask(document_client, account, project_id, "What does REQ-010 say?")

        assert response.status_code == 200, response.text
        citations = response.json()["answer"]["citations"]
        assert citations, "an identifier question should retrieve something"
        assert "REQ-010" in citations[0]["snippet"]

    async def test_the_question_is_reported_as_a_lexical_one(
        self, document_client: AsyncClient, indexed: tuple[Account, str]
    ) -> None:
        account, project_id = indexed

        response = await ask(document_client, account, project_id, "What does REQ-010 say?")

        answer = response.json()["answer"]
        assert answer["query_class"] == "lexical"
        assert answer["retrieval_strategy"] == "hybrid-rrf+lexical"

    async def test_an_ordinary_question_is_not_rerouted(
        self, document_client: AsyncClient, indexed: tuple[Account, str]
    ) -> None:
        """Phase 5a's behaviour has to be exactly preserved for everything
        that is not an identifier lookup."""
        account, project_id = indexed

        response = await ask(document_client, account, project_id, "How long is the refund window?")

        answer = response.json()["answer"]
        assert answer["query_class"] == "conceptual"
        assert answer["retrieval_strategy"] == "hybrid-rrf"
        assert "thirty calendar days" in answer["content"]


class TestCitationSupport:
    @pytest.fixture
    async def scripted(self, document_app, indexed):  # type: ignore[no-untyped-def]
        """A client whose generator says whatever a test needs it to."""

        def client_for(text: str, cited: tuple[int, ...]) -> AsyncClient:
            document_app.dependency_overrides[get_answer_generator] = lambda: ScriptedGenerator(
                text, cited
            )
            return AsyncClient(transport=ASGITransport(app=document_app), base_url="http://test")

        return client_for

    async def test_a_claim_its_passage_supports_is_marked_supported(
        self, scripted, indexed: tuple[Account, str]
    ) -> None:  # type: ignore[no-untyped-def]
        account, project_id = indexed
        answer = "The refund window is thirty calendar days from the date of delivery. [1]"

        async with scripted(answer, (1,)) as client:
            response = await ask(client, account, project_id, "How long is the refund window?")

        citation = response.json()["answer"]["citations"][0]
        assert citation["support"] == CitationSupport.SUPPORTED.value

    async def test_a_claim_its_passage_contradicts_is_flagged(
        self, scripted, indexed: tuple[Account, str]
    ) -> None:  # type: ignore[no-untyped-def]
        """The failure a reader cannot detect unaided: a confident sentence,
        a real citation, and a figure the passage never states."""
        account, project_id = indexed
        answer = "The refund window is 14 calendar days from the date of delivery. [1]"

        async with scripted(answer, (1,)) as client:
            response = await ask(client, account, project_id, "How long is the refund window?")

        citation = response.json()["answer"]["citations"][0]
        assert citation["support"] == CitationSupport.UNSUPPORTED.value
        assert "14" in citation["support_detail"]

    async def test_an_uncited_answer_is_not_accused(
        self, scripted, indexed: tuple[Account, str]
    ) -> None:  # type: ignore[no-untyped-def]
        """Every retrieved passage is recorded when the model cites none, so
        the reader can check the answer. None of them is a claim of support,
        and marking them would be a wall of false alarms."""
        account, project_id = indexed

        async with scripted("An answer with no markers at all.", ()) as client:
            response = await ask(client, account, project_id, "How long is the refund window?")

        citations = response.json()["answer"]["citations"]
        assert citations, "an uncited answer still records what it saw"
        assert all(citation["support"] is None for citation in citations)

    async def test_a_conversation_reread_later_still_carries_its_verdicts(
        self, scripted, indexed: tuple[Account, str]
    ) -> None:  # type: ignore[no-untyped-def]
        """The verdict is persisted, not recomputed per response."""
        account, project_id = indexed
        answer = "The refund window is 14 calendar days. [1]"

        async with scripted(answer, (1,)) as client:
            asked = await ask(client, account, project_id, "How long is the refund window?")
            conversation_id = asked.json()["conversation_id"]
            reread = await client.get(
                f"/api/v1/rag/conversations/{conversation_id}", headers=account.auth
            )

        assert reread.status_code == 200, reread.text
        assistant = [m for m in reread.json()["messages"] if m["role"] == "assistant"]
        assert assistant[0]["citations"][0]["support"] == CitationSupport.UNSUPPORTED.value


class TestTenantIsolationStillHolds:
    async def test_a_second_organization_cannot_ask_this_project(
        self, document_client: AsyncClient, indexed: tuple[Account, str]
    ) -> None:
        """Phase 5b adds a dependency to every RAG route. Re-assert the
        boundary rather than assume threading a new argument left it alone."""
        _, project_id = indexed
        outsider = await register(
            document_client, email="outsider@rival.example.com", organization_name="Rival"
        )

        response = await ask(document_client, outsider, project_id, "What does REQ-010 say?")

        assert response.status_code in (403, 404), response.text
        assert uuid.UUID(project_id)
