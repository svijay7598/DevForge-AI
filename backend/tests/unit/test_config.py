"""Settings behaviour — the two pydantic-settings traps and the derived values."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import AppEnv, get_settings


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
