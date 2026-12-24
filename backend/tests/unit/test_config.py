"""Settings behaviour — the two pydantic-settings traps and the derived values."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import AppEnv, Settings, get_settings, validate_runtime_settings


class TestCorsOrigins:
    def test_comma_separated_string_is_split(self, make_settings) -> None:
        settings = make_settings(CORS_ORIGINS="http://a.test,http://b.test")
        assert settings.cors_origins == ["http://a.test", "http://b.test"]

    def test_whitespace_is_stripped_and_blanks_dropped(self, make_settings) -> None:
        settings = make_settings(CORS_ORIGINS=" http://a.test , , http://b.test ")
        assert settings.cors_origins == ["http://a.test", "http://b.test"]

    def test_single_origin_is_still_a_list(self, make_settings) -> None:
        settings = make_settings(CORS_ORIGINS="http://only.test")
        assert settings.cors_origins == ["http://only.test"]

    def test_json_like_value_is_not_json_decoded(self, make_settings) -> None:
        """A bare string must never be fed to a JSON parser — that was the bug."""
        settings = make_settings(CORS_ORIGINS="http://a.test")
        assert settings.cors_origins == ["http://a.test"]


class TestLogLevel:
    def test_is_upper_cased(self, make_settings) -> None:
        assert make_settings(LOG_LEVEL="debug").log_level == "DEBUG"

    def test_rejects_unknown_level(self, make_settings) -> None:
        with pytest.raises(ValidationError):
            make_settings(LOG_LEVEL="chatty")


class TestDerivedValues:
    def test_sync_database_url_strips_asyncpg_driver(self, make_settings) -> None:
        settings = make_settings(DATABASE_URL="postgresql+asyncpg://u:p@localhost:5433/db")
        assert settings.sync_database_url == "postgresql://u:p@localhost:5433/db"

    def test_is_production_only_for_production(self, make_settings) -> None:
        assert make_settings(APP_ENV="production").is_production is True
        assert make_settings(APP_ENV="development").is_production is False
        assert make_settings(APP_ENV="staging").is_production is False

    def test_app_env_parses_to_enum(self, make_settings) -> None:
        assert make_settings(APP_ENV="staging").app_env is AppEnv.STAGING

    def test_upload_size_converts_to_bytes(self, make_settings) -> None:
        assert make_settings(MAX_UPLOAD_SIZE_MB="2").max_upload_size_bytes == 2 * 1024 * 1024


class TestSecrets:
    def test_secrets_are_not_exposed_by_repr(self, make_settings) -> None:
        settings = make_settings(JWT_SECRET="super-secret-value")
        assert "super-secret-value" not in repr(settings)
        assert "super-secret-value" not in str(settings.jwt_secret)
        assert settings.jwt_secret.get_secret_value() == "super-secret-value"

    def test_secrets_are_not_exposed_by_model_dump(self, make_settings) -> None:
        settings = make_settings(GROQ_API_KEY="gsk-should-not-leak")
        assert "gsk-should-not-leak" not in str(settings.model_dump())


class TestConfiguredProviders:
    def test_mock_is_always_available(self, make_settings) -> None:
        """With no credentials at all the platform must still boot."""
        assert make_settings().configured_llm_providers() == ["mock"]

    def test_live_providers_are_detected(self, make_settings) -> None:
        providers = make_settings(
            GROQ_API_KEY="gsk-x", GEMINI_API_KEY="AIza-y"
        ).configured_llm_providers()
        assert providers == ["mock", "groq", "gemini"]

    def test_blank_key_is_not_a_provider(self, make_settings) -> None:
        assert make_settings(GROQ_API_KEY="   ").configured_llm_providers() == ["mock"]


class TestCaching:
    def test_get_settings_is_cached(self) -> None:
        assert get_settings() is get_settings()


class TestPhase4Settings:
    """Guards added with retrieval, and the blank-value case."""

    def test_production_refuses_the_offline_embedder(self, make_settings) -> None:
        # It matches wording, not meaning. Shipping it would mean citations
        # that look confident and were retrieved by coincidence.
        settings = make_settings(
            APP_ENV="production",
            EMBEDDING_BACKEND="deterministic",
            JWT_SECRET="x" * 48,
            DEVFORGE_MASTER_KEY="y" * 48,
            CORS_ORIGINS="https://app.test",
        )
        problems = validate_runtime_settings(settings)
        assert any("EMBEDDING_BACKEND" in problem for problem in problems)

    def test_production_accepts_the_real_embedder(self, make_settings) -> None:
        settings = make_settings(
            APP_ENV="production",
            EMBEDDING_BACKEND="sentence-transformers",
            JWT_SECRET="x" * 48,
            DEVFORGE_MASTER_KEY="y" * 48,
            CORS_ORIGINS="https://app.test",
        )
        problems = validate_runtime_settings(settings)
        assert not any("EMBEDDING_BACKEND" in problem for problem in problems)

    def test_production_accepts_the_azure_embedder(self, make_settings) -> None:
        settings = make_settings(
            APP_ENV="production",
            EMBEDDING_BACKEND="azure-openai",
            AZURE_OPENAI_ENDPOINT="https://example.openai.azure.com",
            AZURE_OPENAI_API_KEY="test-key",
            AZURE_OPENAI_EMBEDDING_DEPLOYMENT="embed",
            JWT_SECRET="x" * 48,
            DEVFORGE_MASTER_KEY="y" * 48,
            CORS_ORIGINS="https://app.test",
        )
        problems = validate_runtime_settings(settings)
        assert not any("EMBEDDING_BACKEND" in problem for problem in problems)

    def test_azure_without_credentials_is_refused_in_every_environment(self, make_settings) -> None:
        """Not a production-only check.

        A backend selected without its credentials has no safe degraded mode:
        falling back to another embedder would silently change the vector
        space, and starting anyway just moves the failure to the first
        document ingested, far from the setting that caused it.
        """
        settings = make_settings(
            APP_ENV="development",
            EMBEDDING_BACKEND="azure-openai",
            AZURE_OPENAI_ENDPOINT="https://example.openai.azure.com",
            JWT_SECRET="x" * 48,
        )
        problems = validate_runtime_settings(settings)
        missing = [problem for problem in problems if "AZURE_OPENAI_API_KEY" in problem]
        assert missing, problems
        assert "AZURE_OPENAI_EMBEDDING_DEPLOYMENT" in missing[0]
        assert "AZURE_OPENAI_ENDPOINT" not in missing[0]

    def test_overlap_at_or_above_chunk_size_is_refused_everywhere(self, make_settings) -> None:
        # Each window would start at or before the previous one, and the
        # splitter would never terminate.
        settings = make_settings(CHUNK_SIZE_CHARS="400", CHUNK_OVERLAP_CHARS="400")
        problems = validate_runtime_settings(settings)
        assert any("CHUNK_OVERLAP_CHARS" in problem for problem in problems)

    def test_a_blank_distance_override_means_use_the_embedder_default(self, make_settings) -> None:
        # An empty value in a .env is commonplace; dying on one would be a
        # confusing way to fail, and "absent" already has a meaning here.
        settings = make_settings(RETRIEVAL_MAX_DISTANCE="")
        assert settings.retrieval_max_distance is None

    def test_a_real_distance_override_is_honoured(self, make_settings) -> None:
        settings = make_settings(RETRIEVAL_MAX_DISTANCE="0.42")
        assert settings.retrieval_max_distance == 0.42

    def test_role_models_parse_from_json_in_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Read through the environment, not through init kwargs.

        pydantic-settings JSON-decodes a complex field only when it comes
        from an environment source. Passing the same string as a keyword
        argument fails — which is a property of the library, and the reason
        this test does not use the ``make_settings`` factory.
        """
        monkeypatch.setenv("LLM_ROLE_MODELS", '{"rag_answer": "google_genai:some-model"}')
        settings = Settings(_env_file=None)
        assert settings.llm_role_models == {"rag_answer": "google_genai:some-model"}

    def test_an_empty_role_map_is_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_ROLE_MODELS", "{}")
        assert Settings(_env_file=None).llm_role_models == {}
