"""Health/readiness response schemas — the contract the Angular app consumes."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ComponentHealthSchema(BaseModel):
    name: str = Field(..., examples=["postgres"])
    status: str = Field(..., examples=["ok", "degraded", "down"])
    detail: str | None = None


class LivenessResponse(BaseModel):
    status: str = "ok"
    app: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    status: str = Field(..., examples=["ok", "degraded", "down"])
    ready: bool
    components: list[ComponentHealthSchema]
