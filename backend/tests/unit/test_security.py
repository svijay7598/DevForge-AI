"""Password hashing and JWT handling — no database, no network."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from freezegun import freeze_time

from app.core.security import (
    ALGORITHM_ALLOWLIST,
    TokenError,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    refresh_token_expiry,
    verify_password,
)

TEST_SECRET = "unit-test-secret-at-least-32-bytes-long!!"
OTHER_SECRET = "a-completely-different-secret-value-32b!"


class TestPasswordHashing:
    def test_hash_is_argon2id(self) -> None:
        assert hash_password("a-sufficiently-long-password").startswith("$argon2id$")

    def test_correct_password_verifies(self) -> None:
        hashed = hash_password("correct horse battery staple")
        assert verify_password("correct horse battery staple", hashed) is True

    def test_wrong_password_rejected(self) -> None:
        hashed = hash_password("correct horse battery staple")
        assert verify_password("Correct horse battery staple", hashed) is False

    def test_same_password_hashes_differently(self) -> None:
        """Distinct salts — identical hashes would leak shared passwords."""
        assert hash_password("same-password-here") != hash_password("same-password-here")

    def test_malformed_hash_returns_false_rather_than_raising(self) -> None:
        # A corrupted row must deny login, not 500 the endpoint.
        assert verify_password("anything", "not-a-valid-hash") is False

    def test_empty_stored_hash_is_rejected(self) -> None:
        assert verify_password("anything", "") is False


class TestAccessTokens:
    def test_round_trip_preserves_claims(self, make_settings) -> None:
        settings = make_settings(JWT_SECRET=TEST_SECRET)
        user_id, org_id = uuid.uuid4(), uuid.uuid4()

        token, expires = create_access_token(
            settings=settings,
            user_id=user_id,
            email="dev@example.test",
            organization_id=org_id,
        )
        claims = decode_access_token(token, settings=settings)

        assert claims.user_id == user_id
        assert claims.organization_id == org_id
        assert claims.email == "dev@example.test"
        assert claims.expires_at.replace(microsecond=0) == expires.replace(microsecond=0)

    def test_token_without_organization_decodes(self, make_settings) -> None:
        settings = make_settings(JWT_SECRET=TEST_SECRET)
        token, _ = create_access_token(
            settings=settings,
            user_id=uuid.uuid4(),
            email="solo@example.test",
            organization_id=None,
        )
        assert decode_access_token(token, settings=settings).organization_id is None

    def test_expired_token_is_rejected(self, make_settings) -> None:
        settings = make_settings(JWT_SECRET=TEST_SECRET, ACCESS_TOKEN_EXPIRE_MINUTES="1")
        with freeze_time("2026-01-01 00:00:00"):
            token, _ = create_access_token(
                settings=settings,
                user_id=uuid.uuid4(),
                email="dev@example.test",
                organization_id=None,
            )
        with freeze_time("2026-01-01 00:02:00"), pytest.raises(TokenError, match="expired"):
            decode_access_token(token, settings=settings)

    def test_token_signed_with_another_secret_is_rejected(self, make_settings) -> None:
        issuer = make_settings(JWT_SECRET=TEST_SECRET)
        verifier = make_settings(JWT_SECRET=OTHER_SECRET)
        token, _ = create_access_token(
            settings=issuer,
            user_id=uuid.uuid4(),
            email="dev@example.test",
            organization_id=None,
        )
        with pytest.raises(TokenError):
            decode_access_token(token, settings=verifier)

    def test_unsigned_token_is_rejected(self, make_settings) -> None:
        """The classic `alg: none` attack must not work."""
        settings = make_settings(JWT_SECRET=TEST_SECRET)
        forged = jwt.encode(
            {
                "sub": str(uuid.uuid4()),
                "type": "access",
                "iat": int(datetime.now(UTC).timestamp()),
                "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
            },
            key="",
            algorithm="none",
        )
        with pytest.raises(TokenError):
            decode_access_token(forged, settings=settings)

    def test_refresh_token_is_not_accepted_as_access_token(self, make_settings) -> None:
        settings = make_settings(JWT_SECRET=TEST_SECRET)
        impostor = jwt.encode(
            {
                "sub": str(uuid.uuid4()),
                "type": "refresh",
                "iat": int(datetime.now(UTC).timestamp()),
                "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
            },
            TEST_SECRET,
            algorithm="HS256",
        )
        with pytest.raises(TokenError, match="not an access token"):
            decode_access_token(impostor, settings=settings)

    def test_missing_secret_is_a_clear_configuration_error(self, make_settings) -> None:
        settings = make_settings(JWT_SECRET="")
        with pytest.raises(TokenError, match="JWT_SECRET is not configured"):
            create_access_token(
                settings=settings,
                user_id=uuid.uuid4(),
                email="dev@example.test",
                organization_id=None,
            )

    def test_algorithm_outside_the_allowlist_is_refused(self, make_settings) -> None:
        settings = make_settings(JWT_SECRET=TEST_SECRET, JWT_ALGORITHM="none")
        with pytest.raises(TokenError, match="Unsupported JWT algorithm"):
            create_access_token(
                settings=settings,
                user_id=uuid.uuid4(),
                email="dev@example.test",
                organization_id=None,
            )

    def test_allowlist_excludes_asymmetric_and_none(self) -> None:
        assert "none" not in ALGORITHM_ALLOWLIST
        assert "RS256" not in ALGORITHM_ALLOWLIST

    def test_garbage_is_rejected(self, make_settings) -> None:
        settings = make_settings(JWT_SECRET=TEST_SECRET)
        with pytest.raises(TokenError):
            decode_access_token("not.a.jwt", settings=settings)


class TestRefreshTokens:
    def test_tokens_are_unique_and_long(self) -> None:
        tokens = {generate_refresh_token() for _ in range(50)}
        assert len(tokens) == 50
        assert all(len(t) >= 43 for t in tokens)

    def test_hash_is_deterministic_and_hides_the_token(self) -> None:
        token = generate_refresh_token()
        digest = hash_refresh_token(token)
        assert digest == hash_refresh_token(token)
        assert token not in digest
        assert len(digest) == 64

    def test_different_tokens_hash_differently(self) -> None:
        assert hash_refresh_token("a") != hash_refresh_token("b")

    def test_expiry_honours_configuration(self, make_settings) -> None:
        settings = make_settings(REFRESH_TOKEN_EXPIRE_DAYS="7")
        now = datetime(2026, 6, 1, tzinfo=UTC)
        assert refresh_token_expiry(settings, now=now) == now + timedelta(days=7)
