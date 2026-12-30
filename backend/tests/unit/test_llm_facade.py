"""Model selection, the mock provider, and usage accounting.

The two properties worth protecting here are that a deployment with no
credentials still works, and that a credential never comes back out —
neither in a return value, a log line, nor a repr.
"""

from __future__ import annotations

import pytest
from langchain_core.outputs import ChatGeneration, LLMResult
from pydantic import SecretStr

from app.core.config import Settings
from app.llm.client import (
    MOCK_PROVIDER,
    _output_budget,
    get_chat_model,
    resolve_model_id,
    split_model_id,
)
from app.llm.errors import (
    LlmConfigurationError,
    LlmRateLimitedError,
    LlmTimeoutError,
)
from app.llm.providers.mock import INSUFFICIENT_EVIDENCE, MockChatModel
from app.llm.providers.mock import MODEL_ID as MOCK_MODEL_ID
from app.llm.roles import ROLE_PROFILES, profile_for
from app.llm.usage import UsageCollector
from app.models.enums import TaskRole

pytestmark = pytest.mark.anyio


def settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


# ------------------------------------------------------------------- routing


def test_every_role_has_a_profile() -> None:
    """A role without one would raise at the moment an agent first used it,
    which is the worst possible time to find out."""
    for role in TaskRole:
        assert profile_for(role) is ROLE_PROFILES[role]


def test_no_model_id_is_hardcoded_for_a_live_provider() -> None:
    """ADR-0006: model identifiers come from configuration only.

    An unconfigured deployment resolves to the mock — never to someone's
    favourite model name left in a module.
    """
    for role in TaskRole:
        assert resolve_model_id(role, settings=settings()) == MOCK_MODEL_ID


def test_a_role_specific_model_beats_the_deployment_default() -> None:
    configured = settings(
        llm_default_model="google_genai:default-model",
        llm_role_models={"rag_answer": "google_genai:role-model"},
    )

    assert resolve_model_id(TaskRole.RAG_ANSWER, settings=configured).endswith("role-model")
    assert resolve_model_id(TaskRole.REASONING, settings=configured).endswith("default-model")


def test_a_project_reaches_a_live_provider_only_by_opting_in() -> None:
    """The default must be the mock.

    Otherwise uploading a confidential document to a project nobody has
    configured would send its contents to a third party.
    """
    configured = settings(llm_default_model="google_genai:some-model")

    opted_out = resolve_model_id(
        TaskRole.RAG_ANSWER, settings=configured, project_preferences={"use_live_models": False}
    )
    opted_in = resolve_model_id(
        TaskRole.RAG_ANSWER,
        settings=configured,
        project_preferences={
            "use_live_models": True,
            "models": {"rag_answer": "google_genai:chosen"},
        },
    )

    assert opted_out == MOCK_MODEL_ID
    assert opted_in == "google_genai:chosen"


def test_a_malformed_model_identifier_is_an_error_not_a_silent_mock() -> None:
    """Our bug, surfaced. Quietly answering with a mock would hide a broken
    deployment behind plausible text."""
    with pytest.raises(LlmConfigurationError, match="provider:model"):
        split_model_id("gemini-2.5-flash")


def test_an_unknown_provider_is_rejected() -> None:
    configured = settings(llm_default_model="telepathy:brain-v2")

    with pytest.raises(LlmConfigurationError, match="Unknown provider"):
        get_chat_model(TaskRole.RAG_ANSWER, settings=configured)


# --------------------------------------------------------------- credentials


def test_a_missing_credential_degrades_to_the_mock_and_says_so() -> None:
    configured = settings(llm_default_model="google_genai:some-model")

    handle = get_chat_model(TaskRole.RAG_ANSWER, settings=configured)

    assert handle.is_mock
    assert handle.actual_provider == MOCK_PROVIDER
    assert handle.requested_model == "google_genai:some-model"
    assert handle.fallback_reason == "missing_credential"


def test_the_handle_never_carries_the_key() -> None:
    configured = settings(
        llm_default_model="google_genai:some-model",
        gemini_api_key=SecretStr("super-secret-key-value"),
    )

    handle = get_chat_model(TaskRole.RAG_ANSWER, settings=configured)

    assert "super-secret-key-value" not in repr(handle)
    assert "super-secret-key-value" not in str(handle.actual_model)


# ------------------------------------------------------------ mock behaviour


async def test_the_mock_answers_from_the_passages_it_was_given() -> None:
    """What makes the citation plumbing testable: an answer that cites [1]
    really was built from passage 1."""
    model = MockChatModel()
    prompt = (
        '<passage index="1" document="srs.pdf" pages="p. 4">'
        "The refund window is 30 days from delivery."
        "</passage>"
    )

    reply = await model.ainvoke(prompt)

    assert "30 days" in str(reply.content)
    assert "[1]" in str(reply.content)


