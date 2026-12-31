"""Structured output on providers that have it, and on the one that does not.

Two claims.

**Nothing invalid gets through.** Both paths end in Pydantic validation, so
a reply that does not fit the schema raises rather than being coerced into
something plausible. The temptation at that point is to repair a near-miss;
these tests pin the decision not to.

**The offline path really works.** ``MockChatModel`` is the default provider
when no credentials are configured, and it is a ``SimpleChatModel`` with no
tool-calling support. If the fallback did not work, Phase 6a's feature would
be the first one that cannot run in CI.

**A refused schema is not a failed run.** Gemini rejects this phase's
extraction schema outright -- "too many states for serving" -- which is a
400, not a missing capability, and arrives from ``ainvoke`` rather than from
``with_structured_output``. Found by running the thing against a real key.
Those tests live in ``TestARefusedSchema``.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.exceptions import ModelInvalidRequestError, ModelRateLimitError
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field

from app.agents.base import _identify
from app.agents.requirements.brd_agent import BrdExtractionAgent, render_pages
from app.agents.requirements.schemas import BrdExtraction, RequirementAnalysis
from app.agents.structured import SCHEMA_OPEN, schema_block, structured_invoke
from app.llm.errors import LlmOutputError
from app.llm.providers.mock import _SCHEMA_BLOCK, MockChatModel
from tests.unit.test_requirement_rules import SPECIFICATION, page


class Pet(BaseModel):
    name: str
    legs: int = Field(ge=0)


class Recorder(MockChatModel):
    """A mock that remembers what it was asked."""

    seen: list[str] = []

    def _call(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> str:
        self.seen.append("\n\n".join(str(message.content) for message in messages))
        return super()._call(messages, stop, run_manager, **kwargs)


class Scripted(MockChatModel):
    """Returns exactly what it was told to, so parsing can be tested."""

    reply: str = "{}"

    def _call(self, messages: Any, stop: Any = None, run_manager: Any = None, **kwargs: Any) -> str:
        return self.reply


class Native(MockChatModel):
    """A stand-in for a provider that supports constrained decoding."""

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        class Bound:
            async def ainvoke(self, _messages: Any, **_kwargs: Any) -> Any:
                return schema(name="Ada", legs=4)

        return Bound()


class TestTheTwoPaths:
    async def test_native_structured_output_is_used_when_available(self) -> None:
        result, native = await structured_invoke(
            Native(), [HumanMessage(content="a pet")], Pet, name="pet"
        )

        assert native is True
        assert result.name == "Ada"

    async def test_the_fallback_runs_when_the_provider_has_none(self) -> None:
        """``SimpleChatModel`` cannot bind tools; that must not be fatal."""
        model = Recorder(seen=[])

        _, native = await structured_invoke(model, [HumanMessage(content="a pet")], Pet, name="pet")

        assert native is False

    async def test_the_fallback_puts_the_schema_in_the_prompt(self) -> None:
        model = Recorder(seen=[])

        await structured_invoke(model, [HumanMessage(content="a pet")], Pet, name="pet")

        assert SCHEMA_OPEN.format(name="pet") in model.seen[-1]

    def test_the_block_carries_the_real_json_schema(self) -> None:
        block = schema_block("pet", Pet)

        assert '"legs"' in block
        assert "markdown" in block.lower()


class TestNothingInvalidGetsThrough:
    async def test_a_schema_violation_is_refused(self) -> None:
        model = Scripted(reply=json.dumps({"name": "Ada", "legs": -1}))

        with pytest.raises(LlmOutputError, match="legs"):
            await structured_invoke(model, [HumanMessage(content="x")], Pet, name="pet")

    async def test_a_missing_field_is_refused_not_defaulted(self) -> None:
        model = Scripted(reply=json.dumps({"legs": 4}))

        with pytest.raises(LlmOutputError, match="name"):
            await structured_invoke(model, [HumanMessage(content="x")], Pet, name="pet")

    async def test_unparseable_output_is_refused(self) -> None:
        model = Scripted(reply="I am afraid I cannot do that.")

        with pytest.raises(LlmOutputError, match="not valid JSON"):
            await structured_invoke(model, [HumanMessage(content="x")], Pet, name="pet")

    async def test_a_json_array_is_refused(self) -> None:
        model = Scripted(reply="[1, 2, 3]")

        with pytest.raises(LlmOutputError, match="JSON object"):
            await structured_invoke(model, [HumanMessage(content="x")], Pet, name="pet")

    async def test_the_error_does_not_echo_the_reply(self) -> None:
        """A reply contains document text; an error message is logged widely."""
        model = Scripted(reply=json.dumps({"name": "Ada", "legs": -1, "secret": "cardholder"}))

        with pytest.raises(LlmOutputError) as caught:
            await structured_invoke(model, [HumanMessage(content="x")], Pet, name="pet")

        assert "cardholder" not in str(caught.value)


class TestToleratedImperfections:
    async def test_a_markdown_fence_is_tolerated(self) -> None:
        model = Scripted(reply='```json\n{"name": "Ada", "legs": 4}\n```')

        result, _ = await structured_invoke(model, [HumanMessage(content="x")], Pet, name="pet")

        assert result.name == "Ada"

    async def test_a_prefixed_sentence_is_tolerated(self) -> None:
        model = Scripted(reply='Certainly. {"name": "Ada", "legs": 4}')

        result, _ = await structured_invoke(model, [HumanMessage(content="x")], Pet, name="pet")

        assert result.legs == 4

    async def test_a_multimodal_reply_is_read(self) -> None:
        class Parts(MockChatModel):
            async def ainvoke(self, _messages: Any, **_kwargs: Any) -> Any:
                return AIMessage(content=[{"type": "text", "text": '{"name": "Ada", "legs": 4}'}])

        result, _ = await structured_invoke(Parts(), [HumanMessage(content="x")], Pet, name="pet")

        assert result.name == "Ada"


class TestTheMockAnswersSchemas:
    """The stand-in has to be *checkable*, not convincing.

    Its requirements are built from obligations present in the prompt, so a
    requirement it reports really is in the document at the text it quotes.
    That is what lets grounding, merging and provenance all be exercised
    with no network at all.
    """

    def test_the_delimiters_agree_between_the_adapter_and_the_mock(self) -> None:
        """Duplicated across the import boundary C4 forbids crossing; pinned here."""
        rendered = schema_block("brd_extraction", BrdExtraction)

        assert _SCHEMA_BLOCK.search(rendered) is not None

    async def test_the_mock_satisfies_the_extraction_schema(self) -> None:
        result, native = await structured_invoke(
            MockChatModel(),
            [HumanMessage(content=render_pages([page()]))],
            BrdExtraction,
            name="brd_extraction",
        )

        assert native is False
        assert isinstance(result, BrdExtraction)
        assert result.requirements

    async def test_every_quote_the_mock_returns_is_in_the_prompt(self) -> None:
        source = page()
        result, _ = await structured_invoke(
            MockChatModel(),
            [HumanMessage(content=render_pages([source]))],
            BrdExtraction,
            name="brd_extraction",
        )

        collapsed = " ".join(source.text.split()).lower()
        for requirement in result.requirements:
            assert " ".join(requirement.quote.split()).lower() in collapsed

    async def test_the_mock_satisfies_the_analysis_schema(self) -> None:
        quote = SPECIFICATION.splitlines()[3]
        prompt = f"<requirements>\n<quote>{quote}</quote>\n</requirements>"

        result, _ = await structured_invoke(
            MockChatModel(),
            [HumanMessage(content=prompt)],
            RequirementAnalysis,
            name="requirement_analysis",
        )

        assert isinstance(result, RequirementAnalysis)
        assert result.items

    async def test_the_mock_declines_to_classify(self) -> None:
        """Where a schema offers "unknown", the stand-in uses it.

        Picking the first enum member instead would make the mock assert a
        classification it has no basis for -- exactly what every prompt in
        this phase tells a real model not to do.
        """
        result, _ = await structured_invoke(
            MockChatModel(),
            [HumanMessage(content=render_pages([page()]))],
            BrdExtraction,
            name="brd_extraction",
        )

        assert all(item.kind.value == "unknown" for item in result.requirements)

    async def test_the_mock_invents_no_identifiers(self) -> None:
        result, _ = await structured_invoke(
            MockChatModel(),
            [HumanMessage(content=render_pages([page()]))],
            BrdExtraction,
            name="brd_extraction",
        )

        assert all(item.external_ref is None for item in result.requirements)

    async def test_an_unknown_schema_still_gets_a_valid_answer(self) -> None:
        """Added agents must not need the mock taught about them."""
        result, _ = await structured_invoke(
            MockChatModel(), [HumanMessage(content="anything")], Pet, name="pet"
        )

        assert isinstance(result, Pet)


class TestAgentFailuresAreReturned:
    async def test_a_provider_failure_becomes_an_outcome_not_an_exception(self) -> None:
        """One agent failing must not discard a run's other work."""
        outcome = await BrdExtractionAgent().run(pages=[page("mock:unavailable shall apply here")])

        assert outcome.result is None
        assert outcome.error is not None
        assert outcome.succeeded is False

    async def test_a_build_failure_becomes_an_outcome(self) -> None:
        outcome = await BrdExtractionAgent().run(pages="not a list")

        assert outcome.result is None
        assert "could not be built" in (outcome.error or "")

    async def test_a_failure_does_not_leak_provider_detail(self) -> None:
        outcome = await BrdExtractionAgent().run(pages=[page("mock:timeout shall apply here")])

        assert outcome.error is not None
        assert "Traceback" not in outcome.error

    async def test_a_successful_run_records_what_answered(self) -> None:
        outcome = await BrdExtractionAgent().run(pages=[page()])

        assert outcome.succeeded
        assert outcome.prompt_version == "brd_extraction.v1"
        assert outcome.is_mock is True
        assert outcome.actual_model.startswith("mock:")


