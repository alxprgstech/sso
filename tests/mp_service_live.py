"""Explicit two-Postgres integration. Both databases must be disposable, never production."""

import secrets

import pytest

from tests.mp_consumer_live import consumer, hosted, live_provider
from tests.sdk_contract_live import require

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]


async def test_ssoplus_mp_member_lifecycle(pg_session, pg_client, monkeypatch, caplog):
    async with live_provider(pg_session, monkeypatch, caplog) as (settings, flow):
        settings.update(handle=secrets.token_urlsafe(25), sealkey=secrets.token_urlsafe(54))
        settings.update(await consumer("seed", service=True, **settings))

        async def run(op, **extra):
            return await consumer(op, service=True, **settings, **extra)

        started = await run("start")
        cancel = await hosted(flow, started["token"], approve=False)
        denied = await run("callback", grant=started["grant"], query=cancel)
        require(
            denied
            == {"http": 303, "status": "failed", "target_exists": True, "code": "access_denied"},
            "MP cancellation did not consume pending grant and preserve target",
        )
        started = await run("start")
        query = await hosted(flow, started["token"], approve=True)
        args = dict(grant=started["grant"], query=query)
        verified = await run("callback", **args)
        require(
            verified == {"http": 303, "status": "verified", "target_exists": True, "code": ""},
            "callback must verify grant without deleting target",
        )
        again = await run("callback", **args)
        require(
            again["status"] == "verified" and again["code"] == "step_up_callback_invalid",
            "MP accepted replayed callback",
        )
        outcome = await run("finish", grant=started["grant"])
        require(
            outcome == {"status": "consumed", "absent": True, "audit": True},
            "final deletion and audit",
        )