async def test_the_mock_is_deterministic() -> None:
    model = MockChatModel()

    first = await model.ainvoke("a question with no passages")
    second = await model.ainvoke("a question with no passages")

    assert first.content == second.content


async def test_an_empty_passage_yields_the_sentinel() -> None:
    model = MockChatModel()
    prompt = '<passage index="1" document="a.pdf" pages="p. 1">   </passage>'

    reply = await model.ainvoke(prompt)

    assert str(reply.content).strip() == INSUFFICIENT_EVIDENCE


@pytest.mark.parametrize(
    ("directive", "expected"),
    [("mock:rate_limit", LlmRateLimitedError), ("mock:timeout", LlmTimeoutError)],
)
async def test_the_mock_can_be_asked_to_fail(directive: str, expected: type[Exception]) -> None:
    """Retry and fallback paths need something to fail against that is not
    a genuinely broken provider."""
    model = MockChatModel()

    with pytest.raises(expected):
        await model.ainvoke(f"please {directive} now")


# ------------------------------------------------------------------- usage


async def test_usage_is_captured_from_the_normalised_metadata() -> None:
    collector = UsageCollector()
    message = _ai_message_with_usage(input_tokens=120, output_tokens=30)

    await collector.on_chat_model_start({}, [])
    await collector.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]))

    assert collector.snapshot.prompt_tokens == 120
    assert collector.snapshot.completion_tokens == 30
    assert collector.snapshot.total_tokens == 150
    assert collector.snapshot.latency_ms is not None


async def test_unreported_tokens_stay_unknown_rather_than_zero() -> None:
    """ "We do not know" and "it was free" must not render as the same
    number in a cost report."""
    collector = UsageCollector()
    message = _ai_message_with_usage(input_tokens=None, output_tokens=None)

    await collector.on_chat_model_start({}, [])
    await collector.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]))

    assert collector.snapshot.prompt_tokens is None
    assert collector.snapshot.total_tokens is None


async def test_a_failure_is_still_recorded() -> None:
    """A 429 after 800 prompt tokens has cost quota; a usage table that only
    records successes understates spend by exactly what nobody watches."""
    collector = UsageCollector()

    await collector.on_chat_model_start({}, [])
    await collector.on_llm_error(LlmRateLimitedError("slow down"))

    assert collector.snapshot.error_type == "LlmRateLimitedError"
    assert collector.snapshot.latency_ms is not None


async def test_the_error_message_is_truncated() -> None:
    """Provider errors sometimes echo a slice of the prompt, and the prompt
    can contain confidential document text."""
    collector = UsageCollector()

    await collector.on_llm_error(RuntimeError("x" * 5000))

    assert collector.snapshot.error_message is not None
    assert len(collector.snapshot.error_message) <= 500


def _ai_message_with_usage(*, input_tokens: int | None, output_tokens: int | None):  # type: ignore[no-untyped-def]
    from langchain_core.messages import AIMessage

    if input_tokens is None:
        return AIMessage(content="hello")
    return AIMessage(
        content="hello",
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens or 0,
            "total_tokens": input_tokens + (output_tokens or 0),
        },
    )


# --------------------------------------------------------- output budgets


class TestTheOutputBudget:
    """What a role is allowed to emit, and who gets to lower it.

    The global ceiling used to default to 1536 and was applied as an
    unconditional ``min()``, so the per-role budgets below it never took
    effect. Nothing failed loudly: the provider stopped at the limit and
    the caller reported invalid JSON. These tests pin the shape that keeps
    a cost guard available without letting it silently rewrite the table.
    """

    def test_a_role_gets_its_own_budget_by_default(self) -> None:
        for role in TaskRole:
            assert _output_budget(profile_for(role), settings()) == (
                ROLE_PROFILES[role].max_output_tokens
            )

    def test_an_operator_can_still_cap_spend(self) -> None:
        capped = settings(llm_max_output_tokens=512)

        assert _output_budget(profile_for(TaskRole.CODE_GENERATION), capped) == 512

    def test_a_ceiling_above_the_role_changes_nothing(self) -> None:
        generous = settings(llm_max_output_tokens=100_000)
        profile = profile_for(TaskRole.RAG_ANSWER)

        assert _output_budget(profile, generous) == profile.max_output_tokens

    def test_the_roles_that_echo_their_source_have_room_to(self) -> None:
        """Extraction and classification quote the document back verbatim.

        A budget that cannot hold the quotes makes the grounding check
        impossible to satisfy, because the quote is what gets checked.
        """
        for role in (TaskRole.EXTRACTION, TaskRole.CLASSIFICATION):
            assert profile_for(role).max_output_tokens >= 4096
