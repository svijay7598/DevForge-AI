"""Aggregate router for API v1.

Routers are registered here and nowhere else, so the surface of the API is
readable in one file. Each phase adds its own module (documents,
requirements, agents, workflows, rag, llm, analytics).
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    analysis,
    auth,
    diagnostics,
    documents,
    health,
    projects,
    rag,
    requirements,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(projects.router)
api_router.include_router(documents.router)
api_router.include_router(documents.document_router)
api_router.include_router(rag.router)
api_router.include_router(rag.conversation_router)
api_router.include_router(requirements.router)
api_router.include_router(requirements.item_router)
api_router.include_router(analysis.router)
api_router.include_router(analysis.item_router)
api_router.include_router(diagnostics.router)
