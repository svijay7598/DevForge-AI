"""Application configuration — the single source of truth for settings.

Hard rule, inherited from the ClaimFlow project and enforced by review:
**no other module reads ``os.environ`` directly.** Everything goes through
``get_settings()`` so that tests can swap configuration deterministically and
so secrets live in exactly one place.

Two pydantic-settings gotchas are handled here deliberately:

1. Nested ``BaseSettings`` classes do *not* inherit ``env_file`` from their
   parent. It must be declared on every settings class that needs it.
2. A ``list[str]`` field makes pydantic-settings attempt a JSON decode of the
   raw env value, so ``CORS_ORIGINS=a,b`` raises. ``NoDecode`` plus a
   ``mode="before"`` validator is the supported fix.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, SecretStr, computed_field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# backend/app/core/config.py -> core -> app -> backend -> <repo root>
REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env"


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    """Root settings object. Instantiate via :func:`get_settings`."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---- Application ----
    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_name: str = "DevForge AI"
    log_level: str = "INFO"
    api_port: int = 8000

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:4200"]
    )

    # ---- Database ----
    database_url: str = "postgresql+asyncpg://devforge:devforge@localhost:5433/devforge"

    # ---- Redis ----
    redis_url: str = "redis://localhost:6379/0"

    # ---- Security ----
    jwt_secret: SecretStr = SecretStr("")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 14
    devforge_master_key: SecretStr = SecretStr("")

    # ---- LLM bootstrap credentials (seeded into llm_providers on first boot) ----
    groq_api_key: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    anthropic_api_key: SecretStr = SecretStr("")
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_endpoint: str = ""
    azure_openai_deployment: str = ""
    azure_openai_api_version: str = ""

    llm_default_provider: str = "mock"
    llm_request_timeout_seconds: float = 60.0
    llm_max_retries: int = 2

    # ---- Embeddings ----
    embedding_model: str = "sentence-transformers/all-mpnet-base-v2"
    embedding_dim: int = 768

    # ---- Optional external search ----
    serper_api_key: SecretStr = SecretStr("")
    enable_web_search: bool = False

    # ---- Observability ----
    langfuse_public_key: SecretStr = SecretStr("")
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_host: str = ""
    otel_exporter_otlp_endpoint: str = ""

    # ---- Uploads ----
    max_upload_size_mb: int = 50
    upload_storage_path: str = "./storage/documents"

    # ---------------------------------------------------------------- validators
    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: Any) -> Any:
        """Accept ``a,b,c`` as well as a real list, but never attempt JSON."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: Any) -> Any:
        if isinstance(value, str):
            upper = value.upper()
            allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
            if upper not in allowed:
                raise ValueError(f"log_level must be one of {sorted(allowed)}, got {value!r}")
            return upper
        return value

    # ---------------------------------------------------------------- derived
    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_production(self) -> bool:
        return self.app_env is AppEnv.PRODUCTION

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sync_database_url(self) -> str:
        """Alembic and other sync tooling need the psycopg driver, not asyncpg."""
        return self.database_url.replace("+asyncpg", "")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    def configured_llm_providers(self) -> list[str]:
        """Providers that have a usable bootstrap credential.

        The mock provider is always available, which is what lets the whole
        platform boot — and CI run — with no credentials at all.
        """
        candidates = {
            "groq": self.groq_api_key,
            "gemini": self.gemini_api_key,
            "openai": self.openai_api_key,
            "anthropic": self.anthropic_api_key,
            "azure_openai": self.azure_openai_api_key,
        }
        live = [name for name, key in candidates.items() if key.get_secret_value().strip()]
        return ["mock", *live]


@lru_cache
def get_settings() -> Settings:
    """Process-wide cached settings singleton."""
    return Settings()


MIN_SECRET_BYTES = 32


class ConfigurationError(RuntimeError):
    """Raised at startup when a deployment is unsafely configured."""


def validate_runtime_settings(settings: Settings) -> list[str]:
    """Check deployment-critical settings.

    Returns a list of problems. In production the caller refuses to start; in
    development they are logged as warnings so a new contributor is not
    blocked by a missing secret on their first `make dev`.

    HS256 with a key shorter than the hash output does not provide the
    security the algorithm claims (RFC 7518 §3.2), which is why length is
    checked and not merely presence.
    """
    problems: list[str] = []

    jwt_secret = settings.jwt_secret.get_secret_value()
    if not jwt_secret:
        problems.append("JWT_SECRET is not set; authentication cannot work.")
    elif len(jwt_secret.encode("utf-8")) < MIN_SECRET_BYTES:
        problems.append(
            f"JWT_SECRET is shorter than {MIN_SECRET_BYTES} bytes, which is below "
            "the minimum for HS256. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(64))"'
        )

    if settings.is_production:
        if not settings.devforge_master_key.get_secret_value():
            problems.append(
                "DEVFORGE_MASTER_KEY is not set; provider credentials cannot be encrypted at rest."
            )
        if "*" in settings.cors_origins:
            problems.append("CORS_ORIGINS must not be '*' in production.")

    return problems
