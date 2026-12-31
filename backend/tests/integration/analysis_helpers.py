"""Shared scaffolding for the requirement analysis integration tests.

Lives here rather than in one test module so the API tests and the worker
tests can both use it without importing across test files.

:class:`StubAnalyst` takes a *builder* rather than a fixed outcome, because
the interesting proposals can only be written once the requirement
identifiers exist. A test says "propose a conflict between the first two
requirements you were shown" and the builder resolves that against the
payload the service actually assembled — which also means the test asserts
against the real identifiers rather than against ones it invented.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from httpx import AsyncClient

from app.database.session import session_scope
from app.models.enums import FindingKind, FindingSeverity
from app.schemas.analysis import (
    AnalysisInput,
    AnalysisOutcome,
    ProposedFinding,
    ProposedQuestion,
)
from app.workers.analysis_tasks import analyse_requirements
from tests.integration.helpers import Account
from tests.integration.requirement_helpers import real_extractor, run_with, start

Builder = Callable[[AnalysisInput], AnalysisOutcome]


class StubAnalyst:
    """An analyst that proposes exactly what a test tells it to.

    The point of the protocol: the service's anchoring, counting and review
    logic is exercised against proposals chosen to probe it, with no model
    anywhere near the test.
    """

    def __init__(self, build: Builder | None = None) -> None:
        self._build = build or (lambda _: AnalysisOutcome(used_gap_agent=True))
        self.payload: AnalysisInput | None = None

    async def analyse(
        self,
        *,
        payload: AnalysisInput,
        project_preferences: dict[str, object] | None = None,
    ) -> AnalysisOutcome:
        self.payload = payload
        return self._build(payload)


def outcome(
    *findings: ProposedFinding,
    questions: tuple[ProposedQuestion, ...] = (),
    error: str | None = None,
) -> AnalysisOutcome:
    return AnalysisOutcome(
        findings=findings,
        questions=questions,
        used_gap_agent=True,
        used_risk_agent=True,
        model_id="stub:test",
        prompt_versions={"gap_analysis": "stub.v1"},
        error=error,
    )


def finding(kind: FindingKind, **overrides: Any) -> ProposedFinding:
    defaults: dict[str, Any] = {
        "kind": kind,
        "title": "Something worth a reviewer's attention",
        "detail": "A sentence or two explaining what the problem actually is.",
        "severity": FindingSeverity.MEDIUM,
    }
    defaults.update(overrides)
    return ProposedFinding(**defaults)


async def extract(client: AsyncClient, account: Account, project_id: str) -> str:
    """Run a real rule-based extraction, so there are grounded requirements."""
    run = await start(client, account, project_id)
    await run_with(real_extractor(), run["id"])
    return str(run["id"])


async def start_analysis(client: AsyncClient, account: Account, project_id: str) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/projects/{project_id}/analysis/runs", headers=account.auth
    )
    assert response.status_code == 202, response.text
    return response.json()["run"]


async def analyse_with(analyst: object, run_id: str) -> None:
    async with session_scope() as session:
        await analyse_requirements(session, run_id=uuid.UUID(run_id), analyst=analyst)  # type: ignore[arg-type]


async def run_analysis(
    client: AsyncClient, account: Account, project_id: str, analyst: object
) -> dict[str, Any]:
    """Queue a run, execute it inline, and return the finished run row."""
    run = await start_analysis(client, account, project_id)
    await analyse_with(analyst, run["id"])
    response = await client.get(f"/api/v1/analysis/runs/{run['id']}", headers=account.auth)
    assert response.status_code == 200, response.text
    return response.json()


async def findings_of(
    client: AsyncClient, account: Account, run_id: str, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/api/v1/analysis/runs/{run_id}/findings", headers=account.auth, params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


async def questions_of(
    client: AsyncClient, account: Account, run_id: str, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/api/v1/analysis/runs/{run_id}/questions", headers=account.auth, params=params
    )
    assert response.status_code == 200, response.text
    return response.json()