class TestARefusedSchema:
    """A provider that will not compile our schema still has to answer.

    Gemini accepts ``with_structured_output`` happily and then answers the
    invocation with HTTP 400 "the specified schema produces a constraint
    that has too many states for serving". Before this was handled, every
    agent in a Gemini-configured deployment failed and the run degraded to
    rules only -- quietly, because the rules path produces a believable
    result.
    """

    class Refusing(MockChatModel):
        """Binds the schema, then refuses the call the way Gemini does."""

        def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:  # type: ignore[override]
            class Bound:
                async def ainvoke(self, _messages: Any, **_kwargs: Any) -> Any:
                    raise ModelInvalidRequestError(
                        "400 INVALID_ARGUMENT: the specified schema produces a "
                        "constraint that has too many states for serving"
                    )

            return Bound()

    class RateLimited(MockChatModel):
        """Refuses for a reason a different shape would not fix."""

        attempts: list[str] = []

        def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:  # type: ignore[override]
            attempts = self.attempts

            class Bound:
                async def ainvoke(self, _messages: Any, **_kwargs: Any) -> Any:
                    attempts.append("native")
                    raise ModelRateLimitError("429 too many requests")

            return Bound()

        def _call(self, messages: Any, stop: Any = None, run_manager: Any = None, **kw: Any) -> str:
            self.attempts.append("prompted")
            return super()._call(messages, stop, run_manager, **kw)

    async def test_a_refused_schema_falls_back_to_prompting(self) -> None:
        result, native = await structured_invoke(
            self.Refusing(), [HumanMessage(content="a pet named Ada with 4 legs")], Pet, name="pet"
        )

        assert native is False, "the caller must be told the weaker path ran"
        assert isinstance(result, Pet)

    async def test_the_fallback_still_validates(self) -> None:
        """Degrading to prompting must not degrade to trusting the reply."""

        class RefusingThenGarbage(self.Refusing):  # type: ignore[name-defined,misc]
            def _call(self, messages: Any, stop: Any = None, run: Any = None, **kw: Any) -> str:
                return json.dumps({"name": "Ada", "legs": -3})

        with pytest.raises(LlmOutputError):
            await structured_invoke(
                RefusingThenGarbage(), [HumanMessage(content="a pet")], Pet, name="pet"
            )

    async def test_a_rate_limit_is_not_retried_in_a_different_shape(self) -> None:
        """The narrow rule, pinned.

        Retrying a rate-limited call with the schema in the prompt spends a
        second call to fail the same way, and hides the real reason behind a
        parse error. Only an invalid-request refusal takes the fallback.
        """
        model = self.RateLimited(attempts=[])

        with pytest.raises(ModelRateLimitError):
            await structured_invoke(model, [HumanMessage(content="a pet")], Pet, name="pet")

        assert model.attempts == ["native"]


