"""Building the chat model for a task role.

This is the whole public surface of the LLM layer in Phase 4:
``get_chat_model(role, ...)`` returns something to call plus a record of what
it actually resolved to. Phase 10 replaces the body with the registry,
router, fallback chain and circuit breaker without changing that signature —
which is the point of shipping it now rather than letting six phases of
agents call providers directly and then rewriting them all.

Three rules hold here and will keep holding:

* **No model ID is written in Python.** Everything comes from configuration
  (ADR-0006). Provider catalogues change under us; a literal in a module is
  a literal nobody updates.
* **A missing credential is never fatal.** It degrades to the mock provider
  and says so, in the return value and in ``llm_usage``. A platform that
  refuses to boot without a paid API key cannot be developed on or tested.
* **Keys do not travel.** They are read from ``Settings`` as ``SecretStr``,
  handed straight to the provider constructor, and never logged, returned,
  or put in a trace payload.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.llm.errors import LlmConfigurationError
from app.llm.providers.mock import MODEL_ID as MOCK_MODEL_ID
from app.llm.providers.mock import MockChatModel
from app.llm.roles import RoleProfile, profile_for
from app.models.enums import TaskRole

logger = get_logger(__name__)

MOCK_PROVIDER = "mock"

#: LangChain provider prefix -> the settings field holding its credential.
#: Keyed on the prefix ``init_chat_model`` itself understands, so adding a
#: provider is one row here plus the package in pyproject.
_CREDENTIAL_FIELDS: dict[str, str] = {
    "google_genai": "gemini_api_key",
    "groq": "groq_api_key",
    "openai": "openai_api_key",
    "anthropic": "anthropic_api_key",
}

#: Constructor keyword each provider expects its key under. They disagree,
#: and the alternative — setting an environment variable before constructing
#: the client — would both break the "no module reads os.environ" rule and
#: leave a key sitting in the process environment for anything to read.
_CREDENTIAL_KWARGS: dict[str, str] = {
    "google_genai": "google_api_key",
    "groq": "api_key",
    "openai": "api_key",
    "anthropic": "api_key",
}


@dataclass(frozen=True, slots=True)
class ModelHandle:
    """A model to call, and the truth about which one it is.

    ``requested_model`` and ``actual_model`` differ whenever a fallback
    happened. Usage accounting records both: a cost report that attributed
    tokens to the model somebody *asked* for would be fiction.
    """

    model: BaseChatModel
    role: TaskRole
    requested_provider: str
    requested_model: str
    actual_provider: str
    actual_model: str
    fallback_reason: str | None = None

    @property
    def is_mock(self) -> bool:
        return self.actual_provider == MOCK_PROVIDER


def resolve_model_id(
    role: TaskRole,
    *,
    settings: Settings,
    project_preferences: dict[str, Any] | None = None,
) -> str:
    """Which model identifier this role should use, in ``provider:model`` form.

    Precedence, lowest first: the deployment default, the per-role map, then
    the project's own preference. Returning the mock identifier is a normal
    outcome, not a failure — it is what an unconfigured deployment gets.
    """
    chosen = settings.llm_default_model.strip()
    role_models = settings.llm_role_models or {}
    if role.value in role_models:
        chosen = role_models[role.value].strip()

    preferences = project_preferences or {}
    # A project only reaches a live provider by opting in explicitly. The
    # default is the mock, so uploading a confidential document to a project
    # nobody has configured cannot send its contents anywhere.
    if preferences.get("use_live_models") is True:
        override = preferences.get("models", {})
        if isinstance(override, dict) and isinstance(override.get(role.value), str):
            chosen = override[role.value].strip()
    elif preferences:
        chosen = ""

    return chosen or MOCK_MODEL_ID


def split_model_id(model_id: str) -> tuple[str, str]:
    """``"google_genai:gemini-x"`` -> ``("google_genai", "gemini-x")``."""
    provider, separator, model = model_id.partition(":")
    if not separator:
        raise LlmConfigurationError(
            f"Model identifier {model_id!r} is not in 'provider:model' form. "
            "Set LLM_ROLE_MODELS or LLM_DEFAULT_MODEL to e.g. "
            "'google_genai:<model>'."
        )
    return provider, model


def get_chat_model(
    role: TaskRole,
    *,
    settings: Settings | None = None,
    project_preferences: dict[str, Any] | None = None,
) -> ModelHandle:
    """Build the chat model for ``role``.

    Never raises for a missing credential — that path degrades to the mock
    and is reported through :attr:`ModelHandle.fallback_reason`. It *does*
    raise :class:`LlmConfigurationError` for a malformed identifier or an
    unknown provider, because those are our bugs and masking them by quietly
    answering with a mock would hide a broken deployment behind plausible
    text.
    """
    settings = settings or get_settings()
    profile = profile_for(role)
    model_id = resolve_model_id(role, settings=settings, project_preferences=project_preferences)
    provider, model_name = split_model_id(model_id)

    if provider == MOCK_PROVIDER:
        return _mock_handle(role, requested=model_id, reason=None)

    credential = _credential_for(provider, settings)
    if credential is None:
        logger.warning(
            "llm_credential_missing",
            role=role.value,
            requested_model=model_id,
            # The key's *name*, never its value.
            credential=_CREDENTIAL_FIELDS.get(provider, "unknown"),
        )
        return _mock_handle(role, requested=model_id, reason="missing_credential")

    # Imported here, not at module scope: `init_chat_model` pulls in the
    # provider package on first use, and a deployment running entirely on the
    # mock should not pay that import cost — nor fail if the optional
    # provider package is absent.
    from langchain.chat_models import init_chat_model

    try:
        # Collected into one mapping because the credential keyword's
        # *name* varies by provider, which `init_chat_model`'s overloads
        # cannot express. Everything here is forwarded verbatim to the
        # provider's own constructor.
        options: dict[str, Any] = {
            "temperature": profile.temperature,
            "max_tokens": _output_budget(profile, settings),
            "timeout": settings.llm_request_timeout_seconds,
            "max_retries": settings.llm_max_retries,
            _CREDENTIAL_KWARGS[provider]: credential,
        }
        model = init_chat_model(model_name, model_provider=provider, **options)
    except Exception as exc:
        raise LlmConfigurationError(f"Could not build model {model_id!r}: {exc}") from exc

    return ModelHandle(
        model=model,
        role=role,
        requested_provider=provider,
        requested_model=model_id,
        actual_provider=provider,
        actual_model=model_id,
    )


def _output_budget(profile: RoleProfile, settings: Settings) -> int:
    """How many tokens this role may produce.

    The role's own budget, unless an operator has set a global ceiling.

    Applied this way round deliberately. The ceiling used to be a populated
    default and was applied as an unconditional ``min()``, so it quietly
    overrode every role that asked for more: an extraction agent given 2048
    was built with 1536 and returned a reply cut off mid-string. A truncated
    JSON reply does not look like a budget problem from the outside — it
    looks like a model that cannot follow a schema — which is why the
    ceiling now has to be asked for.
    """
    ceiling = settings.llm_max_output_tokens
    if ceiling > 0:
        return min(profile.max_output_tokens, ceiling)
    return profile.max_output_tokens


def _credential_for(provider: str, settings: Settings) -> SecretStr | None:
    field = _CREDENTIAL_FIELDS.get(provider)
    if field is None:
        raise LlmConfigurationError(
            f"Unknown provider {provider!r}. Known providers: "
            f"{', '.join(sorted([MOCK_PROVIDER, *_CREDENTIAL_FIELDS]))}."
        )
    secret: SecretStr = getattr(settings, field)
    return secret if secret.get_secret_value().strip() else None


def _mock_handle(role: TaskRole, *, requested: str, reason: str | None) -> ModelHandle:
    profile = profile_for(role)
    requested_provider, _ = (
        requested.split(":", 1) if ":" in requested else (MOCK_PROVIDER, requested)
    )
    return ModelHandle(
        model=MockChatModel(
            temperature=profile.temperature,
            max_tokens=profile.max_output_tokens,
        ),
        role=role,
        requested_provider=requested_provider,
        requested_model=requested,
        actual_provider=MOCK_PROVIDER,
        actual_model=MOCK_MODEL_ID,
        fallback_reason=reason,
    )
