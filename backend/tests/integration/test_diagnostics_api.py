"""The owner-only diagnostics surface, end to end against a real Postgres.

Three claims only a live stack can settle.

**It is closed to everyone but the owner.** The permission matrix is checked
in the unit tests; what matters here is that the *endpoints* honour it,
including the one that costs an embedding call.

**The chunk view is tenant-isolated.** It is a new SQL path into
``document_chunks``, so it gets the same treatment ADR-0008 requires of
every other one: a second organisation retrieves nothing.

**The probe reports the real pipeline and records nothing.** A diagnostic
that writes rows would pollute the data it is meant to explain, and one that
reconstructed retrieval instead of running it would be free to be wrong.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.models.rag import RagConversation, RagMessage
from tests.integration.helpers import (
    Account,
    create_project,
    headers_for,
    join_organization,
    register,
)

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "documents"
SRS = "srs_payments.pdf"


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


@pytest.fixture
async def indexed(document_client: AsyncClient) -> tuple[Account, str, str]:
    account = await register(
        document_client, email="owner@kestrel.example.com", organization_name="Kestrel"
    )
    project = await create_project(document_client, account, "Payments Platform")
    document = await upload(document_client, account, project["id"])
    return account, project["id"], document["id"]


class TestPipelineSnapshot:
    async def test_an_owner_reads_the_configuration(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        account, _, _ = indexed

        response = await document_client.get("/api/v1/diagnostics/pipeline", headers=account.auth)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["chunking"]["size_chars"] > 0
        assert body["chunking"]["break_candidates"]
        assert body["retrieval"]["fusion_k"] == 60
        assert body["validation"]["min_overlap"] == 0.5

    async def test_the_response_carries_no_credential(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        """The unit guard checks the model; this checks the wire."""
        account, _, _ = indexed

        response = await document_client.get("/api/v1/diagnostics/pipeline", headers=account.auth)

        body = response.text.lower()
        for marker in ("api_key", "secret", "password", "token"):
            assert marker not in body, f"{marker!r} appeared in the snapshot"


class TestChunkInspection:
    async def test_it_shows_what_the_chunker_produced(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        account, _, document_id = indexed

        response = await document_client.get(
            f"/api/v1/diagnostics/documents/{document_id}/chunks", headers=account.auth
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["filename"] == SRS
        assert body["chunk_count"] >= 1
        assert len(body["chunks"]) == body["chunk_count"]

        first = body["chunks"][0]
        assert first["chunk_index"] == 0
        assert first["character_count"] == len(first["text"])
        assert first["page_start"] >= 1
        assert len(first["content_hash_prefix"]) == 12
        # Nothing precedes the first chunk, so it can overlap nothing.
        assert first["overlap_with_previous"] == 0

    async def test_the_overlap_is_measured_not_quoted(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        """The configured overlap is a ceiling, not a promise.

        The splitter prefers a real break point and takes one early, so what
        a chunk actually carries is at most the setting -- usually less. A
        view that printed the setting here would hide the one thing it
        exists to show.
        """
        account, _, document_id = indexed

        response = await document_client.get(
            f"/api/v1/diagnostics/documents/{document_id}/chunks", headers=account.auth
        )

        body = response.json()
        if body["chunk_count"] < 2:
            pytest.skip("fixture produced a single chunk; nothing to overlap")

        configured = body["configured_overlap_chars"]
        for chunk in body["chunks"][1:]:
            assert 0 <= chunk["overlap_with_previous"] <= configured

    async def test_another_organisation_sees_nothing(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        """ADR-0008, on the newest SQL path into ``document_chunks``."""
        _, _, document_id = indexed
        intruder = await register(
            document_client, email="owner@rival.example.com", organization_name="Rival"
        )

        response = await document_client.get(
            f"/api/v1/diagnostics/documents/{document_id}/chunks", headers=intruder.auth
        )

        # 404 rather than 403: a denial that distinguished "exists but is
        # not yours" from "does not exist" would confirm the document.
        assert response.status_code == 404, response.text


class TestProbe:
    async def test_it_reports_each_arm(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        account, project_id, _ = indexed

        response = await document_client.post(
            f"/api/v1/diagnostics/projects/{project_id}/retrieval-probe",
            json={"question": "What does REQ-010 say?"},
            headers=account.auth,
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["query_class"] == "lexical"
        assert body["strategy"] == "hybrid-rrf+lexical"

        [first_pass] = body["passes"]
        arms = {arm["arm"]: arm for arm in first_pass["arms"]}
        assert set(arms) == {"vector", "keyword", "fuzzy"}
        assert first_pass["weights"] == {"keyword": 1.5}

    async def test_the_fused_order_is_explained_by_the_arms(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        """Every fused hit names the arms that found it, with their ranks.

        This is the question the whole page exists to answer, so it is
        asserted against a real index rather than a fake.
        """
        account, project_id, _ = indexed

        response = await document_client.post(
            f"/api/v1/diagnostics/projects/{project_id}/retrieval-probe",
            json={"question": "What does REQ-010 say?"},
            headers=account.auth,
        )

        [first_pass] = response.json()["passes"]
        arms = {arm["arm"]: arm for arm in first_pass["arms"]}
        assert first_pass["fused"], "fusion should have produced an order"

        for hit in first_pass["fused"]:
            assert hit["ranks"], "a fused hit came from no arm at all"
            for arm_name, rank in hit["ranks"].items():
                listed = arms[arm_name]["hits"]
                assert listed[rank - 1]["chunk_index"] == hit["chunk_index"], (
                    f"{arm_name} rank {rank} does not hold this chunk"
                )

    async def test_the_probe_writes_nothing(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        """An inspection that left rows behind would pollute what it inspects."""
        from app.database.session import session_scope

        account, project_id, _ = indexed

        async with session_scope() as session:
            before_conversations = await session.scalar(
                select(func.count()).select_from(RagConversation)
            )
            before_messages = await session.scalar(select(func.count()).select_from(RagMessage))

        response = await document_client.post(
            f"/api/v1/diagnostics/projects/{project_id}/retrieval-probe",
            json={"question": "What does REQ-010 say?"},
            headers=account.auth,
        )
        assert response.status_code == 200, response.text

        async with session_scope() as session:
            after_conversations = await session.scalar(
                select(func.count()).select_from(RagConversation)
            )
            after_messages = await session.scalar(select(func.count()).select_from(RagMessage))

        assert after_conversations == before_conversations
        assert after_messages == before_messages


class TestOwnerOnlyOverTheWire:
    @pytest.fixture
    async def member(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> tuple[Account, str]:
        """A second user, admin in the owner's organisation.

        Admin rather than viewer on purpose: it is the strongest role that
        must still be refused, so a matrix edit that handed inspection to
        administrators fails here.
        """
        owner, _, _ = indexed
        other = await register(
            document_client, email="admin@kestrel.example.com", organization_name="Elsewhere"
        )
        await join_organization(
            user_id=other.user_id, organization_id=owner.organization_id, role="admin"
        )
        return other, owner.organization_id

    async def test_an_admin_cannot_read_the_configuration(
        self, document_client: AsyncClient, member: tuple[Account, str]
    ) -> None:
        account, organization_id = member

        response = await document_client.get(
            "/api/v1/diagnostics/pipeline", headers=headers_for(account, organization_id)
        )

        assert response.status_code == 403, response.text

    async def test_an_admin_cannot_inspect_chunks(
        self,
        document_client: AsyncClient,
        member: tuple[Account, str],
        indexed: tuple[Account, str, str],
    ) -> None:
        account, organization_id = member
        _, _, document_id = indexed

        response = await document_client.get(
            f"/api/v1/diagnostics/documents/{document_id}/chunks",
            headers=headers_for(account, organization_id),
        )

        assert response.status_code == 403, response.text

    async def test_an_admin_cannot_run_the_probe(
        self,
        document_client: AsyncClient,
        member: tuple[Account, str],
        indexed: tuple[Account, str, str],
    ) -> None:
        """The one that spends money is refused too."""
        account, organization_id = member
        _, project_id, _ = indexed

        response = await document_client.post(
            f"/api/v1/diagnostics/projects/{project_id}/retrieval-probe",
            json={"question": "What does REQ-010 say?"},
            headers=headers_for(account, organization_id),
        )

        assert response.status_code == 403, response.text

    async def test_the_admin_can_still_ask_questions(
        self,
        document_client: AsyncClient,
        member: tuple[Account, str],
        indexed: tuple[Account, str, str],
    ) -> None:
        """The denial is narrow. Losing diagnostics is not losing the product."""
        account, organization_id = member
        _, project_id, _ = indexed

        response = await document_client.post(
            f"/api/v1/projects/{project_id}/rag/ask",
            json={"question": "How long is the refund window?"},
            headers=headers_for(account, organization_id),
        )

        assert response.status_code == 200, response.text


class TestUnknownTargets:
    async def test_probing_a_project_that_does_not_exist(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        account, _, _ = indexed

        response = await document_client.post(
            "/api/v1/diagnostics/projects/00000000-0000-0000-0000-000000000000/retrieval-probe",
            json={"question": "anything"},
            headers=account.auth,
        )

        assert response.status_code == 404, response.text

    async def test_an_empty_question_is_rejected_before_it_costs_anything(
        self, document_client: AsyncClient, indexed: tuple[Account, str, str]
    ) -> None:
        """Validation, not an embedding call on whitespace."""
        account, project_id, _ = indexed

        response = await document_client.post(
            f"/api/v1/diagnostics/projects/{project_id}/retrieval-probe",
            json={"question": ""},
            headers=account.auth,
        )

        assert response.status_code == 422, response.text
