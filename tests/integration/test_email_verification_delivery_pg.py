"""Email-verification delivery failures: honest API, audit and token lifecycle."""

from __future__ import annotations

import re
import uuid

import httpx
import pytest
from app.core.security import hash_password
from app.models.mfa import EmailVerificationToken
from app.models.user import PasswordCredential, User
from app.services import mfa_service
from app.services.ses_email import SESEmailDeliveryError
from sqlalchemy import func, select, text

from tests.helpers.privacy import record_test_consent

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
PASSWORD = "SyntheticEmailDelivery2026!"  # pragma: allowlist secret -- synthetic fixture
NEUTRAL_MESSAGE = "Если указанный адрес зарегистрирован в системе, проверьте почту."


async def add_verified_user(db, username: str, email: str) -> User:
    user = User(username=username, email=email, email_verified=True, is_active=True)
    user.password_credential = PasswordCredential(password_hash=hash_password(PASSWORD))
    db.add(user)
    await db.flush()
    await record_test_consent(db, user)
    return user


async def add_unverified_user(db, username: str, email: str) -> User:
    user = User(username=username, email=email, email_verified=False, is_active=True)
    db.add(user)
    await db.commit()
    return user


async def login_headers(client: httpx.AsyncClient, username: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login", json={"username": username, "password": PASSWORD}
    )
    assert response.status_code == 200, response.json()
    return {"X-CSRF-Token": response.json()["csrf_token"]}


async def token_count(db, user_id: uuid.UUID) -> int:
    return int(
        await db.scalar(
            select(func.count(EmailVerificationToken.id)).where(
                EmailVerificationToken.user_id == user_id
            )
        )
        or 0
    )


async def audit_count(db, event_type: str, user_id: uuid.UUID | None = None) -> int:
    if user_id is None:
        value = await db.scalar(
            text("SELECT count(*) FROM audit_events WHERE event_type = :event_type"),
            {"event_type": event_type},
        )
    else:
        value = await db.scalar(
            text(
                "SELECT count(*) FROM audit_events "
                "WHERE event_type = :event_type AND user_id = :user_id"
            ),
            {"event_type": event_type, "user_id": user_id},
        )
    return int(value or 0)


def token_from_message(message) -> str:
    body = message.get_body(preferencelist=("plain",)).get_content()
    match = re.search(r"[?&]token=([A-Za-z0-9_-]+)", body)
    assert match is not None
    return match.group(1)


class DeliveryFixture:
    """One deterministic delivery endpoint, with explicit failure transitions."""

    def __init__(self, monkeypatch, failure=None):
        self.failure = failure
        self.messages = []
        monkeypatch.setattr(mfa_service, "deliver_message", self.deliver)

    async def deliver(self, message, settings):
        if self.failure:
            raise SESEmailDeliveryError(self.failure)
        self.messages.append(message)


async def assert_delivery_counts(db, user_id, *, tokens, requested, failed):
    assert await token_count(db, user_id) == tokens
    assert await audit_count(db, "email_verification_requested", user_id) == requested
    assert await audit_count(db, "email_delivery_failed", user_id) == failed


async def test_authenticated_failure_returns_503_without_success_audit_or_token(
    pg_session, pg_client: httpx.AsyncClient, monkeypatch
):
    user = await add_verified_user(pg_session, "delivery_ad_1", "delivery_ad_1@example.test")
    headers = await login_headers(pg_client, user.username)

    DeliveryFixture(monkeypatch, "temporary_unavailable")
    response = await pg_client.post("/api/v1/mfa/email/request", headers=headers, json={})
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["error"] == "email_delivery_failed"
    assert "temporary_unavailable" not in response.text
    assert "отправлено" not in response.text.lower()
    await assert_delivery_counts(pg_session, user.id, tokens=0, requested=0, failed=1)
    details = (
        await pg_session.execute(
            text(
                "SELECT details FROM audit_events "
                "WHERE event_type = 'email_delivery_failed' AND user_id = :uid"
            ),
            {"uid": user.id},
        )
    ).scalar_one()
    assert details["reason"] == "temporary_unavailable"


