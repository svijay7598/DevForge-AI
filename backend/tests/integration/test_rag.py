"""Retrieval chat, end to end.

The milestone this phase was built for is
:meth:`TestMilestone.test_upload_a_specification_then_ask_about_it`: upload
an SRS PDF, ask a question, get an answer whose citation names the document
and the page the sentence is actually on.

Everything runs through the real pipeline — the real chunker, the real
embedder, real pgvector, the real HNSW index. Only the *model* is the mock
provider, which is also how CI and an unconfigured deployment run.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.database.session import session_scope
from app.models.document import Document
from app.models.enums import ChunkStatus, DocumentStatus
from app.models.rag import DocumentChunk, LlmUsage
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
    client: AsyncClient,
    account: Account,
    project_id: str,
    question: str,
    **extra: Any,
) -> Any:
    return await client.post(
        f"/api/v1/projects/{project_id}/rag/ask",
        json={"question": question, **extra},
        headers=account.auth,
    )


@pytest.fixture
async def workspace(document_client: AsyncClient) -> tuple[Account, str]:
    account = await register(
        document_client, email="owner@orchid.example.com", organization_name="Orchid"
    )
    project = await create_project(document_client, account, "Payments Platform")
    return account, project["id"]


class TestMilestone:
    async def test_upload_a_specification_then_ask_about_it(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Phase 4's milestone, asserted end to end.

        The page assertion is the part that matters. REQ-010 — the refund
        window — is on page 2 of the fixture, and a citation that did not
        say so would be a citation nobody could check.
        """
        account, project_id = workspace
        document = await upload_and_index(document_client, account, project_id)

        response = await ask(document_client, account, project_id, "How long is the refund window?")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "answered"
        assert body["retrieved"] > 0

        answer = body["answer"]
        assert "thirty calendar days" in answer["content"]
        assert answer["citations"], "an answer with no citation is not checkable"

        citation = answer["citations"][0]
        assert citation["document_filename"] == SRS
        assert citation["document_id"] == document["id"]
        assert citation["page_start"] <= 2 <= citation["page_end"]
        assert citation["pagination_fidelity"] == "exact"
        assert "refund window" in citation["snippet"]

    async def test_the_answer_is_grounded_in_what_it_cited(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)

        response = await ask(document_client, account, project_id, "How is data at rest encrypted?")

        body = response.json()
        assert body["grounded"] is True
        assert "AES-256" in body["answer"]["content"]
        assert "[1]" in body["answer"]["content"]


