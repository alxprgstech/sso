"""Real PostgreSQL: OIDC token issuance/rotation and audit commit atomically."""

from __future__ import annotations

import pytest
from app.core.security import hash_token
from app.models.audit import AuditEvent
from app.models.oidc import AuthorizationCode, RefreshToken
from app.services.audit_service import AuditService
from app.services.oidc_service import OIDCService
from sqlalchemy import func, select

from tests.integration.test_oidc_pg import make_pkce_pair
from tests.integration.test_security_revision_pg import seed

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]


def _fail_token_audit(monkeypatch):
    original = AuditService.log_event

    async def fail(db, event_type, *args, **kwargs):
        if event_type == "token_issued":
            raise RuntimeError("synthetic token_issued audit failure")
        return await original(db, event_type, *args, **kwargs)

    monkeypatch.setattr(AuditService, "log_event", fail)
    return original


async def _count(db, model, *conditions) -> int:
    await db.rollback()
    stmt = select(func.count()).select_from(model)
    for condition in conditions:
        stmt = stmt.where(condition)
    return int(await db.scalar(stmt) or 0)


async def _event_count(db, event_type: str) -> int:
    return await _count(db, AuditEvent, AuditEvent.event_type == event_type)


async def _refresh_rows(db) -> list[RefreshToken]:
    await db.rollback()
    return list(
        (
            await db.execute(
                select(RefreshToken)
                .execution_options(populate_existing=True)
                .order_by(RefreshToken.created_at.asc())
            )
        )
        .scalars()
        .all()
    )


async def test_refresh_rotation_audit_failure_rolls_back_and_retry_succeeds_pg(
    pg_session, pg_client, monkeypatch
):
    user, client = await seed(pg_session)
    client_id = client.client_id
    initial = await OIDCService._generate_tokens_for_user(
        pg_session, user, client, "openid profile email", expected_revision=0
    )
    old_hash = hash_token(initial.refresh_token)
    assert await _count(pg_session, RefreshToken) == 1
    assert await _event_count(pg_session, "token_issued") == 1

    with monkeypatch.context() as injected:
        _fail_token_audit(injected)
        with pytest.raises(RuntimeError):
            await pg_client.post(
                "/oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": initial.refresh_token,
                    "client_id": client_id,
                },
            )

    rows = await _refresh_rows(pg_session)
    assert len(rows) == 1
    assert rows[0].token_hash == old_hash
    assert rows[0].is_revoked is False
    assert await _event_count(pg_session, "token_issued") == 1
    assert await _event_count(pg_session, "refresh_token_replay_detected") == 0

    retried = await pg_client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": initial.refresh_token,
            "client_id": client_id,
        },
    )
    assert retried.status_code == 200, retried.text
    rotated = retried.json()["refresh_token"]
    assert rotated and rotated != initial.refresh_token
    rows = await _refresh_rows(pg_session)
    assert len(rows) == 2
    by_hash = {row.token_hash: row for row in rows}
    assert by_hash[old_hash].is_revoked is True
    assert by_hash[hash_token(rotated)].is_revoked is False
    assert await _event_count(pg_session, "token_issued") == 2

    replay = await pg_client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": initial.refresh_token,
            "client_id": client_id,
        },
    )
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    rows = await _refresh_rows(pg_session)
    assert len(rows) == 2
    assert all(row.is_revoked for row in rows)
    assert await _event_count(pg_session, "token_issued") == 2
    assert await _event_count(pg_session, "refresh_token_replay_detected") == 1


async def test_authorization_code_exchange_audit_failure_rolls_back_and_retry_succeeds_pg(
    pg_session, pg_client, monkeypatch
):
    user, client = await seed(pg_session)
    client_id = client.client_id
    redirect_uri = "http://localhost:9999/callback"
    verifier, challenge = make_pkce_pair()
    code = await OIDCService.create_authorization_code(
        pg_session, client, user, redirect_uri, challenge
    )
    assert await _count(pg_session, AuthorizationCode) == 1
    assert await _count(pg_session, RefreshToken) == 0

    token_form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": verifier,
    }
    with monkeypatch.context() as injected:
        _fail_token_audit(injected)
        with pytest.raises(RuntimeError):
            await pg_client.post("/oauth/token", data=token_form)

    await pg_session.rollback()
    auth_code = await pg_session.scalar(
        select(AuthorizationCode).execution_options(populate_existing=True)
    )
    assert auth_code is not None and auth_code.is_used is False
    assert await _count(pg_session, RefreshToken) == 0
    assert await _event_count(pg_session, "token_issued") == 0

    retried = await pg_client.post("/oauth/token", data=token_form)
    assert retried.status_code == 200, retried.text
    assert retried.json()["refresh_token"]
    await pg_session.rollback()
    auth_code = await pg_session.scalar(
        select(AuthorizationCode).execution_options(populate_existing=True)
    )
    assert auth_code is not None and auth_code.is_used is True
    assert await _count(pg_session, RefreshToken) == 1
    assert await _count(pg_session, RefreshToken, RefreshToken.is_revoked.is_(False)) == 1
    assert await _event_count(pg_session, "token_issued") == 1

    replay = await pg_client.post("/oauth/token", data=token_form)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    assert await _count(pg_session, RefreshToken) == 1
    assert await _event_count(pg_session, "token_issued") == 1
    assert await _event_count(pg_session, "auth_code_replay_detected") == 1
