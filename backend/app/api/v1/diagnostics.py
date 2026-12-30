"""Owner-only retrieval diagnostics.

Thin, like the rest of the API layer: validate, delegate, serialise. The
authorisation decision lives in
:class:`~app.services.diagnostics_service.DiagnosticsService`, not here --
a route that checked the permission itself would be a second place for the
rule to live, and the one more likely to be forgotten on the next endpoint.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter

from app.api.deps import (
    AuthContextDep,
    EmbedderDep,
    RetrievalExplainerDep,
    SessionDep,
)
from app.schemas.diagnostics import (
    DocumentChunkInspection,
    PipelineSnapshot,
    RetrievalProbeRequest,
    RetrievalProbeResponse,
)
from app.services.diagnostics_service import DiagnosticsService

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])


def _service(
    session: SessionDep,
    context: AuthContextDep,
    explainer: RetrievalExplainerDep,
    embedder: EmbedderDep,
) -> DiagnosticsService:
    return DiagnosticsService(session, context, explainer=explainer, embedder=embedder)


@router.get(
    "/pipeline",
    response_model=PipelineSnapshot,
    summary="How retrieval is configured",
)
async def pipeline(
    session: SessionDep,
    context: AuthContextDep,
    explainer: RetrievalExplainerDep,
    embedder: EmbedderDep,
) -> PipelineSnapshot:
    """The configured pipeline, end to end.

    Allowlisted field by field. See :mod:`app.schemas.diagnostics` for why
    this is never a dump of ``Settings``.
    """
    return _service(session, context, explainer, embedder).pipeline()


@router.get(
    "/documents/{document_id}/chunks",
    response_model=DocumentChunkInspection,
    summary="What the chunker produced for one document",
)
async def document_chunks(
    document_id: uuid.UUID,
    session: SessionDep,
    context: AuthContextDep,
    explainer: RetrievalExplainerDep,
    embedder: EmbedderDep,
) -> DocumentChunkInspection:
    return await _service(session, context, explainer, embedder).document_chunks(document_id)


@router.post(
    "/projects/{project_id}/retrieval-probe",
    response_model=RetrievalProbeResponse,
    summary="Run retrieval and report how it ranked",
)
async def retrieval_probe(
    project_id: uuid.UUID,
    payload: RetrievalProbeRequest,
    session: SessionDep,
    context: AuthContextDep,
    explainer: RetrievalExplainerDep,
    embedder: EmbedderDep,
) -> RetrievalProbeResponse:
    """Run the real retrieval pipeline and return its working.

    Spends one embedding call and records nothing -- no conversation, no
    message, no usage row. It is an inspection, not a question.
    """
    return await _service(session, context, explainer, embedder).probe(
        project_id=project_id, question=payload.question
    )
