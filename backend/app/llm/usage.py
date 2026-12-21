"""Capturing what a model call actually cost.

Two things make this harder than reading a field off the response.

**Failures cost money too.** A request rejected with a 429 after the
provider has already read 800 prompt tokens has consumed quota, and a usage
table that only records successes will understate spend by exactly the
amount nobody is watching. So the collector is armed before the call and
read afterwards whether the call returned or raised.

**Providers disagree about where the numbers live.** LangChain normalises
most of them onto ``AIMessage.usage_metadata``; some only populate
``LLMResult.llm_output``. Both are checked, and absent counts stay ``None``
rather than becoming zero — "we do not know" and "it was free" must not
render as the same number.

Cost is deliberately *not* computed here. Prices are not hardcoded anywhere
in this codebase; Phase 10 resolves them from the model registry at flush
time and records the ``pricing_version`` used, so a later price change can
never silently rewrite history.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.outputs import LLMResult


@dataclass(slots=True)
class UsageSnapshot:
    """What one model call consumed, as far as the provider admitted."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    latency_ms: int | None = None
    #: The model string the provider reported, which can differ from the one
    #: requested when a provider silently aliases or upgrades a model.
    reported_model: str | None = None
    error_type: str | None = None
    error_message: str | None = None

    def with_error(self, exc: BaseException) -> UsageSnapshot:
        self.error_type = type(exc).__name__
        # Truncated: provider errors sometimes echo a slice of the prompt,
        # and the prompt can contain confidential document text.
        self.error_message = str(exc)[:500]
        return self


class UsageCollector(AsyncCallbackHandler):
    """Attach to one invocation; read the snapshot afterwards."""

    def __init__(self) -> None:
        self.snapshot = UsageSnapshot()
        self._started: float | None = None

    @property
    def always_verbose(self) -> bool:
        return True

    async def on_llm_start(
        self, serialized: dict[str, Any], prompts: list[str], **kwargs: Any
    ) -> None:
        self._started = time.perf_counter()

    async def on_chat_model_start(
        self, serialized: dict[str, Any], messages: Any, **kwargs: Any
    ) -> None:
        self._started = time.perf_counter()

    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        self._stop_clock()
        counts = _counts_from(response)
        if counts is None:
            return
        self.snapshot.prompt_tokens = counts.get("input_tokens")
        self.snapshot.completion_tokens = counts.get("output_tokens")
        self.snapshot.total_tokens = counts.get("total_tokens") or _sum_or_none(
            counts.get("input_tokens"), counts.get("output_tokens")
        )
        self.snapshot.reported_model = _reported_model(response)

    async def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        self._stop_clock()
        self.snapshot.with_error(error)

    def _stop_clock(self) -> None:
        if self._started is not None:
            self.snapshot.latency_ms = int((time.perf_counter() - self._started) * 1000)
            self._started = None

    def stop(self) -> UsageSnapshot:
        """Close the clock from the caller's side.

        Needed because an exception raised *before* the provider is reached —
        a credential rejected locally, a timeout in the transport — never
        produces an ``on_llm_error`` callback, and a latency of ``None``
        there would hide a slow failure.
        """
        self._stop_clock()
        return self.snapshot


def _counts_from(response: LLMResult) -> dict[str, int | None] | None:
    for generations in response.generations:
        for generation in generations:
            message = getattr(generation, "message", None)
            usage = getattr(message, "usage_metadata", None)
            if usage:
                return {key: _as_int(value) for key, value in dict(usage).items()}

    output = response.llm_output or {}
    legacy = output.get("token_usage") or output.get("usage")
    if isinstance(legacy, dict):
        # The OpenAI-era spelling, still emitted by several providers.
        return {
            "input_tokens": _as_int(legacy.get("prompt_tokens")),
            "output_tokens": _as_int(legacy.get("completion_tokens")),
            "total_tokens": _as_int(legacy.get("total_tokens")),
        }
    return None


def _reported_model(response: LLMResult) -> str | None:
    output = response.llm_output or {}
    reported = output.get("model_name") or output.get("model")
    return str(reported) if reported else None


def _as_int(value: object) -> int | None:
    """Coerce a reported count, keeping "not reported" distinct from zero."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)


def _sum_or_none(left: int | None, right: int | None) -> int | None:
    if left is None or right is None:
        return None
    return left + right
