"""The contract every agent honours, implemented once.

``docs/AGENT_DESIGN.md`` specifies it; this module is where it stops being a
table in a document. One responsibility per agent, Pydantic in and out, a
versioned prompt loaded from disk, a model chosen by task role rather than
by name, no tools unless explicitly granted, telemetry recorded, and —
the part that shapes the code — **failures returned, not raised**.

That last rule is why :meth:`Agent.run` has no exception path to speak of.
A requirement extraction run may read three hundred pages across several
documents before an agent fails. Raising would discard the lot. Returning
an :class:`AgentOutcome` with ``error`` set lets the caller keep what
succeeded, mark the run partial, and show a person what went wrong.

No tools are bound to these calls. Agents here read document text, document
text is untrusted, and the cheapest containment available is to give a
successful prompt injection nothing to reach for — the same argument
``app/rag/answering/generator.py`` makes for the answer path. An agent that
genuinely needs a tool will declare an allow-list; none in Phase 6a does.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from langchain_core.messages import BaseMessage
from pydantic import BaseModel

from app.agents.structured import structured_invoke
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.client import ModelHandle, get_chat_model
from app.llm.errors import LlmError
from app.llm.usage import UsageCollector, UsageSnapshot
from app.models.enums import TaskRole

logger = get_logger(__name__)


@lru_cache(maxsize=32)
def load_prompt(directory: str, version: str) -> str:
    """Read a versioned prompt from disk, once.

    The version is in the filename, so editing instructions means adding a
    file rather than changing one, and an artefact produced last month can
    still be traced to the text that produced it. Same arrangement as
    ``app/rag/answering/prompt.py``; cached because an extraction run builds
    one prompt per document and the file does not change under it.
    """
    path = Path(directory) / f"{version}.md"
    if not path.is_file():
        raise FileNotFoundError(f"Prompt {version!r} not found at {path}.")
    return path.read_text(encoding="utf-8").strip()


@dataclass(frozen=True, slots=True)
class AgentOutcome[T: BaseModel]:
    """What an agent produced, and everything needed to audit the attempt.

    Carries ``result`` **or** ``error``, never neither. ``transcript`` is a
    short, redacted account of what happened — not the prompt and not the
    reply, both of which contain document text.
    """

    result: T | None = None
    error: str | None = None
    transcript: str = ""

    prompt_version: str = ""
    requested_model: str = ""
    actual_model: str = ""
    #: Whether provider-native structured output was used, or the prompted
    #: fallback. Recorded because the two carry different guarantees.
    native_structured_output: bool = False
    is_mock: bool = True

    usage: UsageSnapshot | None = None
    latency_ms: int | None = None

    @property
    def succeeded(self) -> bool:
        return self.result is not None


@dataclass(frozen=True, slots=True)
class AgentCall:
    """One prepared request: the messages, and nothing else.

    A separate type so that building a prompt is testable without a model —
    which is most of what there is to get wrong about an agent.
    """

    messages: list[BaseMessage]
    metadata: dict[str, str] = field(default_factory=dict)


class Agent[OutT: BaseModel](ABC):
    """One responsibility, one output schema, one versioned prompt."""

    #: What this call is *for*. A model is chosen from this and never by
    #: name, so no agent hardcodes a provider.
    role: TaskRole
    #: Filename stem of the prompt, under :attr:`prompt_directory`.
    prompt_version: str
    #: The schema the model must satisfy.
    output_model: type[OutT]
    #: Name used in the schema block on the prompted fallback path.
    schema_name: str

    def __init__(self, *, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    @abstractmethod
    def prompt_directory(self) -> str:
        """Absolute path to the directory holding the versioned prompts."""

    @abstractmethod
    def build(self, **kwargs: object) -> AgentCall:
        """Turn the agent's input into messages. No I/O."""

    @property
    def system_prompt(self) -> str:
        return load_prompt(self.prompt_directory, self.prompt_version)

    async def run(
        self,
        *,
        project_preferences: dict[str, object] | None = None,
        **kwargs: object,
    ) -> AgentOutcome[OutT]:
        """Build, invoke, validate. Returns its failures.

        Every failure mode below ends in an ``AgentOutcome`` carrying a
        message a person could act on. Nothing escapes: a provider outage,
        an unparseable reply and a schema violation are all ordinary
        outcomes of asking a model to do something.
        """
        handle = get_chat_model(
            self.role,
            settings=self.settings,
            project_preferences=dict(project_preferences or {}),
        )
        collector = UsageCollector()
        started = time.perf_counter()

        try:
            call = self.build(**kwargs)
        except Exception as exc:  # noqa: BLE001 - a build failure is still an outcome
            logger.warning("agent.build_failed", agent=type(self).__name__, error=str(exc))
            return self._failed(
                handle, collector, started, f"The request could not be built: {exc}"
            )

        try:
            result, native = await structured_invoke(
                handle.model,
                call.messages,
                self.output_model,
                name=self.schema_name,
                callbacks=[collector],
            )
        except LlmError as exc:
            return self._failed(handle, collector, started, str(exc))
        except Exception as exc:  # noqa: BLE001 - provider SDKs raise their own types
            logger.warning(
                "agent.call_failed",
                agent=type(self).__name__,
                error_type=type(exc).__name__,
            )
            # The exception text is not surfaced: provider errors can quote
            # the prompt, and the prompt is document content.
            return self._failed(
                handle,
                collector,
                started,
                f"The model provider failed ({type(exc).__name__}).",
            )

        snapshot = collector.stop()
        return AgentOutcome(
            result=result,
            transcript=f"{type(self).__name__} produced {self.output_model.__name__}.",
            prompt_version=self.prompt_version,
            requested_model=_identify(handle.requested_provider, handle.requested_model),
            actual_model=_identify(handle.actual_provider, handle.actual_model),
            native_structured_output=native,
            is_mock=handle.is_mock,
            usage=snapshot,
            latency_ms=snapshot.latency_ms or _elapsed_ms(started),
        )

    def _failed(
        self,
        handle: ModelHandle,
        collector: UsageCollector,
        started: float,
        message: str,
    ) -> AgentOutcome[OutT]:
        snapshot = collector.stop()
        return AgentOutcome(
            error=message,
            transcript=f"{type(self).__name__} did not produce a result.",
            prompt_version=self.prompt_version,
            requested_model=_identify(handle.requested_provider, handle.requested_model),
            actual_model=_identify(handle.actual_provider, handle.actual_model),
            is_mock=handle.is_mock,
            usage=snapshot,
            latency_ms=snapshot.latency_ms or _elapsed_ms(started),
        )


def _identify(provider: str, model: str) -> str:
    """``provider:model``, the form the rest of the platform records.

    ``ModelHandle`` already stores the model as a full ``provider:model``
    identifier, so prefixing unconditionally produced
    ``google_genai:google_genai:gemini-flash-lite-latest`` in the run
    record. A doubled prefix is cosmetic right up to the point where
    someone greps usage rows by model name.
    """
    if not provider:
        return model
    if not model:
        return provider
    return model if model.startswith(f"{provider}:") else f"{provider}:{model}"


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
