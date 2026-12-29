"""Explicit suite: pytest tests/sdk_contract_live.py (guarded fresh PG; loopback SSO).

This module is deliberately outside pytest's default filename glob: it requires
both SDK drivers built/installed. The dedicated workflow selects it explicitly.
A missing driver or database is a failure, never a successful skipped scenario.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn
from app.config import get_settings
from app.core.security import async_hash_password
from app.main import app
from app.models.oidc import OIDCClient, OIDCRedirectUri
from app.models.user import PasswordCredential, User

from tests.helpers.privacy import record_test_consent

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
ROOT = Path(__file__).resolve().parents[1]
CALLBACK = "https://rp.example.test/callback"
ISSUER = "https://issuer.example.test"
ACTION = "account.change"


def require(truth, label):
    # Disable credential-bearing pytest assertion introspection.
    if not truth:
        pytest.fail(label, pytrace=False)


def configure_loopback_provider(monkeypatch, base):
    from app import main
    from app.core import security
    from app.services import oidc_service

    settings = (main.settings, get_settings(), security.settings, oidc_service.settings)
    overrides = {
        "OIDC_ISSUER": ISSUER,
        "BASE_URL": base,
        "FRONTEND_URL": base,
        "FEATURE_EXTERNAL_STEP_UP_ENABLED": True,
    }
    for cfg in settings:
        for setting_name, value in overrides.items():
            monkeypatch.setattr(cfg, setting_name, value)


async def wait_for_provider_start(server, task):
    async with asyncio.timeout(10):
        while not server.started:
            if task.done():
                await task
                raise RuntimeError("SSO loopback server did not start")
            await asyncio.sleep(0.01)


@asynccontextmanager
async def isolated_provider(monkeypatch):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        configure_loopback_provider(monkeypatch, base)
        # Bind exclusively to an ephemeral loopback socket. App's existing
        # test DB dependency is the only persistence adapter, never a fake OP.
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                lifespan="off",
                access_log=False,
                log_config=None,
                log_level="error",
            )
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            await wait_for_provider_start(server, task)
            yield base
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)


@asynccontextmanager
async def selected_lifecycle_provider(monkeypatch):
    docker_issuer = os.environ.get("SDK_CONTRACT_DOCKER_ISSUER")
    if not docker_issuer:
        async with isolated_provider(monkeypatch) as base:
            yield base, ISSUER
        return
    # CI creates a one-run random fixture identity. Never accept arbitrary URLs.
    import re

    if not re.fullmatch(r"https://[a-f0-9]{32}\.sdk-contract\.invalid", docker_issuer):
        raise RuntimeError("Not a disposable SDK contract issuer")
    base = "http://127.0.0.1:18751"
    async with httpx.AsyncClient(base_url=base, trust_env=False, follow_redirects=False) as probe:
        meta = await probe.get("/.well-known/openid-configuration")
        require(
            meta.status_code == 200 and meta.json().get("issuer") == docker_issuer,
            "isolated Docker SSO did not advertise the expected disposable identity",
        )
        require(meta.json().get("token_endpoint") == base + "/oauth/token", "unexpected OP origin")
    yield base, docker_issuer


async def driver(lang, params, op, **extra):
    if lang == "python":
        cmd = [
            sys.executable,
            str(ROOT / "packages/python-sdk/tests/run_contract_flow.py"),
        ]
    else:
        cmd = [
            "cargo",
            "run",
            "--quiet",
            "--locked",
            "--manifest-path",
            "packages/rust-sdk/Cargo.toml",
            "--example",
            "contract_flow",
        ]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "packages/python-sdk"), str(ROOT / "backend")])
    data = json.dumps({**params, "op": op, **extra}).encode()
    completed = await asyncio.to_thread(
        subprocess.run,
        cmd,
        input=data,
        capture_output=True,
        check=False,
        timeout=300,
        cwd=ROOT,
        env=env,
    )
    require(completed.returncode == 0, f"{lang}/{op}: driver failed; output withheld")
    try:
        result = json.loads(completed.stdout)
    except ValueError:
        pytest.fail(f"{lang}/{op}: expected a JSON response", pytrace=False)
    require(isinstance(result, dict), f"{lang}/{op}: expected an object")
    return result


async def seed(db, profile):
    secret = secrets.token_urlsafe(30) if profile == "confidential" else None
    password = secrets.token_urlsafe(30)
    user = User(username="sdk_contract_user", email="sdk-user@example.test", email_verified=True)
    user.password_credential = PasswordCredential(password_hash=await async_hash_password(password))
    rp = OIDCClient(
        client_id="contract-client",
        client_type=profile,
        client_name="SDK contract",
        allowed_scopes="openid profile email",
        step_up_enabled=secret is not None,
        step_up_assurance_levels="reauth_basic" if secret else "",
        step_up_actions=ACTION if secret else "",
        step_up_max_ttl_seconds=120,
    )
    if secret:
        rp.client_secret_hash = await async_hash_password(secret)
    rp.redirect_uris = [OIDCRedirectUri(uri=CALLBACK)]
    db.add_all([user, rp])
    await record_test_consent(db, user)
    return user, rp.client_id, secret, password


async def authorize_exchange(browser, lang, params):
    auth = await driver(lang, params, "authorize")
    require("url" in auth and "verifier" in auth, f"{lang}: no authorization request")
    url = urlsplit(auth["url"])
    require(
        url.path == "/oauth/authorize" and not url.fragment and url.query,
        "wrong authorize endpoint",
    )
    # Open only our loopback OP; the SDK may construct its browser URL under the public issuer.
    r = await browser.get(url.path + "?" + url.query)
    require(r.status_code == 302, f"{lang}: SSO refused authorization")
    target = urlsplit(r.headers["location"])
    require(
        target._replace(query="", fragment="").geturl() == CALLBACK,
        "incorrect registered redirect",
    )
    query = parse_qs(target.query)
    require(
        query.get("state") == [auth["state"]] and len(query.get("code", [])) == 1,
        "invalid callback",
    )
    args = {
        "code": query["code"][0],
        "verifier": auth["verifier"],
        "nonce": auth["nonce"],
        "state": query["state"][0],
        "expected_state": auth["state"],
    }
    result = await driver(lang, params, "exchange", **args)
    require(
        all(result.get(k) for k in ("access_token", "id_token", "refresh_token")),
        f"{lang}: incomplete token set",
    )
    return result


@dataclass(frozen=True)
class StepUpSession:
    browser: httpx.AsyncClient
    subject: str
    password: str = field(repr=False)
    csrf: str = field(repr=False)


async def step_up(session: StepUpSession, lang, params, db):
    browser, subject, password, csrf = (
        session.browser,
        session.subject,
        session.password,
        session.csrf,
    )
    common = dict(
        subject=subject,
        action=ACTION,
        payload_hash="a" * 64,
        assurance="reauth_basic",
        description="Synthetic SDK compatibility approval",
        ttl_seconds=120,
    )

    async def approve():
        created = await driver(lang, params, "step_create", **common)
        require(
            all(k in created for k in ("request_token", "request", "state")),
            f"{lang}: step-up create",
        )
        r = await browser.post(
            "/api/v1/step-up/requests/" + created["request_token"] + "/verify",
            headers={"X-CSRF-Token": csrf},
            json={"plan": "password", "method": "password", "password": password},
        )
        require(r.status_code == 200 and r.json()["completed"], f"{lang}: hosted confirmation")
        callback = parse_qs(urlsplit(r.json()["redirect_to"]).query)
        require(callback.get("state") == [created["state"]], "step-up callback state")
        args = dict(
            request=created["request"],
            code=callback["code"][0],
            state=created["state"],
            subject=subject,
        )
        return args, created["request_token"]

    args, _ = await approve()
    proof = await driver(lang, params, "step_redeem", **args)
    require(
        proof.get("sub") == subject and proof.get("action") == ACTION,
        f"{lang}: verified proof",
    )
    replay = await driver(lang, params, "step_redeem", **args)
    require(replay.get("error") == "step_up_replay", f"{lang}: replay outcome")
    refused = await driver(lang, params, "step_create", **(common | {"action": "disabled.action"}))
    require(refused.get("error") == "step_up_policy", f"{lang}: denied step-up policy")
    # Age only our own guarded test row; no sleeps, changes to service clocks,
    # production keys or public test endpoint that bypasses authentication.
    from datetime import UTC, datetime, timedelta

    from app.core.security import hash_token
    from app.models.step_up import ExternalStepUpRequest
    from sqlalchemy import select

    expiring_args, handle = await approve()
    row = await db.scalar(
        select(ExternalStepUpRequest).where(
            ExternalStepUpRequest.request_token_hash == hash_token(handle)
        )
    )
    require(row is not None and row.proof_token_hash, "missing local proof fixture")
    row.proof_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    expired = await driver(lang, params, "step_redeem", **expiring_args)
    require(expired.get("error") == "step_up_expired", f"{lang}: proof expiry")


@pytest.fixture
def guarded_lifecycle_provider(pg_client, monkeypatch, caplog):
    # pg_client installs guarded production DB dependency, not an HTTP or crypto mock.
    caplog.set_level("WARNING", logger="httpx")
    return selected_lifecycle_provider(monkeypatch)


@pytest.mark.parametrize("language", ["python", "rust"])
@pytest.mark.parametrize("profile", ["public", "confidential"])
async def test_live_sdk_lifecycle(pg_session, guarded_lifecycle_provider, language, profile):
    user, audience, secret, password = await seed(pg_session, profile)
    async with (
        guarded_lifecycle_provider as (base, issuer),
        httpx.AsyncClient(base_url=base, follow_redirects=False, trust_env=False) as browser,
    ):
        params = dict(
            issuer=issuer,
            transport=base,
            audience=audience,
            redirect_uri=CALLBACK,
            frontend_url=base,
            secret=secret,
        )
        login = await browser.post(
            "/api/v1/auth/login", json={"username": user.username, "password": password}
        )
        require(login.status_code == 200, "synthetic user login")
        csrf = login.json()["csrf_token"]
        first = await authorize_exchange(browser, language, params)
        userinfo = await driver(language, params, "userinfo", access_token=first["access_token"])
        require(userinfo.get("sub") == str(user.id), "wrong UserInfo subject")
        rotated = await driver(language, params, "refresh", refresh_token=first["refresh_token"])
        require(
            rotated.get("refresh_token") and rotated["refresh_token"] != first["refresh_token"],
            "rotation",
        )
        for token in [first["refresh_token"], rotated["refresh_token"]]:
            rejected = await driver(language, params, "refresh", refresh_token=token)
            require(
                rejected.get("error") == "protocol",
                f"{language}: stale/revoked refresh result",
            )
        fresh = await authorize_exchange(browser, language, params)
        revoked = await driver(language, params, "revoke", token=fresh["refresh_token"])
        require(revoked == {}, f"{language}: revoke")
        refused = await driver(language, params, "refresh", refresh_token=fresh["refresh_token"])
        require(refused.get("error") == "protocol", f"{language}: revoked refresh")
        if profile == "confidential":
            await step_up(
                StepUpSession(browser, str(user.id), password, csrf), language, params, pg_session
            )
        logout = await driver(
            language,
            params,
            "logout",
            id_token=fresh["id_token"],
            post_logout_redirect_uri=CALLBACK,
        )
        url = urlsplit(logout.get("url", ""))
        require(url.path == "/oauth/logout", "invalid logout URL")
        r = await browser.get(url.path + "?" + url.query)
        require(r.status_code == 302, f"{language}: logout")
        require(
            (await browser.get("/api/v1/auth/me")).status_code == 401,
            "browser session remained active",
        )


@dataclass(frozen=True, slots=True)
class RotationVerifier:
    """Reuse a single loopback client and private vector directory across rotation phases."""

    http: httpx.AsyncClient = field(repr=False)
    directory: Path
    language: str

    async def verify(self, name, items):
        import time

        jwks = (await self.http.get("/.well-known/jwks.json")).json()
        bundle = {
            "version": "1",
            "now": int(time.time()),
            "issuer": ISSUER,
            "audience": "contract-client",
            "jwks": jwks,
            "cases": [
                {"name": n, "kind": "access", "token": t, "bindings": {}, "expected": e}
                for n, t, e in items
            ],
        }
        path = self.directory / (name + ".json")
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(bundle, f)
            args = (
                [sys.executable, "packages/python-sdk/tests/run_contract_vectors.py"]
                if self.language == "python"
                else [
                    "cargo",
                    "run",
                    "--quiet",
                    "--locked",
                    "--manifest-path",
                    "packages/rust-sdk/Cargo.toml",
                    "--example",
                    "contract_vectors",
                    "--",
                ]
            )
            proc = await asyncio.to_thread(
                subprocess.run,
                [*args, str(path), str(self.http.base_url).rstrip("/")],
                cwd=ROOT,
                env=os.environ | {"PYTHONPATH": str(ROOT / "packages/python-sdk")},
                capture_output=True,
                timeout=300,
            )
            require(proc.returncode == 0, f"{self.language}/{name}: driver failed")
            response = json.loads(proc.stdout)
            require(
                response == {n: e for n, _, e in items},
                f"{self.language}/{name}: invalid normalized results",
            )
        finally:
            path.unlink(missing_ok=True)
        return {key["kid"] for key in jwks["keys"]}


def rotation_samples(monkeypatch, security):
    import time
    from types import SimpleNamespace

    claims = {
        "sub": "synthetic-rotation-user",
        "token_use": "access_token",
        "aud": "contract-client",
        "scope": "openid",
    }
    old = security.create_jwt(claims, 900)
    new_kid = security.rotate_active_signing_key("sdk-contract-next")
    new = security.create_jwt(claims, 900)
    wrong_aud = security.create_jwt(claims | {"aud": "other-rp"}, 900)
    with monkeypatch.context() as scoped:
        scoped.setattr(security.settings, "OIDC_ISSUER", "https://previous.example.test")
        wrong_iss = security.create_jwt(claims, 900)
    with monkeypatch.context() as scoped:
        past = time.time() - 1500
        scoped.setattr(security, "time", SimpleNamespace(time=lambda: past))
        expired = security.create_jwt(claims, 60)
    overlap = [
        ("rotation.old", old, "ok"),
        ("rotation.new", new, "ok"),
        ("rotation.other_rp", wrong_aud, "invalid_token"),
        ("rotation.other_issuer", wrong_iss, "invalid_token"),
        ("rotation.expired", expired, "token_expired"),
    ]
    after_retirement = [
        ("rotation.old", old, "invalid_token"),
        ("rotation.new", new, "ok"),
    ]
    return new_kid, overlap, after_retirement


@pytest.mark.parametrize("language", ["python", "rust"])
async def test_live_key_rotation(pg_client, monkeypatch, tmp_path, language):
    """Samples are minted by the real test issuer and verified through live HTTP JWKS."""
    from app.core import security

    old_kid = security.get_active_key_id()
    # Restrict all mutations to this test process and the scoped fixture (not deployed keys).
    monkeypatch.setattr(security, "_cached_private_key", security.get_rsa_private_key())
    monkeypatch.setattr(security, "_active_key_id", old_kid)
    monkeypatch.setattr(security, "_retired_public_keys", dict(security._retired_public_keys))
    async with (
        isolated_provider(monkeypatch) as base,
        httpx.AsyncClient(base_url=base, trust_env=False) as http,
    ):
        verifier = RotationVerifier(http, tmp_path, language)
        new_kid, overlap, after_retirement = rotation_samples(monkeypatch, security)
        keys = await verifier.verify("overlap", overlap)
        require(old_kid in keys and new_kid in keys, "JWKS overlap not exposed")
        security.retire_key(old_kid)
        keys = await verifier.verify("after_retirement", after_retirement)
        require(old_kid not in keys and new_kid in keys, "JWKS retirement not exposed")
