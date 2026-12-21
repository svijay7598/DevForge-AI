"""The LLM facade.

Phase 4 ships the minimum that keeps every later phase from having to be
rewritten: role-based model selection, the mock provider, and usage
accounting. Phase 10 grows the registry, router, fallback chain and circuit
breaker behind the same ``get_chat_model`` signature.
"""

from app.llm.client import ModelHandle, get_chat_model, resolve_model_id
from app.llm.errors import (
    LlmConfigurationError,
    LlmError,
    LlmOutputError,
    LlmRateLimitedError,
    LlmTimeoutError,
    LlmUnavailableError,
)
from app.llm.roles import RoleProfile, profile_for

__all__ = [
    "LlmConfigurationError",
    "LlmError",
    "LlmOutputError",
    "LlmRateLimitedError",
    "LlmTimeoutError",
    "LlmUnavailableError",
    "ModelHandle",
    "RoleProfile",
    "get_chat_model",
    "profile_for",
    "resolve_model_id",
]
