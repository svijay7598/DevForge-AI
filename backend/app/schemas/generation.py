"""The contract between the service layer and whatever generates an answer.

These are plain dataclasses in the DTO layer, on purpose. ``app.services``
is forbidden from importing ``app.llm``, ``langchain_core`` or anything else
AI-flavoured — that contract is what keeps business-logic tests runnable
with no credentials and no network. The service therefore depends on
:class:`AnswerGenerator`, an interface it can satisfy with a three-line fake,
and the real implementation in ``app.rag.answering`` is injected from the
API layer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.models.enums import MessageRole, RagAnswerStatus


@dataclass(frozen=True, slots=True)
class Passage:
    """One retrieved span, as the generator sees it.

    ``ordinal`` is 1-based and is the number the model is asked to cite.
    Deliberately not the chunk's database id: an id in the prompt is an id
    that can end up in the answer text, and it tells the model nothing.
    """

    ordinal: int
    text: str
    document_filename: str
    page_start: int
    page_end: int
    pagination_fidelity: str

    @property
    def page_label(self) -> str:
        if self.page_start == self.page_end:
            return f"p. {self.page_start}"
        return f"pp. {self.page_start}-{self.page_end}"


@dataclass(frozen=True, slots=True)
class Turn:
    """One earlier message, for conversational context."""

    role: MessageRole
    content: str


@dataclass(frozen=True, slots=True)
class GeneratedAnswer:
    """An answer plus everything needed to record and audit the call.

    Carries the failure case too: a generator returns
    ``status=RagAnswerStatus.FAILED`` rather than raising, so the message
    row still gets written and the user sees what went wrong instead of a
    conversation that silently loses a turn.
    """

    text: str
    status: RagAnswerStatus
    #: Passage ordinals the answer actually referenced, in order of first
    #: appearance. Empty means the model cited nothing.
    cited_ordinals: tuple[int, ...] = ()

    requested_provider: str = ""
    requested_model: str = ""
    actual_provider: str = ""
    actual_model: str = ""
    fallback_reason: str | None = None

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    latency_ms: int | None = None

    error_type: str | None = None
    error_message: str | None = None

    detail: dict[str, object] = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        return self.status is not RagAnswerStatus.FAILED


@runtime_checkable
class AnswerGenerator(Protocol):
    """Turns a question plus passages into a grounded answer."""

    async def generate(
        self,
        *,
        question: str,
        passages: list[Passage],
        history: list[Turn],
        project_preferences: dict[str, object] | None = None,
    ) -> GeneratedAnswer: ...
