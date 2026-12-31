"""Getting a Pydantic object out of a chat model, whatever the provider is.

``docs/AGENT_DESIGN.md`` requires every agent's output to be "a Pydantic
model, produced through ``with_structured_output``". Taken literally that
would break the property the rest of the platform is built on: DevForge
boots, ingests and answers with **no credentials at all**, and the default
provider is :class:`~app.llm.providers.mock.MockChatModel`, a
``SimpleChatModel`` with no tool-calling support — so
``with_structured_output`` raises on it. The first phase to add agents would
also be the first phase whose feature cannot run in CI.

So the rule becomes: *use provider-native structured output where it exists,
and never silently accept anything that is not a valid instance of the
schema*. Two paths, one guarantee.

1. **Native.** ``with_structured_output`` binds the schema as a tool and the
   provider constrains decoding. This is the stronger guarantee and is used
   whenever the provider offers it.
2. **Prompted.** The JSON Schema is appended to the prompt inside an
   explicit block, the reply is parsed, and the result is validated by
   Pydantic. Validation is what makes this safe: a reply that does not fit
   the schema raises :class:`~app.llm.errors.LlmOutputError` rather than
   being coerced into something plausible.

The prompted path is taken for two reasons, not one: a provider that has no
constrained decoding at all, and a provider that has it but refuses *this
schema*. Gemini does the second — it binds the schema without complaint and
then answers the call with HTTP 400, "too many states for serving". That is
a ``ModelInvalidRequestError``, LangChain's provider-neutral class for a
rejected request, and it is the only provider failure this module retries.

The block is delimited and named so the mock provider can recognise it and
answer in kind — which is what lets the agent path be exercised end to end
with no network. See ``MockChatModel``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.exceptions import ModelInvalidRequestError
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from pydantic import BaseModel, ValidationError

from app.llm.errors import LlmOutputError

#: Opens the schema block. The mock keys on this exact shape, and a test
#: asserts the two agree — the same arrangement the ``INSUFFICIENT_EVIDENCE``
#: sentinel already has between the RAG prompt and the mock.
SCHEMA_OPEN = '<output_schema name="{name}">'
SCHEMA_CLOSE = "</output_schema>"

#: Replies sometimes arrive wrapped in a markdown fence despite instructions.
#: Tolerated on the way in because rejecting it would fail an answer that is
#: otherwise correct; never produced on the way out.
_FENCE = re.compile(r"^\s*```(?:json)?\s*(?P<body>.*?)\s*```\s*$", re.DOTALL)


def schema_block(name: str, schema: type[BaseModel]) -> str:
    """The instruction appended to a prompt on the fallback path."""
    return (
        f"{SCHEMA_OPEN.format(name=name)}\n"
        f"{json.dumps(schema.model_json_schema(), indent=2, sort_keys=True)}\n"
        f"{SCHEMA_CLOSE}\n\n"
        "Reply with a single JSON object matching that schema exactly. "
        "No commentary, no markdown fences, no fields that are not in the schema."
    )


async def structured_invoke[T: BaseModel](
    model: BaseChatModel,
    messages: list[BaseMessage],
    schema: type[T],
    *,
    name: str,
    callbacks: list[Any] | None = None,
) -> tuple[T, bool]:
    """Invoke ``model`` and return a validated ``schema`` instance.

    The boolean says whether provider-native structured output was used,
    which is recorded rather than hidden: a run that fell back to prompting
    has a weaker guarantee behind it, and an operator looking at a surprising
    extraction deserves to know which path produced it.

    Raises :class:`LlmOutputError` if the reply cannot be made into a valid
    instance. Agents catch that and return it; they never let it escape.
    """
    config = {"callbacks": callbacks} if callbacks else {}

    try:
        bound = model.with_structured_output(schema)
    except (NotImplementedError, ValueError):
        # No tool-calling support. Expected on the mock, and on any provider
        # that has not implemented it; not an error.
        pass
    else:
        try:
            response = await bound.ainvoke(messages, config=config)  # type: ignore[arg-type]
        except ModelInvalidRequestError:
            # The provider rejected the request as invalid (HTTP 400).
            #
            # On this path the only unusual thing about the request is the
            # bound schema, and providers do refuse schemas their constrained
            # decoder cannot compile: Gemini answers a nested schema with
            # bounded arrays with "too many states for serving". Treat that
            # as "no native structured output *for this schema*" and take the
            # prompted path, which is what the fallback exists for.
            #
            # Deliberately narrow. A rate limit, a timeout or a refused key
            # propagates, because retrying those in a different shape spends
            # a second call to fail the same way. ``ModelInvalidRequestError``
            # is LangChain's provider-neutral class for this condition, so
            # the rule is not keyed to one vendor's wording.
            #
            # The guarantee degrades from constrained decoding to
            # validate-or-raise, never to unchecked: ``_validate`` below
            # still refuses anything the schema does not accept, and the
            # returned flag records which path ran.
            pass
        else:
            if isinstance(response, schema):
                return response, True
            # Some providers return a dict even from the native path.
            return _validate(response, schema), True

    prompted = [*messages, HumanMessage(content=schema_block(name, schema))]
    reply = await model.ainvoke(prompted, config=config)  # type: ignore[arg-type]
    _refuse_if_truncated(reply, schema)
    return _validate(_text_of(reply), schema), False


#: Finish reasons that mean "the provider stopped because it ran out of room".
#: ``length`` is LangChain's normalised form; the rest are what providers
#: send. Compared case-insensitively.
_TRUNCATED = frozenset({"length", "max_tokens", "max_output_tokens", "model_length"})


def _refuse_if_truncated(reply: object, schema: type[BaseModel]) -> None:
    """Say "cut off", not "invalid JSON", when the reply ran out of room.

    A reply stopped at the token limit is almost always unterminated JSON,
    and :func:`_parse_json` would report exactly that -- true, useless, and
    pointing at the model's competence rather than at a number in
    ``app/llm/roles.py``. This phase lost a real debugging session to that
    message, so the condition gets named where it happens.
    """
    metadata = getattr(reply, "response_metadata", None)
    if not isinstance(metadata, dict):
        return
    for key in ("normalized_finish_reason", "finish_reason", "stop_reason"):
        value = metadata.get(key)
        if isinstance(value, str) and value.lower() in _TRUNCATED:
            raise LlmOutputError(
                f"The reply for {schema.__name__} was cut off at the model's output limit "
                f"({value}). Raise the role's max_output_tokens in app/llm/roles.py, or "
                "give the agent a smaller batch."
            )


def _validate[T: BaseModel](payload: object, schema: type[T]) -> T:
    """Parse and validate, refusing anything that does not fit.

    Deliberately strict. The temptation at this point is to repair a
    near-miss — drop an unexpected field, default a missing one — and that
    is how a requirement with no quote becomes a requirement with an empty
    quote, which the grounding check would then reject for the wrong reason.
    Better to fail here, where the message names the real problem.
    """
    if isinstance(payload, schema):
        return payload

    data: object = payload
    if isinstance(payload, str):
        data = _parse_json(payload)

    if not isinstance(data, dict):
        raise LlmOutputError(
            f"Expected a JSON object for {schema.__name__}, got {type(data).__name__}."
        )

    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise LlmOutputError(f"{schema.__name__} was not satisfied: {_first_problem(exc)}") from exc


def _parse_json(text: str) -> object:
    body = text.strip()
    fenced = _FENCE.match(body)
    if fenced:
        body = fenced.group("body")

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        # One retry against the outermost braces: a model that prefixed a
        # sentence to otherwise valid JSON has not really failed.
        start, end = body.find("{"), body.rfind("}")
        if 0 <= start < end:
            try:
                return json.loads(body[start : end + 1])
            except json.JSONDecodeError:
                pass
        raise LlmOutputError(f"The reply was not valid JSON: {exc.msg}.") from exc


def _text_of(message: object) -> str:
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return str(content)


def _first_problem(exc: ValidationError) -> str:
    """One readable sentence, not a wall of validation output.

    The full detail goes nowhere near a user: it echoes the model's reply,
    and the model's reply contains document text.
    """
    errors = exc.errors()
    if not errors:
        return "the reply did not match the expected shape"
    first = errors[0]
    location = ".".join(str(part) for part in first.get("loc", ())) or "(root)"
    return f"{location}: {first.get('msg', 'invalid')}"