async def test_failed_resend_preserves_only_previous_valid_token(
    pg_session, pg_client: httpx.AsyncClient, monkeypatch
):
    user = await add_verified_user(pg_session, "delivery_ad_2", "delivery_ad_2@example.test")
    headers = await login_headers(pg_client, user.username)
    delivery = DeliveryFixture(monkeypatch, "temporary_unavailable")

    first = await pg_client.post("/api/v1/mfa/email/request", headers=headers, json={})
    assert first.status_code == 503
    assert await token_count(pg_session, user.id) == 0

    delivery.failure = None
    delivered = await pg_client.post("/api/v1/mfa/email/request", headers=headers, json={})
    assert delivered.status_code == 200, delivered.json()
    assert "отправлено" in delivered.json()["message"]
    assert await token_count(pg_session, user.id) == 1
    old_token = token_from_message(delivery.messages[-1])

    delivery.failure = "temporary_unavailable"
    failed_resend = await pg_client.post("/api/v1/mfa/email/request", headers=headers, json={})
    assert failed_resend.status_code == 503
    await assert_delivery_counts(pg_session, user.id, tokens=1, requested=1, failed=2)

    confirmed = await pg_client.post("/api/v1/mfa/email/confirm", json={"token": old_token})
    assert confirmed.status_code == 200, confirmed.json()


async def test_public_failure_is_indistinguishable_from_unknown_address(
    pg_session, pg_client: httpx.AsyncClient, monkeypatch
):
    user = await add_unverified_user(pg_session, "public_failure", "public_failure@example.test")

    DeliveryFixture(monkeypatch, "access_denied")
    existing = await pg_client.post("/api/v1/mfa/email/request", json={"email": user.email})
    unknown = await pg_client.post(
        "/api/v1/mfa/email/request", json={"email": "unknown_public@example.test"}
    )
    assert existing.status_code == unknown.status_code == 200
    assert existing.json() == unknown.json()
    assert existing.json()["message"] == NEUTRAL_MESSAGE
    assert "отправлено" not in existing.json()["message"]
    await assert_delivery_counts(pg_session, user.id, tokens=0, requested=0, failed=1)


async def test_public_success_uses_same_neutral_message_as_unknown(
    pg_session, pg_client: httpx.AsyncClient, monkeypatch
):
    user = await add_unverified_user(pg_session, "public_success", "public_success@example.test")
    delivery = DeliveryFixture(monkeypatch)
    existing = await pg_client.post("/api/v1/mfa/email/request", json={"email": user.email})
    unknown = await pg_client.post(
        "/api/v1/mfa/email/request", json={"email": "unknown_public_ok@example.test"}
    )
    assert existing.status_code == unknown.status_code == 200
    assert existing.json() == unknown.json()
    assert existing.json()["message"] == NEUTRAL_MESSAGE
    assert len(delivery.messages) == 1
    await assert_delivery_counts(pg_session, user.id, tokens=1, requested=1, failed=0)


async def test_public_request_for_inactive_unverified_account_is_neutral(
    pg_session, pg_client: httpx.AsyncClient, monkeypatch
):
    user = await add_unverified_user(pg_session, "inactive_mail", "inactive_mail@example.test")
    user.is_active = False
    await pg_session.commit()
    delivery = DeliveryFixture(monkeypatch)
    inactive = await pg_client.post("/api/v1/mfa/email/request", json={"email": user.email})
    missing = await pg_client.post(
        "/api/v1/mfa/email/request", json={"email": "missing@example.test"}
    )
    assert inactive.status_code == missing.status_code == 200
    assert inactive.json() == missing.json() == {"status": "ok", "message": NEUTRAL_MESSAGE}
    assert not delivery.messages
    assert await token_count(pg_session, user.id) == 0
