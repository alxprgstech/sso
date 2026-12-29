"""Real PostgreSQL regressions for canonical email identity and privacy paths."""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from app.cli.bootstrap_admin import execute_bootstrap
from app.config import get_settings
from app.core.exceptions import AuthorizationException
from app.core.security import hash_password
from app.models.audit import AuditEvent
from app.models.mfa import EmailVerificationToken
from app.models.registration import PendingRegistration
from app.models.user import PasswordCredential, User
from app.services import mfa_service
from app.services.admin_service import AdminService
from app.services.mfa_service import EmailVerificationService, sent_emails_sink
from app.services.privacy_service import erase_subject
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from tests.helpers.privacy import record_test_consent

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
PASSWORD = "SyntheticCanonical2026!"  # pragma: allowlist secret -- synthetic fixture


def email_of_length(length: int, *, mixed_case: bool = False) -> str:
    domain = "@example.test"
    value = "a" * (length - len(domain)) + domain
    assert len(value) == length
    return value.upper() if mixed_case else value


async def add_user(db, username: str, email: str, *, verified: bool = True) -> User:
    user = User(
        username=username,
        email=email,
        email_verified=verified,
        is_active=True,
        is_superuser=False,
    )
    user.password_credential = PasswordCredential(password_hash=hash_password(PASSWORD))
    db.add(user)
    await db.flush()
    await record_test_consent(db, user)
    return user


async def login(pg_client, identifier: str):
    return await pg_client.post(
        "/api/v1/auth/login", json={"username": identifier, "password": PASSWORD}
    )


async def test_login_by_email_is_case_insensitive_but_username_stays_case_sensitive(
    pg_session, pg_client
):
    long_email = email_of_length(255)
    user = await add_user(pg_session, "CaseSensitiveUser", long_email)
    await add_user(pg_session, "OtherUser", "other@example.test")
    await pg_session.commit()

    for identifier in (
        long_email,
        long_email.upper(),
        "  " + long_email.title() + "  ",
    ):
        response = await login(pg_client, identifier)
        assert response.status_code == 200, response.text
        assert response.json()["user"]["id"] == str(user.id)
        assert response.json()["user"]["email"] == long_email
        pg_client.cookies.clear()

    assert (await login(pg_client, "casesensitiveuser")).status_code == 401
    assert (await login(pg_client, "CaseSensitiveUser")).status_code == 200


async def test_long_email_login_accepts_255_and_rejects_256(pg_client):
    too_long = email_of_length(256)
    response = await pg_client.post(
        "/api/v1/auth/login", json={"username": too_long, "password": PASSWORD}
    )
    assert response.status_code == 422
    assert "detail" in response.json()


async def test_admin_create_and_update_enforce_canonical_email_uniqueness(pg_session):
    admin = User(
        username="admin_case",
        email="admin-case@example.test",
        is_superuser=True,
        email_verified=True,
    )
    pg_session.add(admin)
    await pg_session.flush()
    admin_id = admin.id

    first = await AdminService.create_user(
        pg_session,
        username="FirstUser",
        email="First@Example.Test",
        password=PASSWORD,
        roles=["user"],
        admin_user_id=admin_id,
    )
    assert first.email == "first@example.test"
    await pg_session.commit()

    with pytest.raises(AuthorizationException):
        await AdminService.create_user(
            pg_session,
            username="SecondUser",
            email="FIRST@example.test",
            password=PASSWORD,
            roles=["user"],
            admin_user_id=admin_id,
        )
    await pg_session.rollback()

    with pytest.raises(IntegrityError):
        pg_session.add(
            User(
                username="DirectDuplicate",
                email="first@EXAMPLE.test",
                is_active=True,
                email_verified=True,
            )
        )
        await pg_session.flush()
    await pg_session.rollback()

    second = await AdminService.create_user(
        pg_session,
        username="SecondUser",
        email="Second@Example.Test",
        password=PASSWORD,
        roles=["user"],
        admin_user_id=admin_id,
    )
    second_id = second.id
    await pg_session.commit()
    with pytest.raises(AuthorizationException):
        await AdminService.update_user(
            pg_session,
            second_id,
            admin,
            email="FIRST@example.test",
        )
    await pg_session.rollback()
    second = await pg_session.get(User, second_id)
    admin = await pg_session.get(User, admin_id)
    assert second is not None and admin is not None
    updated = await AdminService.update_user(
        pg_session, second_id, admin, email="New.Address@Example.Test"
    )
    assert updated.email == "new.address@example.test"


