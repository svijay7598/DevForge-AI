"""The real answer generator.

Implements :class:`~app.schemas.generation.AnswerGenerator` on top of the
Phase 4 LLM facade. The service layer never imports this module — it is
injected from the API layer — which is what lets the RAG service be tested
end to end with no model, no key and no network.

**No tools are bound to this call.** Not an oversight: the model is reading
untrusted document text, and the cheapest containment available is to give
a successful injection nothing to reach for. Tool-using retrieval arrives in
Phase 5 behind explicit allow-lists.
"""

from __future__ import annotations

import time
from typing import Any

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.client import get_chat_model
from app.llm.errors import LlmError
from app.llm.usage import UsageCollector
from app.models.enums import RagAnswerStatus, TaskRole
from app.rag.answering.prompt import (
    PROMPT_VERSION,
    build_messages,
    is_insufficient,
    parse_citations,
)
from app.schemas.generation import GeneratedAnswer, Passage, Turn

logger = get_logger(__name__)

#: Shown to the user when the call itself failed. Deliberately free of
#: provider detail: the specifics go to ``llm_usage`` and the logs, where
#: an operator can see them, and a stack-trace fragment in a chat bubble
#: helps nobody.
FAILURE_MESSAGE = (
    "The answer could not be generated. The model provider did not respond "
    "successfully. Nothing has been lost — ask again, or try once the "
    "provider recovers."
)


class LangChainAnswerGenerator:
    """Generates with whatever model the role resolves to."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        role: TaskRole = TaskRole.RAG_ANSWER,
        prompt_version: str = PROMPT_VERSION,
    ) -> None:
        self.settings = settings or get_settings()
        self.role = role
        self.prompt_version = prompt_version

    async def generate(
        self,
        *,
        question: str,
        passages: list[Passage],
        history: list[Turn],
        project_preferences: dict[str, object] | None = None,
    ) -> GeneratedAnswer:
        handle = get_chat_model(
            self.role,
            settings=self.settings,
            project_preferences=dict(project_preferences or {}),
        )
        messages = build_messages(
            question=question,
            passages=passages,
            history=history,
            version=self.prompt_version,
        )
        collector = UsageCollector()
        started = time.perf_counter()

        try:
            response = await handle.model.ainvoke(messages, config={"callbacks": [collector]})
        except LlmError as exc:
            return self._failure(handle, collector, exc, started)
        except Exception as exc:  # noqa: BLE001 - provider SDKs raise their own types
            return self._failure(handle, collector, exc, started)

        snapshot = collector.stop()
        if snapshot.latency_ms is None:
            # No callback fired — some providers skip them for cached or
            # streamed-then-collected responses. Measure from here rather
            # than record an unknown.
            snapshot.latency_ms = _elapsed_ms(started)

        text = _as_text(response.content).strip()
        if is_insufficient(text):
            status = RagAnswerStatus.INSUFFICIENT_EVIDENCE
            cited: tuple[int, ...] = ()
            text = (
                "The uploaded documents do not contain enough information to answer that question."
            )
        else:
            status = RagAnswerStatus.ANSWERED
            cited = parse_citations(text, available=len(passages))

        return GeneratedAnswer(
            text=text,
            status=status,
            cited_ordinals=cited,
            requested_provider=handle.requested_provider,
            requested_model=handle.requested_model,
            actual_provider=handle.actual_provider,
            # Prefer what the provider says it ran over what we asked for.
            actual_model=snapshot.reported_model or handle.actual_model,
            fallback_reason=handle.fallback_reason,
            prompt_tokens=snapshot.prompt_tokens,
            completion_tokens=snapshot.completion_tokens,
            total_tokens=snapshot.total_tokens,
            latency_ms=snapshot.latency_ms,
            detail={
                "prompt_version": self.prompt_version,
                "passages": len(passages),
                "history_turns": len(history),
            },
        )

    def _failure(
        self,
        handle: Any,
        collector: UsageCollector,
        exc: BaseException,
        started: float,
    ) -> GeneratedAnswer:
        snapshot = collector.stop().with_error(exc)
        if snapshot.latency_ms is None:
            snapshot.latency_ms = _elapsed_ms(started)
        logger.warning(
            "llm_call_failed",
            role=self.role.value,
            provider=handle.actual_provider,
            model=handle.actual_model,
            error_type=snapshot.error_type,
        )
        return GeneratedAnswer(
            text=FAILURE_MESSAGE,
            status=RagAnswerStatus.FAILED,
            requested_provider=handle.requested_provider,
            requested_model=handle.requested_model,
            actual_provider=handle.actual_provider,
            actual_model=handle.actual_model,
            fallback_reason=handle.fallback_reason,
            # Tokens are genuinely unknown on most failure paths; recorded as
            # unknown rather than zero so nobody reads a 429 as free.
            prompt_tokens=snapshot.prompt_tokens,
            completion_tokens=snapshot.completion_tokens,
            total_tokens=snapshot.total_tokens,
            latency_ms=snapshot.latency_ms,
            error_type=snapshot.error_type,
            error_message=snapshot.error_message,
            detail={"prompt_version": self.prompt_version},
        )


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _as_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return str(content)
