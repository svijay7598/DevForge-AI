"""The server-sent status stream.

What is worth testing here is the authentication shape, not the polling
loop: ``EventSource`` cannot send an ``Authorization`` header, so this route
accepts a token in the query string — and that exception must not be a hole.
"""

from __future__ import annotations

import json

import pytest
from httpx import AsyncClient

from tests.integration.helpers import Account, create_project, register

pytestmark = pytest.mark.integration


async def _first_event(client: AsyncClient, url: str, **kwargs: object) -> dict:
    """Read one SSE frame and hang up.

    The stream stays open until the document settles or the timeout expires,
    so a test must take what it needs and leave rather than consume it.
    """
    async with client.stream("GET", url, **kwargs) as response:  # type: ignore[arg-type]
        assert response.status_code == 200, await response.aread()
        assert response.headers["content-type"].startswith("text/event-stream")
        async for line in response.aiter_lines():
            if line.startswith("data:"):
                return json.loads(line.removeprefix("data:").strip())
    raise AssertionError("the stream closed without sending an event")


@pytest.fixture
async def document(document_client: AsyncClient) -> tuple[Account, str]:
    account = await register(
        document_client, email="streamer@acme.example.com", organization_name="Acme"
    )
    project = await create_project(document_client, account, "Payments")
    created = await document_client.post(
        f"/api/v1/projects/{project['id']}/documents",
        files={"file": ("spec.md", b"# Spec\n", "text/markdown")},
        headers=account.auth,
    )
    assert created.status_code == 201, created.text
    return account, created.json()["id"]


class TestStatusStream:
    async def test_the_first_frame_reports_the_current_status(
        self, document_client: AsyncClient, document: tuple[Account, str]
    ) -> None:
        """A late subscriber must not wait for a change that already happened."""
        account, document_id = document
        event = await _first_event(
            document_client,
            f"/api/v1/documents/{document_id}/events",
            headers=account.auth,
        )
        assert event["document_id"] == document_id
        assert event["status"] == "ready"

    async def test_the_frame_carries_fidelity_with_the_page_count(
        self, document_client: AsyncClient, document: tuple[Account, str]
    ) -> None:
        """A client patching a row from this event must not lose fidelity.

        Without it, a PDF whose three real pages arrive over the stream
        renders as "3 sections" — the row has a page count and no idea how
        much to trust it.
        """
        account, document_id = document
        event = await _first_event(
            document_client,
            f"/api/v1/documents/{document_id}/events",
            headers=account.auth,
        )
        assert "pagination_fidelity" in event
        assert event["pagination_fidelity"] == "none"
        assert event["has_text_layer"] is True

    async def test_a_token_in_the_query_string_is_accepted_here(
        self, document_client: AsyncClient, document: tuple[Account, str]
    ) -> None:
        """The concession EventSource requires — and only on this route."""
        account, document_id = document
        event = await _first_event(
            document_client,
            f"/api/v1/documents/{document_id}/events",
            params={"access_token": account.access_token},
        )
        assert event["document_id"] == document_id

    async def test_a_query_token_does_not_work_on_ordinary_routes(
        self, document_client: AsyncClient, document: tuple[Account, str]
    ) -> None:
        """The exception is scoped. Everything else still wants a header."""
        account, document_id = document
        response = await document_client.get(
            f"/api/v1/documents/{document_id}",
            params={"access_token": account.access_token},
        )
        assert response.status_code == 401

    async def test_an_unauthenticated_stream_is_refused(
        self, document_client: AsyncClient, document: tuple[Account, str]
    ) -> None:
        _, document_id = document
        response = await document_client.get(f"/api/v1/documents/{document_id}/events")
        assert response.status_code == 401

    async def test_a_bogus_token_is_refused(
        self, document_client: AsyncClient, document: tuple[Account, str]
    ) -> None:
        _, document_id = document
        response = await document_client.get(
            f"/api/v1/documents/{document_id}/events",
            params={"access_token": "not-a-jwt"},
        )
        assert response.status_code == 401

    async def test_another_organisation_cannot_subscribe(
        self, document_client: AsyncClient, document: tuple[Account, str]
    ) -> None:
        _, document_id = document
        rival = await register(
            document_client,
            email="rival-sse@rival.example.com",
            organization_name="Rival",
        )
        response = await document_client.get(
            f"/api/v1/documents/{document_id}/events", headers=rival.auth
        )
        assert response.status_code == 404
