"""Shared scaffolding for the requirement integration tests.

Lives here rather than in one test module so the other can use it without
importing across test files — an import that works until ruff points out
that a fixture imported for its side effect looks exactly like a redefined
name.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from httpx import AsyncClient

from app.database.session import session_scope
from app.schemas.extraction import (
    ExtractionOutcome,
    RequirementCandidate,
    SourcePage,
    UnresolvedItem,
)
from app.workers.requirement_tasks import extract_requirements
from tests.integration.helpers import Account

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "documents"
SRS = "srs_payments.pdf"


class Stub:
    """An extractor that returns exactly what a test tells it to.

    The point of the protocol: the service's grounding, counting and review
    logic is exercised against proposals chosen to probe it, with no model
    anywhere near the test.
    """

    def __init__(
        self,
        *,
        candidates: list[RequirementCandidate] | None = None,
        unresolved: list[UnresolvedItem] | None = None,
        error: str | None = None,
        used_model: bool = False,
    ) -> None:
        self._outcome = ExtractionOutcome(
            candidates=tuple(candidates or ()),
            unresolved=tuple(unresolved or ()),
            used_model=used_model,
            model_id="stub:test" if used_model else None,
            error=error,
        )
        self.pages: list[SourcePage] = []

    async def extract(
        self,
        *,
        pages: list[SourcePage],
        project_preferences: dict[str, object] | None = None,
    ) -> ExtractionOutcome:
        self.pages = pages
        return self._outcome


def real_extractor() -> object:
    """The production extractor, which degrades to rules with no credentials."""
    from app.agents.requirements.extractor import AgentRequirementExtractor

    return AgentRequirementExtractor()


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


async def start(client: AsyncClient, account: Account, project_id: str) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/projects/{project_id}/requirements/runs", headers=account.auth
    )
    assert response.status_code == 202, response.text
    return response.json()["run"]


async def run_with(extractor: object, run_id: str) -> None:
    async with session_scope() as session:
        await extract_requirements(session, run_id=uuid.UUID(run_id), extractor=extractor)  # type: ignore[arg-type]


async def requirements_of(
    client: AsyncClient, account: Account, project_id: str, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/api/v1/projects/{project_id}/requirements", headers=account.auth, params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


def a_page(pages: list[SourcePage]) -> SourcePage:
    assert pages, "the extractor was given no pages"
    return pages[0]
