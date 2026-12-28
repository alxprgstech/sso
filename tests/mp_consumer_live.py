"""Explicit pinned MP consumer contract; requires MP_CONSUMER_ROOT and guarded PG."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pyotp
import pytest
from app.models.session import Session
from sqlalchemy import select

from tests.integration.test_external_step_up_pg import create_rp, seed_totp, verify_factor
from tests.sdk_contract_live import ISSUER, isolated_provider, require, seed

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
CALLBACK = "https://mp.example.test/api/v1/members/deletion/callback"


async def consumer(op, *, service=False, **params):
    name = "mp_service_driver.py" if service else "mp_consumer_driver.py"
    proc = await asyncio.create_subprocess_exec(
        os.environ["MP_CONSUMER_PYTHON"] if service else sys.executable,
        "-I",
        str(Path(__file__).with_name(name)),
        os.environ["MP_CONSUMER_ROOT"],
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")},
    )
    try:
        output, _ = await asyncio.wait_for(
            proc.communicate(json.dumps({"op": op, **params}).encode()), timeout=45
        )
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    require(proc.returncode == 0, f"MP consumer {op} failed; credential output withheld")
    result = json.loads(output)
    if "driver_failure" in result:
        require(False, f"MP consumer {op}: {result['driver_failure']}")
    return result


@asynccontextmanager
async def live_provider(pg_session, monkeypatch, caplog):
    caplog.set_level("WARNING", logger="httpx")
    secret = secrets.token_urlsafe(32)
    rp = await create_rp(
        pg_session,
        secret=secret,
        name="MP synthetic acceptance",
        action="members.delete",
        assurance="reauth_password_mfa",
        redirect_uri=CALLBACK,
    )
    async with (
        isolated_provider(monkeypatch) as base,
        httpx.AsyncClient(base_url=base, trust_env=False, follow_redirects=False) as browser,
    ):
        user, _, _, password = await seed(pg_session, "public")
        logged_in = await browser.post(
            "/api/v1/auth/login", json={"username": user.username, "password": password}
        )
        require(logged_in.status_code == 200, "synthetic member login failed")
        headers = {"X-CSRF-Token": logged_in.json()["csrf_token"]}
        session = await pg_session.scalar(select(Session).where(Session.user_id == user.id))
        require(session is not None, "synthetic user session missing")
        totp = await seed_totp(pg_session, user, session)
        settings = dict(
            subject=str(user.id),
            client=rp.client_id,
            secret=secret,
            issuer=ISSUER,
            base=base,
            callback=CALLBACK,
            intent={"tenant": "mp-ryazanskiy", "action": "members.delete", "target": "synthetic"},
        )
        yield settings, (browser, headers, password, totp)


async def hosted(flow, token, *, approve):
    browser, headers, password, totp = flow
    if approve:
        first = await verify_factor(
            browser, token, headers, "password_totp", "password", password=password
        )
        require(
            first.status_code == 200 and not first.json()["completed"],
            "password alone authorized action",
        )
        value = pyotp.TOTP(totp).at(datetime.now(UTC) + timedelta(seconds=30))
        final = await verify_factor(browser, token, headers, "password_totp", "totp", code=value)
        require(final.status_code == 200 and final.json()["completed"], "hosted MFA failed")
    else:
        final = await browser.post(f"/api/v1/step-up/requests/{token}/deny", headers=headers)
        require(final.status_code == 200, "hosted denial failed")
    back = urlsplit(final.json()["redirect_to"])
    query = parse_qs(back.query)
    require(back._replace(query="").geturl() == CALLBACK, "incorrect registered callback")
    require(
        set(query) == {"code" if approve else "error", "state", "iss"}, "unexpected callback fields"
    )
    require(
        all(len(items) == 1 for items in query.values()) and query["iss"] == [ISSUER],
        "callback binding",
    )
    if not approve:
        require(query["error"] == ["access_denied"], "unexpected cancellation result")
    return {k: v[0] for k, v in query.items()}


async def test_live_mp_member_deletion_consumer(pg_session, pg_client, monkeypatch, caplog):
    """Pinned SDK+actual MP policy; no MP database or production user touched."""
    async with live_provider(pg_session, monkeypatch, caplog) as (settings, flow):
        denied = await consumer("start", **settings)
        query = await hosted(flow, denied["request_token"], approve=False)
        require(query["state"] == denied["state"], "denial lost state")
        started = await consumer("start", **settings)
        query = await hosted(flow, started["request_token"], approve=True)
        require(query["state"] == started["state"], "callback lost state")
        args = dict(**settings, request=started, code=query["code"], state=query["state"])
        verified = await consumer("redeem", **args)
        require(
            verified == {"result": "verified", "amr": ["pwd", "otp"], "acr": "reauth_password_mfa"},
            "MP rejected expected proof",
        )
        require(
            (await consumer("redeem", **args)) == {"result": "already_redeemed"},
            "proof replay accepted",
        )
