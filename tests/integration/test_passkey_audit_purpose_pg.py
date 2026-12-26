"""Real PostgreSQL + WebAuthn: Passkey audit events describe the actual purpose."""

from __future__ import annotations

import json

import pytest
from app.config import Settings
from app.core.exceptions import AuthenticationException
from app.core.security import hash_password
from app.models.audit import AuditEvent
from app.models.user import PasswordCredential, User
from app.services.mfa_service import (
    PURPOSE_EVENTS,
    PasskeyAuthentication,
    PasskeyRegistration,
    WebAuthnContext,
    WebAuthnService,
    passkey_event_type,
)
from sqlalchemy import select

from tests.helpers.privacy import record_test_consent
from tests.helpers.webauthn_authenticator import AssertionProfile, Authenticator

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
PASSWORD = "PasskeyAuditSynthetic2026!"  # pragma: allowlist secret -- synthetic test fixture


@pytest.fixture
def passkey_cfg() -> Settings:
    return Settings(
        _env_file=None,
        ENVIRONMENT="testing",
        FEATURE_PASSKEY_ENABLED=True,
        WEBAUTHN_RP_ID="localhost",
        WEBAUTHN_RP_NAME="ALXPRGS SSO test",
        WEBAUTHN_ORIGIN="http://localhost:5173",
    )


async def _registered_user(db, cfg: Settings) -> tuple[User, Authenticator]:
    user = User(
        username="passkey_audit_user",
        email="passkey-audit@example.test",
        email_verified=True,
        is_active=True,
    )
    user.password_credential = PasswordCredential(password_hash=hash_password(PASSWORD))
    db.add(user)
    await record_test_consent(db, user)
    await db.refresh(user)
    authenticator = Authenticator()
    context = WebAuthnContext(settings=cfg)
    options = await WebAuthnService.get_registration_options(db, user, context=context)
    registered = await WebAuthnService.verify_registration(
        db,
        user,
        PasskeyRegistration(
            authenticator.registration(options, cfg.WEBAUTHN_ORIGIN), name="Audit key"
        ),
        context=context,
    )
    assert registered
    return user, authenticator


async def _new_events(db, known_ids: set) -> list[AuditEvent]:
    await db.commit()
    rows = (
        await db.execute(
            select(AuditEvent)
            .where(AuditEvent.id.not_in(known_ids))
            .order_by(AuditEvent.created_at.asc())
            .execution_options(populate_existing=True)
        )
    ).scalars()
    return list(rows)


async def test_passkey_purpose_audit_event_mapping_pg(pg_session, passkey_cfg):
    user, authenticator = await _registered_user(pg_session, passkey_cfg)
    expected = {
        "authentication": "passkey_login_success",
        "session_elevation": "session_mfa_elevated",
        "security_reauth": "passkey_reauth_verified",
        "external_step_up": "external_step_up_passkey_verified",
        "deletion_request": "deletion_factor_verified",
        "deletion_cancel": "deletion_factor_verified",
        "unexpected_purpose": "passkey_factor_verified",
    }
    assert set(PURPOSE_EVENTS.values()) <= {
        "passkey_login_success",
        "session_mfa_elevated",
        "passkey_reauth_verified",
        "external_step_up_passkey_verified",
        "deletion_factor_verified",
    }
    for purpose, event_type in expected.items():
        assert passkey_event_type(purpose) == event_type
        known_ids = set((await pg_session.execute(select(AuditEvent.id))).scalars().all())
        options = await WebAuthnService.get_authentication_options(
            pg_session,
            user,
            operation=PasskeyAuthentication(
                trust=WebAuthnContext(settings=passkey_cfg),
                purpose=purpose,
                commit=True,
            ),
        )
        credential = authenticator.assertion(options, passkey_cfg.WEBAUTHN_ORIGIN)
        verified = await WebAuthnService.verify_authentication(
            pg_session,
            user,
            credential,
            operation=PasskeyAuthentication(
                trust=WebAuthnContext(settings=passkey_cfg),
                purpose=purpose,
                commit=True,
            ),
        )
        assert verified is True
        events = await _new_events(pg_session, known_ids)
        assert len(events) == 1, [event.event_type for event in events]
        event = events[0]
        assert event.event_type == event_type
        assert event.user_id == user.id
        if purpose == "session_elevation":
            assert event.details == {"method": "passkey"}
        else:
            assert event.details == {}
        serialized = json.dumps(event.details)
        assert authenticator.id not in serialized
        assert "signature" not in serialized and "credential" not in serialized


async def test_failed_passkey_assertion_emits_no_success_event_pg(pg_session, passkey_cfg):
    user, authenticator = await _registered_user(pg_session, passkey_cfg)
    known_ids = set((await pg_session.execute(select(AuditEvent.id))).scalars().all())
    options = await WebAuthnService.get_authentication_options(
        pg_session,
        user,
        operation=PasskeyAuthentication(
            trust=WebAuthnContext(settings=passkey_cfg),
            purpose="authentication",
            commit=True,
        ),
    )
    invalid = authenticator.assertion(
        options,
        passkey_cfg.WEBAUTHN_ORIGIN,
        AssertionProfile(signature_valid=False),
    )
    with pytest.raises(AuthenticationException):
        await WebAuthnService.verify_authentication(
            pg_session,
            user,
            invalid,
            operation=PasskeyAuthentication(
                trust=WebAuthnContext(settings=passkey_cfg),
                purpose="authentication",
                commit=True,
            ),
        )
    await pg_session.rollback()
    events = await _new_events(pg_session, known_ids)
    assert events == []
