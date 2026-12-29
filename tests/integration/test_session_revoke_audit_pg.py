"""Real PostgreSQL: success audit only for sessions actually revoked."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import pytest
from app.config import get_settings
from app.core.security import hash_password
from app.models.audit import AuditEvent
from app.models.session import Session
from app.models.user import PasswordCredential, User
from app.services.auth_service import AuthService, SessionRequest
from sqlalchemy import select

from tests.helpers.privacy import record_test_consent
from tests.helpers.reauthentication import (
    MutationRequest,
    RequestAuthorization,
    authorized_request,
)

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
PASSWORD = "SessionAuditSynthetic2026!"  # pragma: allowlist secret -- synthetic test fixture


async def _user(db, username: str) -> User:
    user = User(
        username=username,
        email=f"{username}@example.test",
        email_verified=True,
        is_active=True,
    )
    user.password_credential = PasswordCredential(password_hash=hash_password(PASSWORD))
    db.add(user)
    await record_test_consent(db, user)
    await db.refresh(user)
    return user


async def _events(db, event_type: str | None = None) -> list[AuditEvent]:
    await db.rollback()
    stmt = select(AuditEvent).order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
    if event_type is not None:
        stmt = stmt.where(AuditEvent.event_type == event_type)
    return list((await db.execute(stmt.execution_options(populate_existing=True))).scalars().all())


async def test_session_revoke_audit_records_only_actual_deletions_pg(pg_session, pg_client):
    user = await _user(pg_session, "revoke_audit_user")
    foreign_user = await _user(pg_session, "revoke_audit_foreign")
    user_id, foreign_user_id = user.id, foreign_user.id
    login = await pg_client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": PASSWORD}
    )
    assert login.status_code == 200, login.json()
    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    await pg_session.rollback()
    current_session = await pg_session.scalar(
        select(Session).where(Session.user_id == user_id).execution_options(populate_existing=True)
    )
    assert current_session is not None
    current_session_id = current_session.id
    _, foreign_session, _ = await AuthService.create_user_session(
        db=pg_session,
        request=SessionRequest(foreign_user_id, None, None),
        settings=get_settings(),
    )
    foreign_id = foreign_session.id

    identity = SessionAuditIdentity(user_id, foreign_id, current_session_id)
    await verify_missing_and_foreign_session(pg_session, pg_client, headers, identity)
    await verify_single_revocation(pg_session, pg_client, headers, user_id)
    await verify_bulk_revocation(pg_session, pg_client, headers, identity)
    await verify_logout_revocation(pg_session, pg_client, headers)


@dataclass(frozen=True)
class SessionAuditIdentity:
    user_id: uuid.UUID
    foreign_id: uuid.UUID
    current_session_id: uuid.UUID


async def verify_missing_and_foreign_session(pg_session, pg_client, headers, identity):
    user_id, foreign_id, current_session_id = (
        identity.user_id,
        identity.foreign_id,
        identity.current_session_id,
    )
    missing_id = uuid.uuid4()
    missing = await authorized_request(
        pg_client,
        MutationRequest("DELETE", f"/api/v1/auth/sessions/{missing_id}"),
        RequestAuthorization(PASSWORD, headers),
    )
    assert missing.status_code == 200
    assert missing.json()["status"] == "not_found"
    foreign = await authorized_request(
        pg_client,
        MutationRequest("DELETE", f"/api/v1/auth/sessions/{foreign_id}"),
        RequestAuthorization(PASSWORD, headers),
    )
    assert foreign.status_code == 200
    assert foreign.json()["status"] == "not_found"
    assert not await _events(pg_session, "session_revoked")
    misses = await _events(pg_session, "session_revoke_miss")
    assert len(misses) == 2
    assert all(event.user_id == user_id for event in misses)
    assert all(event.details["revoked_count"] == 0 for event in misses)
    assert all(set(event.details) <= {"revoked_count", "request_id"} for event in misses)
    serialized = json.dumps([event.details for event in misses])
    assert str(missing_id) not in serialized and str(foreign_id) not in serialized
    await pg_session.rollback()
    assert await pg_session.get(Session, foreign_id) is not None
    assert await pg_session.get(Session, current_session_id) is not None


async def verify_single_revocation(pg_session, pg_client, headers, user_id):
    _, second, _ = await AuthService.create_user_session(
        db=pg_session,
        request=SessionRequest(user_id, None, None),
        settings=get_settings(),
    )
    second_id = second.id
    revoked = await authorized_request(
        pg_client,
        MutationRequest("DELETE", f"/api/v1/auth/sessions/{second_id}"),
        RequestAuthorization(PASSWORD, headers),
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "ok"
    success = await _events(pg_session, "session_revoked")
    assert len(success) == 1
    assert success[0].user_id == user_id
    assert success[0].details["revoked_count"] == 1
    assert set(success[0].details) <= {"revoked_count", "request_id"}
    await pg_session.rollback()
    assert await pg_session.get(Session, second_id) is None


async def verify_bulk_revocation(pg_session, pg_client, headers, identity: SessionAuditIdentity):
    user_id, current_session_id = identity.user_id, identity.current_session_id
    nobody = await authorized_request(
        pg_client,
        MutationRequest("DELETE", "/api/v1/auth/sessions"),
        RequestAuthorization(PASSWORD, headers),
    )
    assert nobody.status_code == 200, nobody.json()
    assert nobody.json()["revoked_count"] == 0
    assert not await _events(pg_session, "sessions_revoked")
    misses_all = await _events(pg_session, "sessions_revoke_miss")
    assert len(misses_all) == 1
    assert misses_all[0].details["revoked_count"] == 0

    _, third, _ = await AuthService.create_user_session(
        db=pg_session,
        request=SessionRequest(user_id, None, None),
        settings=get_settings(),
    )
    third_id = third.id
    others = await authorized_request(
        pg_client,
        MutationRequest("DELETE", "/api/v1/auth/sessions"),
        RequestAuthorization(PASSWORD, headers),
    )
    assert others.status_code == 200, others.json()
    assert others.json()["revoked_count"] == 1
    all_success = await _events(pg_session, "sessions_revoked")
    assert len(all_success) == 1
    assert all_success[0].details["revoked_count"] == 1
    await pg_session.rollback()
    assert await pg_session.get(Session, third_id) is None
    assert await pg_session.get(Session, current_session_id) is not None


async def verify_logout_revocation(pg_session, pg_client, headers):
    logout = await pg_client.post("/api/v1/auth/logout", headers=headers)
    assert logout.status_code == 200, logout.json()
    logout_events = await _events(pg_session, "logout")
    assert len(logout_events) == 1
    success = await _events(pg_session, "session_revoked")
    assert len(success) == 2
