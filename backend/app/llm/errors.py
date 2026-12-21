"""The error taxonomy, in its Phase 4 form.

Phase 10 grows this into the full retry/fallback/circuit-breaker decision
table (see docs/adr and the implementation plan). What matters now is that
callers can already distinguish the three cases they have to handle
differently — the call never happened, the provider refused, the output was
unusable — so adding the routing layer later does not change any call site.
"""

from __future__ import annotations


class LlmError(RuntimeError):
    """Base class for every failure originating in the LLM layer."""

    #: Short, stable token recorded in ``llm_usage.error_type``. Stable
    #: because it ends up in dashboards and alert rules.
    error_type = "llm_error"


class LlmConfigurationError(LlmError):
    """A model was requested that this deployment cannot build."""

    error_type = "configuration"


class LlmUnavailableError(LlmError):
    """The provider was reached but could not serve the request."""

    error_type = "unavailable"


class LlmRateLimitedError(LlmUnavailableError):
    error_type = "rate_limit"


class LlmTimeoutError(LlmUnavailableError):
    error_type = "timeout"


class LlmOutputError(LlmError):
    """The provider answered, but not with something usable."""

    error_type = "bad_output"
