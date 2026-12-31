"""Authentication against the real database."""

from __future__ import annotations

import pytest

from tests.integration.helpers import register

pytestmark = pytest.mark.integration


class TestRegistration:
    async def test_register_returns_tokens_and_creates_an_organization(self, live_client) -> None:
        account = await register(
            live_client, email="founder@acme.example.com", organization_name="Acme"
        )
        assert account.access_token
        assert account.refresh_token
        assert account.organization_id

    async def test_registering_the_same_email_twice_is_a_conflict(self, live_client) -> None:
        await register(live_client, email="dup@acme.example.com", organization_name="Acme")
        response = await live_client.post(
            "/api/v1/auth/register",
            json={
                "email": "dup@acme.example.com",
                "password": "CorrectHorseBattery9",
                "full_name": "Other",
                "organization_name": "Other Org",
            },
        )
        assert response.status_code == 409
        assert response.headers["content-type"].startswith("application/problem+json")

    async def test_weak_password_is_rejected_with_a_useful_message(self, live_client) -> None:
        response = await live_client.post(
            "/api/v1/auth/register",
            json={
                "email": "weak@acme.example.com",
                "password": "short",
                "full_name": "Weak",
                "organization_name": "Weak Org",
            },
        )
        assert response.status_code == 422
        assert "12 characters" in response.text

    async def test_the_registrant_becomes_the_organization_owner(self, live_client) -> None:
        account = await register(
            live_client, email="owner@acme.example.com", organization_name="Acme"
        )
        me = await live_client.get("/api/v1/auth/me", headers=account.auth)
        assert me.json()["organizations"][0]["role"] == "owner"
        assert "org:delete" in me.json()["permissions"]

    async def test_password_is_never_returned_anywhere(self, live_client) -> None:
        account = await register(
            live_client, email="secret@acme.example.com", organization_name="Acme"
        )
        me = await live_client.get("/api/v1/auth/me", headers=account.auth)
        assert "password" not in me.text.lower()
        assert "hashed" not in me.text.lower()


class TestLogin:
    async def test_login_with_correct_credentials(self, live_client) -> None:
        account = await register(
            live_client, email="login@acme.example.com", organization_name="Acme"
        )
        response = await live_client.post(
            "/api/v1/auth/login",
            json={"email": account.email, "password": account.password},
        )
        assert response.status_code == 200
        assert response.json()["access_token"]

    async def test_wrong_password_is_rejected(self, live_client) -> None:
        account = await register(
            live_client, email="wrong@acme.example.com", organization_name="Acme"
        )
        response = await live_client.post(
            "/api/v1/auth/login",
            json={"email": account.email, "password": "NotThePassword123"},
        )
        assert response.status_code == 401

    async def test_unknown_and_wrong_password_are_indistinguishable(self, live_client) -> None:
        """No account-enumeration oracle.

        Both responses must carry the same status and the same message, or an
        attacker can map which emails are registered.
        """
        account = await register(
            live_client, email="known@acme.example.com", organization_name="Acme"
        )
        wrong_password = await live_client.post(
            "/api/v1/auth/login",
            json={"email": account.email, "password": "NotThePassword123"},
        )
        unknown_user = await live_client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@acme.example.com", "password": "NotThePassword123"},
        )
        assert wrong_password.status_code == unknown_user.status_code == 401
        assert wrong_password.json()["detail"] == unknown_user.json()["detail"]

    async def test_email_is_case_insensitive(self, live_client) -> None:
        account = await register(
            live_client, email="case@acme.example.com", organization_name="Acme"
        )
        response = await live_client.post(
            "/api/v1/auth/login",
            json={"email": "CASE@ACME.EXAMPLE.COM", "password": account.password},
        )
        assert response.status_code == 200


class TestTokenRefresh:
    async def test_refresh_returns_a_new_pair(self, live_client) -> None:
        account = await register(
            live_client, email="refresh@acme.example.com", organization_name="Acme"
        )
        response = await live_client.post(
            "/api/v1/auth/refresh", json={"refresh_token": account.refresh_token}
        )
        assert response.status_code == 200
        body = response.json()
        assert body["refresh_token"] != account.refresh_token

    async def test_rotated_token_still_authenticates(self, live_client) -> None:
        account = await register(
            live_client, email="rotate@acme.example.com", organization_name="Acme"
        )
        rotated = (
            await live_client.post(
                "/api/v1/auth/refresh", json={"refresh_token": account.refresh_token}
            )
        ).json()
        me = await live_client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {rotated['access_token']}"},
        )
        assert me.status_code == 200

    async def test_reusing_a_refresh_token_revokes_the_whole_family(self, live_client) -> None:
        """Reuse means the token leaked, so every descendant is cut off."""
        account = await register(
            live_client, email="reuse@acme.example.com", organization_name="Acme"
        )
        first = (
            await live_client.post(
                "/api/v1/auth/refresh", json={"refresh_token": account.refresh_token}
            )
        ).json()

        # Replay the original — this is the attacker.
        replay = await live_client.post(
            "/api/v1/auth/refresh", json={"refresh_token": account.refresh_token}
        )
        assert replay.status_code == 401
        assert "already been used" in replay.json()["detail"]

        # The legitimate holder's newer token is now dead too.
        after = await live_client.post(
            "/api/v1/auth/refresh", json={"refresh_token": first["refresh_token"]}
        )
        assert after.status_code == 401

    async def test_garbage_refresh_token_is_rejected(self, live_client) -> None:
        response = await live_client.post(
            "/api/v1/auth/refresh", json={"refresh_token": "not-a-real-token"}
        )
        assert response.status_code == 401

    async def test_logout_revokes_the_refresh_token(self, live_client) -> None:
        account = await register(
            live_client, email="logout@acme.example.com", organization_name="Acme"
        )
        logout = await live_client.post(
            "/api/v1/auth/logout",
            json={"refresh_token": account.refresh_token},
            headers=account.auth,
        )
        assert logout.status_code == 204

        after = await live_client.post(
            "/api/v1/auth/refresh", json={"refresh_token": account.refresh_token}
        )
        assert after.status_code == 401


class TestProtectedEndpoints:
    async def test_missing_token_is_401(self, live_client) -> None:
        response = await live_client.get("/api/v1/auth/me")
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/problem+json")

    async def test_malformed_token_is_401(self, live_client) -> None:
        response = await live_client.get(
            "/api/v1/auth/me", headers={"Authorization": "Bearer not.a.jwt"}
        )
        assert response.status_code == 401

    async def test_error_bodies_carry_a_correlation_id(self, live_client) -> None:
        response = await live_client.get("/api/v1/auth/me")
        assert response.json()["correlation_id"]
