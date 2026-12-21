"""A deterministic chat model.

This is not a test double bolted on at the edges — it is the default provider
for the whole platform. With no credentials configured, DevForge still boots,
still ingests, still answers questions and still records usage; CI runs the
entire suite through it with no network at all. That property is worth more
than realism, so the output is chosen to be *checkable* rather than
convincing.

It is also where the failure taxonomy is exercised. A prompt containing a
directive such as ``mock:rate_limit`` raises the corresponding error, so
retry and fallback paths have something to fail against without anyone
needing a provider that is genuinely broken.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import SimpleChatModel
from langchain_core.messages import BaseMessage

from app.llm.errors import LlmOutputError, LlmRateLimitedError, LlmTimeoutError, LlmUnavailableError

MODEL_ID = "mock:deterministic-v1"

#: Directives a prompt can carry to force a failure. Matched case-sensitively
#: and anchored on the ``mock:`` prefix so ordinary document text containing
#: the word "timeout" cannot trip one.
_DIRECTIVES: dict[str, type[Exception]] = {
    "mock:rate_limit": LlmRateLimitedError,
    "mock:timeout": LlmTimeoutError,
    "mock:unavailable": LlmUnavailableError,
    "mock:bad_output": LlmOutputError,
}

_PASSAGE = re.compile(
    r'<passage\s+index="(?P<index>\d+)"[^>]*>(?P<body>.*?)</passage>',
    re.DOTALL,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_QUESTION = re.compile(r"^Question:\s*(?P<text>.+)$", re.MULTILINE)
_WORD = re.compile(r"[a-z0-9-]+")
#: Words that match everything and therefore select nothing.
_IGNORED = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "be",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "in",
        "is",
        "it",
        "long",
        "many",
        "much",
        "of",
        "on",
        "or",
        "shall",
        "the",
        "to",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
    }
)
_WHITESPACE = re.compile(r"\s+")

#: The sentinel the RAG prompt asks a model to emit when the passages do not
#: contain an answer. Duplicated deliberately rather than imported from the
#: prompt module: the provider layer must not depend on the RAG layer, and
#: a test asserts the two strings agree.
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class MockChatModel(SimpleChatModel):
    """Deterministic, offline, and honest about being a stand-in.

    Answers are derived from the passages in the prompt, so an answer that
    cites ``[1]`` really is built from passage 1. That is what makes the
    citation plumbing — retrieval order, marker parsing, page attribution —
    testable end to end without a live model.
    """

    model_name: str = MODEL_ID
    temperature: float = 0.0
    max_tokens: int | None = None
    #: Maximum passages to draw on when composing an answer.
    passage_budget: int = 2

    @property
    def _llm_type(self) -> str:
        return "devforge-mock"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {"model_name": self.model_name, "temperature": self.temperature}

    def _call(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> str:
        prompt = "\n\n".join(_as_text(message) for message in messages)
        self._maybe_fail(prompt)

        passages = _PASSAGE.findall(prompt)
        if passages:
            return self._answer_from(passages, _question_in(prompt))
        return self._echo(prompt)

    # ------------------------------------------------------------- behaviour

    def _maybe_fail(self, prompt: str) -> None:
        for directive, error in _DIRECTIVES.items():
            if directive in prompt:
                raise error(f"Mock provider raised {directive} on request.")

    def _answer_from(self, passages: Sequence[tuple[str, str]], question: str) -> str:
        """Compose an answer out of the supplied passages.

        Sentences are selected by term overlap with the question rather than
        taken from the front of the passage. That is not an attempt to look
        clever — it is what makes the mock useful. A chunk is twelve hundred
        characters and the sentence that answers the question is rarely the
        first one, so a mock that always quoted the opening would make an
        end-to-end assertion about retrieval quality impossible to write.

        Empty passages mean retrieval matched something with no usable text,
        which is precisely the case the sentinel exists for.
        """
        wanted = _terms(question)
        usable = [(index, _select(body, wanted)) for index, body in passages[: self.passage_budget]]
        usable = [(index, body) for index, body in usable if body]
        if not usable:
            return INSUFFICIENT_EVIDENCE

        parts = [f"{body} [{index}]" for index, body in usable]
        return " ".join(parts)

    def _echo(self, prompt: str) -> str:
        """No passages: a stable, obviously-synthetic reply.

        The digest makes it deterministic per prompt, so a test can assert
        the same input twice gives the same output, and makes it impossible
        to mistake for a real model's prose.
        """
        digest = hashlib.blake2b(prompt.encode("utf-8"), digest_size=6).hexdigest()
        return f"[mock-{digest}] No source passages were supplied with this request."


def _as_text(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    # Multimodal content arrives as a list of parts; only the text parts can
    # mean anything to a mock.
    return " ".join(
        part.get("text", "")
        for part in content
        if isinstance(part, dict) and part.get("type") == "text"
    )


def _question_in(prompt: str) -> str:
    match = _QUESTION.search(prompt)
    return match.group("text") if match else ""


def _terms(text: str) -> set[str]:
    return {word for word in _WORD.findall(text.lower()) if word not in _IGNORED}


def _select(body: str, wanted: set[str], *, max_sentences: int = 2) -> str:
    """The sentences most related to the question, in document order.

    Falls back to the opening sentences when nothing overlaps, so a passage
    always contributes something and the caller can still tell an empty
    passage apart from an unhelpful one.
    """
    collapsed = _WHITESPACE.sub(" ", body).strip()
    if not collapsed:
        return ""

    sentences = [part for part in _SENTENCE_END.split(collapsed) if part.strip()]
    if not wanted:
        return " ".join(sentences[:max_sentences]).strip()

    scored = [
        (len(wanted & _terms(sentence)), position) for position, sentence in enumerate(sentences)
    ]
    best = sorted(scored, key=lambda item: (-item[0], item[1]))[:max_sentences]
    if all(score == 0 for score, _ in best):
        return " ".join(sentences[:max_sentences]).strip()

    chosen = sorted(position for score, position in best if score > 0)
    return " ".join(sentences[position] for position in chosen).strip()
