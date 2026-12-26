"""Real psycopg connection failure returns 503 and recovers without restarting the app."""

from __future__ import annotations

import os
import socket
from datetime import datetime, timedelta, timezone

import pytest
from app.api.deps import get_db
from app.core.security import generate_random_token, hash_token
from app.main import app
from app.models.session import Session
from app.models.user import User
from sqlalchemy import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from tests.helpers.privacy import record_test_consent

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]


async def test_real_async_connection_failure_returns_503_and_recovers_without_restart(
    pg_session, pg_client
):
    user = User(
        username="resilience_user",
        email="resilience@example.test",
        email_verified=True,
        is_active=True,
    )
    pg_session.add(user)
    await pg_session.flush()
    await record_test_consent(pg_session, user)
    now = datetime.now(timezone.utc)
    raw = generate_random_token(32)
    pg_session.add(
        Session(
            user_id=user.id,
            session_token_hash=hash_token(raw),
            expires_at=now + timedelta(hours=1),
            last_activity_at=now,
            purpose="full",
            security_revision=user.security_revision,
            auth_time=now,
            mfa_verified=False,
            amr="pwd",
        )
    )
    await pg_session.commit()
    pg_client.cookies.set("alx_session", raw, path="/")

    normal_session = await pg_client.get("/api/v1/auth/me")
    assert normal_session.status_code == 200

    test_url = make_url(os.environ["TEST_DATABASE_URL"])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    bad_url = test_url.set(host="127.0.0.1", port=closed_port)
    bad_engine = create_async_engine(
        bad_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 1},
    )
    bad_sessions = async_sessionmaker(
        bind=bad_engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )

    async def unavailable_db():
        async with bad_sessions() as session:
            yield session

    previous = app.dependency_overrides[get_db]
    app.dependency_overrides[get_db] = unavailable_db
    try:
        failed = await pg_client.get("/api/v1/auth/me")
        assert failed.status_code == 503
        assert failed.headers["content-type"].startswith("application/json")
        assert failed.headers["retry-after"] == "2"
        assert failed.json() == {
            "error": "service_unavailable",
            "detail": "Сервис временно недоступен. Повторите попытку позже.",
        }
        assert "postgresql" not in failed.text.lower()
        assert "select" not in failed.text.lower()
    finally:
        app.dependency_overrides[get_db] = previous
        await bad_engine.dispose()

    recovered = await pg_client.get("/api/v1/auth/me")
    assert recovered.status_code == 200
    assert recovered.json()["username"] == "resilience_user"