async def test_admin_create_reports_conflict_for_username_and_email_from_distinct_users(pg_session):
    first = User(username="CrossMatchOne", email="first-cross@example.test")
    second = User(username="CrossMatchTwo", email="second-cross@example.test")
    pg_session.add_all([first, second])
    await pg_session.flush()
    view = select(User.id, User.username, User.email).order_by(User.id)
    before = (await pg_session.execute(view)).all()
    audit_count = await pg_session.scalar(select(func.count()).select_from(AuditEvent))
    password_count = await pg_session.scalar(select(func.count()).select_from(PasswordCredential))

    with pytest.raises(AuthorizationException) as caught:
        await AdminService.create_user(
            pg_session,
            username="CROSSMATCHONE",
            email="SECOND-CROSS@Example.Test",
            password=PASSWORD,
            roles=["user"],
        )
    assert caught.value.status_code == 403
    assert "уже существует" in caught.value.detail["detail"]
    assert (await pg_session.execute(view)).all() == before
    assert await pg_session.scalar(select(func.count()).select_from(AuditEvent)) == audit_count
    assert (
        await pg_session.scalar(select(func.count()).select_from(PasswordCredential))
        == password_count
    )


async def test_bootstrap_canonicalizes_email_and_detects_case_variant_collision(pg_session):
    await pg_session.execute(
        text(
            "UPDATE system_configuration SET bootstrap_completed=false, bootstrap_completed_at=NULL WHERE id=1"
        )
    )
    await pg_session.commit()

    code, message = await execute_bootstrap(
        pg_session,
        username="BootAdmin",
        email="Boot.Admin@Example.Test",
        password=PASSWORD,
        registration_mode="closed",
    )
    assert code == 0, message
    await pg_session.commit()
    admin = await pg_session.scalar(select(User).where(User.username == "BootAdmin"))
    assert admin is not None and admin.email == "boot.admin@example.test"

    await pg_session.execute(
        text("UPDATE users SET is_active=false, is_superuser=false WHERE username='BootAdmin'")
    )
    await pg_session.execute(
        text(
            "UPDATE system_configuration SET bootstrap_completed=false, bootstrap_completed_at=NULL WHERE id=1"
        )
    )
    pg_session.add(
        User(
            username="LegacyMixed",
            email="Legacy@Example.Test",
            is_active=True,
            email_verified=True,
        )
    )
    await pg_session.commit()
    code, message = await execute_bootstrap(
        pg_session,
        username="AnotherAdmin",
        email="LEGACY@example.test",
        password=PASSWORD,
        registration_mode="closed",
    )
    assert code == 1
    assert "уже существует" in message
    assert (
        await pg_session.scalar(select(func.count(User.id)).where(User.username == "AnotherAdmin"))
        == 0
    )


async def test_startup_and_email_verification_canonicalize_all_writes(pg_session, monkeypatch):
    user = await add_user(pg_session, "VerifyUser", "verify@example.test", verified=False)
    await pg_session.commit()
    sent_emails_sink.clear()
    cfg = copy.copy(get_settings())
    cfg.ENVIRONMENT = "testing"

    async def no_delivery(*args, **kwargs):
        return None

    monkeypatch.setattr(mfa_service, "deliver_message", no_delivery)
    await EmailVerificationService.send_verification(
        pg_session, user, "  Verify@Example.Test  ", cfg
    )
    token = await pg_session.scalar(
        select(EmailVerificationToken).where(EmailVerificationToken.user_id == user.id)
    )
    assert token is not None and token.email == "verify@example.test"
    assert sent_emails_sink[-1]["to"] == "verify@example.test"
    code = sent_emails_sink[-1]["code"]
    assert await EmailVerificationService.confirm_code(pg_session, "VERIFY@EXAMPLE.TEST", code, cfg)
    await pg_session.refresh(user)
    assert user.email == "verify@example.test" and user.email_verified


async def test_privacy_erasure_removes_canonical_email_variants(pg_session):
    user = await add_user(pg_session, "EraseUser", "erase@example.test")
    now = datetime.now(timezone.utc)
    pg_session.add(
        PendingRegistration(
            id=uuid.uuid4(),
            username="EraseUser",
            email="ERASE@Example.Test",
            password_hash="x",
            code_hash="",
            link_hash="",
            request_details={},
            expires_at=now + timedelta(hours=1),
        )
    )
    pg_session.add(
        AuditEvent(
            event_type="legacy_login_failed",
            details={"identifier": "Erase@Example.Test"},
        )
    )
    await pg_session.commit()
    audit_id = await pg_session.scalar(
        select(AuditEvent.id).where(AuditEvent.event_type == "legacy_login_failed")
    )
    await erase_subject(pg_session, user, now)
    await pg_session.commit()
    assert (
        await pg_session.scalar(
            select(func.count(PendingRegistration.id)).where(
                func.lower(PendingRegistration.email) == "erase@example.test"
            )
        )
        == 0
    )
    audit = await pg_session.get(AuditEvent, audit_id)
    assert audit is not None and audit.details == {}
