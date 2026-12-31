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
import json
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

#: Opens the schema block that :mod:`app.agents.structured` appends when a
#: provider cannot do native structured output. Duplicated here rather than
#: imported for the same reason ``INSUFFICIENT_EVIDENCE`` is: the provider
#: layer must not depend on its callers (import contract C4), and a test
#: asserts the two strings agree.
_SCHEMA_BLOCK = re.compile(
    r'<output_schema name="(?P<name>[^"]+)">\s*(?P<schema>\{.*?\})\s*</output_schema>',
    re.DOTALL,
)

#: Page and quote regions in an agent prompt. The mock answers *from these*,
#: so a requirement it "extracts" is genuinely present in the document --
#: which is what lets the grounding check be exercised end to end with no
#: network. A mock that invented plausible requirements would make the one
#: guarantee this phase exists to provide untestable offline.
_PAGE = re.compile(r"<page\s[^>]*>(?P<body>.*?)</page>", re.DOTALL)
_QUOTE = re.compile(r"<quote>(?P<body>.*?)</quote>", re.DOTALL)

#: Sentences carrying an obligation. The same convention the rule engine
#: reads, deliberately: the mock stands in for a model reading prose, and
#: the honest thing for a stand-in to find is what is unambiguously there.
_OBLIGATION = re.compile(r"\b(shall|must)\b", re.IGNORECASE)

#: Shortest quote the agent schemas accept. Mirrors
#: ``app.agents.requirements.schemas.MIN_QUOTE_CHARS``.
_MIN_QUOTE_CHARS = 20

#: Cap on generated list entries, so a large document does not produce a
#: reply larger than the prompt.
_MAX_GENERATED = 12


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

        schema_block = _SCHEMA_BLOCK.search(prompt)
        if schema_block is not None:
            return _structured_reply(schema_block, prompt)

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


# --------------------------------------------------------------- structured


def _structured_reply(block: re.Match[str], prompt: str) -> str:
    """Answer a schema block with JSON that satisfies it.

    Built by walking the JSON Schema the caller supplied rather than by
    recognising particular schema names. That is what keeps this honest as
    agents are added: a new agent gets a valid reply without anyone
    remembering to teach the mock about it, and the mock cannot drift away
    from a schema it never knew.

    Where the schema asks for a list of objects carrying a ``quote``, the
    entries are built from obligations actually present in the prompt. So a
    requirement the mock reports really is in the document, at the text it
    quotes -- the property that lets grounding, merging and provenance all
    be tested with no network.
    """
    try:
        schema = json.loads(block.group("schema"))
    except json.JSONDecodeError:
        return "{}"

    quotes = _obligations(prompt)
    return json.dumps(_fill(schema, schema, quotes), sort_keys=True)


def _obligations(prompt: str) -> list[str]:
    """Sentences in the prompt's data region that state an obligation.

    Prefers explicit ``<quote>`` regions when the prompt has them -- an
    analysis prompt already carries the exact spans, and re-deriving them
    would risk answering about text the caller did not ask about.
    """
    quoted = [body.strip() for body in _QUOTE.findall(prompt)]
    if quoted:
        return [quote for quote in quoted if len(quote) >= _MIN_QUOTE_CHARS][:_MAX_GENERATED]

    found: list[str] = []
    for body in _PAGE.findall(prompt):
        for sentence in _SENTENCE_END.split(_WHITESPACE.sub(" ", body).strip()):
            cleaned = sentence.strip()
            matched = len(cleaned) >= _MIN_QUOTE_CHARS and _OBLIGATION.search(cleaned)
            if matched and cleaned not in found:
                found.append(cleaned)
            if len(found) >= _MAX_GENERATED:
                return found
    return found


def _fill(node: Any, root: dict[str, Any], quotes: list[str]) -> Any:
    """One schema-valid value for ``node``."""
    node = _resolve(node, root)

    if "const" in node:
        return node["const"]
    if "enum" in node:
        return _choose_enum(node["enum"])
    if "anyOf" in node or "oneOf" in node:
        return _fill_union(node.get("anyOf") or node["oneOf"], root, quotes)

    kind = node.get("type")
    if kind == "object":
        return _fill_object(node, root, quotes)
    if kind == "array":
        return _fill_array(node, root, quotes)
    if kind == "integer":
        return int(node.get("minimum", 0))
    if kind == "number":
        return float(node.get("minimum", 0.0))
    if kind == "boolean":
        return False
    if kind == "null":
        return None
    return _fill_string(node, quotes)


def _resolve(node: Any, root: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(node, dict):
        return {}
    reference = node.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        definitions = root.get("$defs", {})
        resolved = definitions.get(reference.removeprefix("#/$defs/"))
        if isinstance(resolved, dict):
            return resolved
    return node


def _choose_enum(values: list[Any]) -> Any:
    """Prefer an explicit "unknown" member.

    Picking the first value would make the mock assert a classification it
    has no basis for -- exactly the behaviour every prompt in this phase
    tells a real model not to exhibit. Where a schema offers a way to
    decline, the mock declines.
    """
    for candidate in values:
        if isinstance(candidate, str) and candidate.lower() in {"unknown", "unresolved"}:
            return candidate
    return values[0] if values else None


def _fill_union(options: list[Any], root: dict[str, Any], quotes: list[str]) -> Any:
    """Optional fields answer ``null``; that is a fact, not a guess."""
    for option in options:
        if _resolve(option, root).get("type") == "null":
            return None
    return _fill(options[0], root, quotes) if options else None


def _fill_object(node: dict[str, Any], root: dict[str, Any], quotes: list[str]) -> dict[str, Any]:
    properties = node.get("properties", {})
    if not isinstance(properties, dict):
        return {}
    return {
        name: _fill(subschema, root, quotes)
        for name, subschema in properties.items()
        if isinstance(name, str)
    }


def _fill_array(node: dict[str, Any], root: dict[str, Any], quotes: list[str]) -> list[Any]:
    items = _resolve(node.get("items", {}), root)
    properties = items.get("properties", {})
    if not (isinstance(properties, dict) and "quote" in properties):
        # Nothing in the prompt corresponds to this list. An empty list is
        # a valid answer and an honest one.
        return []

    limit = int(node.get("maxItems", _MAX_GENERATED))
    entries: list[Any] = []
    for quote in quotes[: min(limit, _MAX_GENERATED)]:
        entry = _fill_object(items, root, quotes)
        for name in ("quote", "statement", "note"):
            if name in properties:
                entry[name] = quote
        if "reason" in properties:
            entry["reason"] = "Reported by the offline stand-in provider."
        entries.append(entry)
    return entries


def _fill_string(node: dict[str, Any], quotes: list[str]) -> str:
    minimum = int(node.get("minLength", 0))
    if minimum <= 0:
        return ""
    # A length floor exists so a field cannot be answered with something
    # meaningless; satisfy it from real prompt text where there is any.
    for quote in quotes:
        if len(quote) >= minimum:
            return quote
    return "unspecified".ljust(minimum, ".")
