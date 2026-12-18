"""Aggregate router for API v1.

Routers are registered here and nowhere else, so the surface of the API is
readable in one file. Phase 1 exposes health only; each subsequent phase adds
its own module (auth, projects, documents, requirements, agents, workflows,
rag, llm, analytics).
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import health

api_router = APIRouter()
api_router.include_router(health.router)
