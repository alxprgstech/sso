"""Real PostgreSQL: auth/OIDC/privacy responses clear cookies with matching attributes."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import urllib.parse
import uuid

import httpx
import pytest
from app.cli.bootstrap_admin import execute_bootstrap
from app.core.security import hash_password
from app.database import get_db
from app.main import app
from app.models.oidc import OIDCClient, OIDCRedirectUri
from app.models.user import PasswordCredential, User
from app.services.admin_service import AdminService
from app.services.reauthentication_service import payload_digest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.helpers.privacy import record_test_consent

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
PASSWORD = "CookieClearSynthetic2026!"  # pragma: allowlist secret -- synthetic test fixture


@contextlib.asynccontextmanager
async def _client(pg_engine, scheme: str):
    session_factory = async_sessionmaker(
        bind=pg_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )

    async def _override_get_db():
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_get_db
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 123))
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url=f"{scheme}://testserver"
        ) as client:
            yield client
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous


def _cookie_header(response: httpx.Response, name: str) -> str:
    headers = [
        value for value in response.headers.get_list("set-cookie") if value.startswith(f"{name}=")
    ]
    assert headers, response.headers.get_list("set-cookie")
    return headers[-1]


def _attrs(header: str) -> dict[str, str | bool]:
    result: dict[str, str | bool] = {}
    for part in header.split(";")[1:]:
        key, separator, value = part.strip().partition("=")
        result[key.lower()] = value if separator else True
    return result


def _assert_clear_header(header: str, name: str, *, secure: bool) -> None:
    attrs = _attrs(header)
    assert header.startswith(f"{name}=")
    assert attrs.get("max-age") == "0"
    assert attrs.get("path") == "/"
    assert "httponly" in attrs
    assert str(attrs.get("samesite", "")).lower() == "lax"
    assert "domain" not in attrs
    assert attrs.get("secure", False) is secure


async def _user(pg_session, username: str) -> User:
    user = User(
        username=username,
        email=f"{username}@example.test",
        email_verified=True,
        is_active=True,
    )
    user.password_credential = PasswordCredential(password_hash=hash_password(PASSWORD))
    pg_session.add(user)
    await record_test_consent(pg_session, user)
    await pg_session.commit()
    await pg_session.refresh(user)
    return user


async def _client_row(pg_session) -> tuple[OIDCClient, str]:
    redirect_uri = "https://rp.example.test/callback"
    client = OIDCClient(
        client_id=f"cookie_client_{uuid.uuid4().hex[:8]}",
        client_name="Cookie browser test",
        client_type="public",
        allowed_scopes="openid profile email",
    )
    pg_session.add(client)
    await pg_session.flush()
    pg_session.add(OIDCRedirectUri(client_id=client.id, uri=redirect_uri))
    await pg_session.commit()
    await pg_session.refresh(client, ["redirect_uris"])
    return client, redirect_uri


def _pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )
    return verifier, challenge


async def test_https_host_cookies_clear_for_logout_oidc_logout_and_interaction_pg(
    pg_session, pg_engine
):
    user = await _user(pg_session, "https_cookie_user")
    client_row, redirect_uri = await _client_row(pg_session)
    _, challenge = _pkce_pair()
    async with _client(pg_engine, "https") as client:
        login = await client.post(
            "/api/v1/auth/login", json={"username": user.username, "password": PASSWORD}
        )
        assert login.status_code == 200, login.json()
        login_header = _cookie_header(login, "__Host-alx_session")
        assert _attrs(login_header).keys() >= {"secure", "httponly", "samesite", "path"}
        csrf = login.json()["csrf_token"]

        params = {
            "client_id": client_row.client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid profile email",
            "prompt": "login",
            "state": "state-1",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        first_authorize = await client.get(
            "/oauth/authorize", params=params, follow_redirects=False
        )
        assert first_authorize.status_code == 302
        interaction_header = _cookie_header(first_authorize, "__Host-oidc_interaction")
        assert _attrs(interaction_header).keys() >= {"secure", "httponly", "samesite", "path"}

        # A fresh authenticated session completes the bound interaction and
        # clears the __Host-oidc_interaction cookie.
        relogin = await client.post(
            "/api/v1/auth/login", json={"username": user.username, "password": PASSWORD}
        )
        assert relogin.status_code == 200, relogin.json()
        csrf = relogin.json()["csrf_token"]
        completed = await client.get("/oauth/authorize", params=params, follow_redirects=False)
        assert completed.status_code == 302
        assert completed.headers["location"].startswith(redirect_uri)
        code = urllib.parse.parse_qs(urllib.parse.urlparse(completed.headers["location"]).query)[
            "code"
        ][0]
        assert code
        _assert_clear_header(
            _cookie_header(completed, "__Host-oidc_interaction"),
            "__Host-oidc_interaction",
            secure=True,
        )
        assert "__Host-oidc_interaction" not in set(client.cookies.keys())

        oidc_logout = await client.post("/oauth/logout", data={"csrf_token": csrf})
        assert oidc_logout.status_code == 302
        _assert_clear_header(
            _cookie_header(oidc_logout, "__Host-alx_session"),
            "__Host-alx_session",
            secure=True,
        )
        assert "__Host-alx_session" not in set(client.cookies.keys())

        relogin = await client.post(
            "/api/v1/auth/login", json={"username": user.username, "password": PASSWORD}
        )
        assert relogin.status_code == 200, relogin.json()
        csrf = relogin.json()["csrf_token"]
        logout = await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
        assert logout.status_code == 200, logout.json()
        _assert_clear_header(
            _cookie_header(logout, "__Host-alx_session"),
            "__Host-alx_session",
            secure=True,
        )
        assert "__Host-alx_session" not in set(client.cookies.keys())


async def test_https_forced_password_change_clears_host_cookie_pg(pg_session, pg_engine):
    assert (
        await execute_bootstrap(
            pg_session,
            "cookie_owner",
            "cookie-owner@example.test",
            "OwnerSyntheticPassword2026!",
            "closed",
        )
    )[0] == 0
    user = await AdminService.create_user(
        pg_session,
        "cookie_temp_user",
        "cookie-temp@example.test",
        PASSWORD,
        roles=["user"],
    )
    async with _client(pg_engine, "https") as client:
        login = await client.post(
            "/api/v1/auth/login", json={"username": user.username, "password": PASSWORD}
        )
        assert login.status_code == 200, login.json()
        assert login.json()["user"]["session_purpose"] == "password_change"
        login_header = _cookie_header(login, "__Host-alx_session")
        assert _attrs(login_header).get("secure") is True
        csrf = login.json()["csrf_token"]
        path = "/api/v1/auth/change-password"
        payload = {
            "current_password": PASSWORD,
            "new_password": "CookiePermanentSynthetic2026!",  # pragma: allowlist secret
        }
        proof = await client.post(
            "/api/v1/auth/reauthentication",
            headers={"X-CSRF-Token": csrf},
            json={
                "action": f"POST {path}",
                "payload_hash": payload_digest(json.dumps(payload).encode()),
                "current_password": PASSWORD,
            },
        )
        assert proof.status_code == 200, proof.json()
        result = await client.post(
            path,
            headers={
                "X-CSRF-Token": csrf,
                "X-Reauthentication": proof.json()["authorization"],
            },
            json=payload,
        )
        assert result.status_code == 200, result.json()
        assert result.json()["requires_login"] is True
        _assert_clear_header(
            _cookie_header(result, "__Host-alx_session"),
            "__Host-alx_session",
            secure=True,
        )
        assert "__Host-alx_session" not in set(client.cookies.keys())


async def test_dev_http_privacy_cancel_clears_dev_cookie_pg(pg_session, pg_engine):
    user = await _user(pg_session, "dev_cookie_user")
    async with _client(pg_engine, "http") as client:
        login = await client.post(
            "/api/v1/auth/login", json={"username": user.username, "password": PASSWORD}
        )
        assert login.status_code == 200, login.json()
        login_header = _cookie_header(login, "alx_session")
        assert _attrs(login_header).get("secure", False) is False
        csrf = login.json()["csrf_token"]

        started = await client.post(
            "/api/v1/auth/account-deletion/reauthenticate",
            headers={"X-CSRF-Token": csrf},
            json={"action": "request", "current_password": PASSWORD},
        )
        assert started.status_code == 200, started.json()
        assert started.json()["factor_required"] is False
        requested = await client.post(
            "/api/v1/auth/account-deletion",
            headers={"X-CSRF-Token": csrf},
            json={"authorization": started.json()["authorization"]},
        )
        assert requested.status_code == 202, requested.json()
        limited_header = _cookie_header(requested, "alx_session")
        assert "Max-Age=3600" in limited_header
        limited_csrf = requested.headers["X-CSRF-Token"]
        started_cancel = await client.post(
            "/api/v1/auth/account-deletion/reauthenticate",
            headers={"X-CSRF-Token": limited_csrf},
            json={"action": "cancel", "current_password": PASSWORD},
        )
        assert started_cancel.status_code == 200, started_cancel.json()
        assert started_cancel.json()["factor_required"] is False
        cancelled = await client.request(
            "DELETE",
            "/api/v1/auth/account-deletion",
            headers={"X-CSRF-Token": limited_csrf},
            json={"authorization": started_cancel.json()["authorization"]},
        )
        assert cancelled.status_code == 200, cancelled.json()
        _assert_clear_header(
            _cookie_header(cancelled, "alx_session"),
            "alx_session",
            secure=False,
        )
        assert "alx_session" not in set(client.cookies.keys())