class TestIsolation:
    async def test_another_organisation_cannot_retrieve_these_chunks(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """The filter is a WHERE clause, so a foreign tenant's corpus is not
        merely ranked lower — it is not in the result set at all."""
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)

        intruder = await register(
            document_client, email="rival@zenith.example.com", organization_name="Zenith"
        )
        rival_project = await create_project(document_client, intruder, "Rival Platform")

        response = await ask(
            document_client, intruder, rival_project["id"], "How long is the refund window?"
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["retrieved"] == 0
        assert body["status"] == "insufficient_evidence"
        assert "thirty calendar days" not in body["answer"]["content"]

    async def test_another_project_in_the_same_organisation_is_also_excluded(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """The phase's stated correctness risk.

        A post-filter on the global top-k would have found this document
        first and then discarded it, leaving the second project with an
        empty answer *and* having read another project's text into the
        process. A pre-filter never retrieves it.
        """
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)
        other = await create_project(document_client, account, "Loyalty Platform")

        response = await ask(
            document_client, account, other["id"], "How long is the refund window?"
        )

        body = response.json()
        assert body["retrieved"] == 0
        assert body["status"] == "insufficient_evidence"

    async def test_a_conversation_cannot_be_read_across_organisations(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)
        asked = await ask(document_client, account, project_id, "What is REQ-010?")
        conversation_id = asked.json()["conversation_id"]

        intruder = await register(
            document_client, email="snoop@zenith.example.com", organization_name="Zenith"
        )

        response = await document_client.get(
            f"/api/v1/rag/conversations/{conversation_id}", headers=intruder.auth
        )

        assert response.status_code == 404

    async def test_document_filter_cannot_widen_past_the_project(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """``document_ids`` narrows. Naming a foreign document returns
        nothing rather than reaching it."""
        account, project_id = workspace
        foreign = await upload_and_index(document_client, account, project_id)
        other = await create_project(document_client, account, "Loyalty Platform")

        response = await ask(
            document_client,
            account,
            other["id"],
            "How long is the refund window?",
            document_ids=[foreign["id"]],
        )

        assert response.json()["retrieved"] == 0


class TestRbac:
    async def test_a_viewer_may_read_but_not_ask(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Asking spends the organisation's quota, so it is a higher bar
        than reading what someone else already asked."""
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)
        asked = await ask(document_client, account, project_id, "What is REQ-010?")
        conversation_id = asked.json()["conversation_id"]

        viewer = await register(
            document_client, email="viewer@orchid.example.com", organization_name="Viewer Co"
        )
        await join_organization(
            user_id=viewer.user_id, organization_id=account.organization_id, role="viewer"
        )
        add = await document_client.post(
            f"/api/v1/projects/{project_id}/members",
            json={"user_id": viewer.user_id, "role": "viewer"},
            headers=account.auth,
        )
        assert add.status_code in (200, 201), add.text
        viewer_headers = headers_for(viewer, account.organization_id)

        readable = await document_client.get(
            f"/api/v1/rag/conversations/{conversation_id}", headers=viewer_headers
        )
        refused = await document_client.post(
            f"/api/v1/projects/{project_id}/rag/ask",
            json={"question": "What is REQ-020?"},
            headers=viewer_headers,
        )

        assert readable.status_code == 200
        assert refused.status_code == 403

    async def test_an_unauthenticated_request_is_refused(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        _, project_id = workspace

        response = await document_client.post(
            f"/api/v1/projects/{project_id}/rag/ask", json={"question": "anything"}
        )

        assert response.status_code == 401


class TestEvidence:
    async def test_a_question_with_no_matching_content_says_so(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """ "I do not know" is a correct answer, not a malfunction, and it
        must not be dressed up as one."""
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)

        response = await ask(
            document_client,
            account,
            project_id,
            "What is the maximum altitude of the weather balloon fleet?",
        )

        body = response.json()
        assert body["status"] == "insufficient_evidence"
        assert body["answer"]["citations"] == []

    async def test_asking_an_unindexed_project_is_not_an_error(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, _ = workspace
        empty = await create_project(document_client, account, "Nothing Uploaded Yet")

        response = await ask(document_client, account, empty["id"], "Anything at all?")

        assert response.status_code == 200
        assert response.json()["status"] == "insufficient_evidence"

    async def test_a_blank_question_is_rejected(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace

        response = await ask(document_client, account, project_id, "   ")

        assert response.status_code == 422


class TestIndexLifecycle:
    async def test_indexing_state_is_reported_on_the_document(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)

        response = await document_client.get(
            f"/api/v1/projects/{project_id}/rag/status", headers=account.auth
        )

        body = response.json()
        assert body["chunk_count"] > 0
        assert body["indexed_documents"] == 1
        assert body["failed_documents"] == 0
        # The offline backend matches words, not meaning. Said out loud in
        # the API so nobody mistakes these results for the real model's.
        assert body["semantic"] is False
        assert body["embedding_model"] == "hashed-bow-v1"

    async def test_a_document_that_never_indexed_is_stalled_not_pending(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """The shape of every document uploaded before indexing existed:
        extraction succeeded, nothing ever embedded it, and it will sit that
        way for ever. Reporting it as pending told the user it was still
        processing and that questions would work once it finished. Neither
        half was true."""
        account, project_id = workspace
        document = await upload_and_index(document_client, account, project_id)

        async with session_scope() as session:
            row = await session.get(Document, uuid.UUID(document["id"]))
            assert row is not None
            row.status = DocumentStatus.READY.value
            row.indexing_status = ChunkStatus.PENDING.value

        response = await document_client.get(
            f"/api/v1/projects/{project_id}/rag/status", headers=account.auth
        )

        body = response.json()
        assert body["stalled_documents"] == 1
        assert body["pending_documents"] == 0
        assert body["indexed_documents"] == 0

    async def test_a_document_still_being_processed_is_pending_not_stalled(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """The other direction matters just as much: calling a live job
        stranded would send the user off to re-index something that was
        about to finish on its own."""
        account, project_id = workspace
        document = await upload_and_index(document_client, account, project_id)

        async with session_scope() as session:
            row = await session.get(Document, uuid.UUID(document["id"]))
            assert row is not None
            row.status = DocumentStatus.PROCESSING.value
            row.indexing_status = ChunkStatus.PENDING.value

        response = await document_client.get(
            f"/api/v1/projects/{project_id}/rag/status", headers=account.auth
        )

        body = response.json()
        assert body["pending_documents"] == 1
        assert body["stalled_documents"] == 0

    async def test_the_document_itself_reports_whether_it_is_stranded(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """The retry affordance keys on this field, so it has to reach the
        client. It did not exist on the response at all until now, which is
        why the only thing the UI could gate on was extraction failure."""
        account, project_id = workspace
        document = await upload_and_index(document_client, account, project_id)

        fresh = await document_client.get(
            f"/api/v1/documents/{document['id']}", headers=account.auth
        )
        assert fresh.json()["indexing_stalled"] is False

        async with session_scope() as session:
            row = await session.get(Document, uuid.UUID(document["id"]))
            assert row is not None
            row.status = DocumentStatus.READY.value
            row.indexing_status = ChunkStatus.PENDING.value

        stranded = await document_client.get(
            f"/api/v1/documents/{document['id']}", headers=account.auth
        )
        assert stranded.json()["indexing_stalled"] is True
        assert stranded.json()["indexing_status"] == "pending"

    async def test_reuploading_the_same_document_does_not_duplicate_chunks(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Re-ingestion replaces. Two generations of chunks in one index
        would both be citable and would disagree."""
        account, project_id = workspace
        document = await upload_and_index(document_client, account, project_id)

        async with session_scope() as session:
            before = await session.execute(
                select(func.count())
                .select_from(DocumentChunk)
                .where(DocumentChunk.document_id == uuid.UUID(document["id"]))
            )
            first_count = int(before.scalar_one())

        reprocess = await document_client.post(
            f"/api/v1/documents/{document['id']}/reprocess", headers=account.auth
        )
        assert reprocess.status_code in (200, 202), reprocess.text

        async with session_scope() as session:
            after = await session.execute(
                select(func.count())
                .select_from(DocumentChunk)
                .where(DocumentChunk.document_id == uuid.UUID(document["id"]))
            )
            assert int(after.scalar_one()) == first_count

    async def test_deleting_a_document_removes_it_from_the_index(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Deletion has to be true at the index level.

        A soft-deleted document whose vectors remain is still the nearest
        neighbour to a query; retrieval that has to remember to exclude it
        is retrieval that will one day forget.
        """
        account, project_id = workspace
        document = await upload_and_index(document_client, account, project_id)

        deleted = await document_client.delete(
            f"/api/v1/documents/{document['id']}", headers=account.auth
        )
        assert deleted.status_code == 204, deleted.text

        async with session_scope() as session:
            remaining = await session.execute(
                select(func.count())
                .select_from(DocumentChunk)
                .where(DocumentChunk.document_id == uuid.UUID(document["id"]))
            )
            assert int(remaining.scalar_one()) == 0

        response = await ask(document_client, account, project_id, "How long is the refund window?")
        assert response.json()["retrieved"] == 0

    async def test_a_scan_with_no_text_indexes_to_nothing_without_failing(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Indexed-with-zero is a real state, not an error to chase."""
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id, name="no_text_layer.pdf")

        response = await document_client.get(
            f"/api/v1/projects/{project_id}/rag/status", headers=account.auth
        )

        body = response.json()
        assert body["chunk_count"] == 0
        assert body["failed_documents"] == 0
        assert body["indexed_documents"] == 1


class TestConversations:
    async def test_a_follow_up_continues_the_same_conversation(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)

        first = await ask(document_client, account, project_id, "How long is the refund window?")
        conversation_id = first.json()["conversation_id"]
        second = await ask(
            document_client,
            account,
            project_id,
            "And how is data at rest encrypted?",
            conversation_id=conversation_id,
        )

        assert second.json()["conversation_id"] == conversation_id

        thread = await document_client.get(
            f"/api/v1/rag/conversations/{conversation_id}", headers=account.auth
        )
        messages = thread.json()["messages"]
        assert [message["role"] for message in messages] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]

    async def test_a_conversation_cannot_be_moved_between_projects(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Continuing it elsewhere would mix two projects' evidence in one
        thread."""
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)
        first = await ask(document_client, account, project_id, "What is REQ-010?")
        conversation_id = first.json()["conversation_id"]
        other = await create_project(document_client, account, "Loyalty Platform")

        response = await ask(
            document_client,
            account,
            other["id"],
            "What is REQ-010?",
            conversation_id=conversation_id,
        )

        assert response.status_code == 422

    async def test_the_title_comes_from_the_question(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)
        await ask(document_client, account, project_id, "How long is the refund window?")

        listed = await document_client.get(
            f"/api/v1/projects/{project_id}/rag/conversations", headers=account.auth
        )

        body = listed.json()
        assert body["total"] == 1
        assert body["items"][0]["title"] == "How long is the refund window?"

    async def test_a_deleted_conversation_disappears_from_the_list(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)
        asked = await ask(document_client, account, project_id, "What is REQ-010?")
        conversation_id = asked.json()["conversation_id"]

        deleted = await document_client.delete(
            f"/api/v1/rag/conversations/{conversation_id}", headers=account.auth
        )
        listed = await document_client.get(
            f"/api/v1/projects/{project_id}/rag/conversations", headers=account.auth
        )

        assert deleted.status_code == 204
        assert listed.json()["total"] == 0


class TestUsageAccounting:
    async def test_every_model_call_is_recorded(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        account, project_id = workspace
        await upload_and_index(document_client, account, project_id)

        await ask(document_client, account, project_id, "How long is the refund window?")

        async with session_scope() as session:
            rows = (await session.execute(select(LlmUsage))).scalars().all()

        assert len(rows) == 1
        usage = rows[0]
        assert usage.task_role == "rag_answer"
        assert usage.status == "succeeded"
        assert usage.actual_provider == "mock"
        assert usage.project_id == uuid.UUID(project_id)
        assert usage.user_id == uuid.UUID(account.user_id)
        assert usage.latency_ms is not None
        # Prices are resolved from the registry in Phase 10. NULL rather
        # than 0, because a zero would read as "this call was free".
        assert usage.cost_usd is None

    async def test_a_question_that_never_reached_a_model_records_no_usage(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """No retrieval, no call, no row. A usage row with zero tokens would
        be a lie about a call that never happened."""
        account, _ = workspace
        empty = await create_project(document_client, account, "Nothing Uploaded Yet")

        await ask(document_client, account, empty["id"], "Anything at all?")

        async with session_scope() as session:
            count = await session.execute(select(func.count()).select_from(LlmUsage))
            assert int(count.scalar_one()) == 0


class TestGroundedness:
    async def test_an_answer_citing_only_a_later_passage_still_counts_as_grounded(
        self, document_client: AsyncClient, workspace: tuple[Account, str]
    ) -> None:
        """Checked with a regex, not by looking for ``[1]``.

        A model that drew on the second passage and cited ``[2]`` has tied
        its answer to a source just as firmly as one that cited the first.
        """
        from app.api.v1.rag import _is_grounded

        assert _is_grounded("Encryption is AES-256. [2]", 1) is True
        assert _is_grounded("A claim with no marker.", 2) is False
        assert _is_grounded("Nothing was retrieved.", 0) is False