class TestATruncatedReply:
    """A reply cut off at the token limit says so.

    This phase lost a debugging session to "The reply was not valid JSON:
    Unterminated string" -- a true message that points at the model rather
    than at ``max_output_tokens``. Gemini reported ``finish_reason:
    MAX_TOKENS`` in the same response and nobody was reading it.
    """

    class CutOff(MockChatModel):
        """Answers with unterminated JSON and admits why."""

        reason: str = "MAX_TOKENS"

        async def ainvoke(self, _input: Any, config: Any = None, **_kw: Any) -> AIMessage:
            return AIMessage(
                content='{"name": "Ada", "le',
                response_metadata={"finish_reason": self.reason},
            )

    async def test_the_message_names_the_output_limit(self) -> None:
        with pytest.raises(LlmOutputError) as caught:
            await structured_invoke(self.CutOff(), [HumanMessage(content="a pet")], Pet, name="pet")

        assert "cut off" in str(caught.value)
        assert "max_output_tokens" in str(caught.value)

    async def test_the_normalised_finish_reason_is_read_too(self) -> None:
        """Providers disagree on the word; LangChain normalises it to `length`."""

        class Normalised(self.CutOff):  # type: ignore[name-defined,misc]
            async def ainvoke(self, _input: Any, config: Any = None, **_kw: Any) -> AIMessage:
                return AIMessage(
                    content='{"name": "Ada", "le',
                    response_metadata={"normalized_finish_reason": "length"},
                )

        with pytest.raises(LlmOutputError, match="cut off"):
            await structured_invoke(Normalised(), [HumanMessage(content="a pet")], Pet, name="pet")

    async def test_a_complete_reply_is_not_mistaken_for_a_truncated_one(self) -> None:
        class Complete(self.CutOff):  # type: ignore[name-defined,misc]
            async def ainvoke(self, _input: Any, config: Any = None, **_kw: Any) -> AIMessage:
                return AIMessage(
                    content=json.dumps({"name": "Ada", "legs": 4}),
                    response_metadata={"finish_reason": "STOP"},
                )

        result, native = await structured_invoke(
            Complete(), [HumanMessage(content="a pet")], Pet, name="pet"
        )

        assert native is False
        assert result.legs == 4


class TestTheRecordedModelIdentifier:
    """One ``provider:model``, never two."""

    def test_a_prefixed_identifier_is_not_prefixed_again(self) -> None:
        assert (
            _identify("google_genai", "google_genai:gemini-flash-lite-latest")
            == "google_genai:gemini-flash-lite-latest"
        )

    def test_a_bare_model_name_gets_its_provider(self) -> None:
        assert _identify("groq", "llama-3.1-8b") == "groq:llama-3.1-8b"

    def test_a_similar_prefix_is_not_mistaken_for_the_provider(self) -> None:
        """``google`` must not match ``google_genai:...``."""
        assert _identify("google", "google_genai:x") == "google:google_genai:x"

    def test_a_missing_half_is_not_padded_with_a_colon(self) -> None:
        assert _identify("", "mock:deterministic-v1") == "mock:deterministic-v1"
        assert _identify("mock", "") == "mock"
