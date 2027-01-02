import json
from datetime import datetime, timedelta, timezone

import pyotp
import pytest
from app.cli.bootstrap_admin import execute_bootstrap
from app.core.security import encrypt_totp_secret
from app.models.authentication import SecurityAuthorization
from app.models.mfa import TOTPCredential
from app.models.session import Session
from app.services.admin_service import AdminService
from app.services.mfa_service import RecoveryCodesService
from app.services.reauthentication_service import payload_digest
from sqlalchemy import func, select

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
TEMPORARY = "TemporarySyntheticPassword2026!"
PERMANENT = "PermanentSyntheticPassword2026!"


async def create(db):
    assert (
        await execute_bootstrap(
            db, "owner", "owner@example.test", "SyntheticOwnerPassword2026!", "closed"
        )
    )[0] == 0
    return await AdminService.create_user(
        db, "recovering_user", "recovering@example.test", TEMPORARY, roles=["user"]
    )


async def test_temporary_password_is_one_use_limited_then_forces_fresh_login(pg_session, pg_client):
    user = await create(pg_session)
    assert user.password_credential.requires_change
    login = await pg_client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": TEMPORARY}
    )
    assert login.status_code == 200
    assert login.json()["user"]["session_purpose"] == "password_change"
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert (await pg_client.get("/api/v1/auth/me")).status_code == 200
    assert (await pg_client.get("/api/v1/auth/sessions")).status_code == 401
    assert (await pg_client.get("/api/v1/admin/users")).status_code == 401
    repeated = await pg_client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": TEMPORARY}
    )
    assert repeated.status_code == 401
    path = "/api/v1/auth/change-password"
    payload = {"current_password": TEMPORARY, "new_password": PERMANENT}
    no_proof = await pg_client.post(path, headers=csrf, json=payload)
    assert no_proof.status_code == 401
    proof = await pg_client.post(
        "/api/v1/auth/reauthentication",
        headers=csrf,
        json={
            "action": f"POST {path}",
            "payload_hash": payload_digest(json.dumps(payload).encode()),
            "current_password": TEMPORARY,
        },
    )
    assert proof.status_code == 200 and not proof.json()["factor_required"]
    result = await pg_client.post(
        path, headers={**csrf, "X-Reauthentication": proof.json()["authorization"]}, json=payload
    )
    assert result.status_code == 200 and result.json()["requires_login"]
    assert (await pg_client.get("/api/v1/auth/me")).status_code == 401
    assert await pg_session.scalar(select(func.count()).select_from(Session)) == 0
    await pg_session.refresh(user)
    assert not user.password_credential.requires_change
    assert (
        await pg_client.post(
            "/api/v1/auth/login", json={"username": user.username, "password": TEMPORARY}
        )
    ).status_code == 401
    fresh = await pg_client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": PERMANENT}
    )
    assert fresh.status_code == 200 and fresh.json()["user"]["session_purpose"] == "full"


async def test_expired_temporary_password_never_creates_session(pg_session, pg_client):
    user = await create(pg_session)
    user.password_credential.temporary_expires_at = datetime.now(timezone.utc) - timedelta(
        seconds=1
    )
    await pg_session.commit()
    result = await pg_client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": TEMPORARY}
    )
    assert result.status_code == 401
    assert await pg_session.scalar(select(func.count()).select_from(Session)) == 0


async def test_forced_password_confirmation_keeps_mfa_and_rejects_invalid_approval(
    pg_session, pg_client
):
    user = await create(pg_session)
    # Synthetic fixture only; login and sensitive actions use the real HTTP
    # endpoints and real configured factor, not an injected session/proof.
    pg_session.add(
        TOTPCredential(
            user_id=user.id,
            encrypted_secret=encrypt_totp_secret(pyotp.random_base32()),
            is_confirmed=True,
            confirmed_at=datetime.now(timezone.utc),
        )
    )
    await pg_session.commit()
    user_id = user.id
    await pg_session.refresh(user)
    codes = await RecoveryCodesService.generate_codes(pg_session, user)
    login = await pg_client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": TEMPORARY}
    )
    assert login.status_code == 200 and login.json()["mfa_required"]
    first = await pg_client.post(
        "/api/v1/mfa/recovery-codes/verify",
        json={"mfa_token": login.json()["mfa_token"], "recovery_code": codes[0]},
    )
    assert first.status_code == 200
    first_profile = await pg_client.get("/api/v1/auth/me")
    assert first_profile.status_code == 200
    assert first_profile.json()["session_purpose"] == "password_change"
    csrf = {"X-CSRF-Token": first.json()["csrf_token"]}
    path = "/api/v1/auth/change-password"
    payload = {"current_password": TEMPORARY, "new_password": PERMANENT}

    async def start(password=TEMPORARY):
        return await pg_client.post(
            "/api/v1/auth/reauthentication",
            headers=csrf,
            json={
                "current_password": password,
                "action": f"POST {path}",
                "payload_hash": payload_digest(json.dumps(payload).encode()),
            },
        )

    assert (await start("wrong-synthetic-current")).status_code == 401
    proof = await start()
    assert proof.status_code == 200 and proof.json()["factor_required"]
    assert (
        await pg_client.post(
            path,
            headers={**csrf, "X-Reauthentication": proof.json()["authorization"]},
            json=payload,
        )
    ).status_code == 401
    refused = await pg_client.post(
        "/api/v1/auth/reauthentication/factor",
        headers=csrf,
        json={
            "authorization": proof.json()["authorization"],
            "method": "recovery_code",
            "code": codes[0],
        },
    )
    assert refused.status_code == 401
    # Expiry is reproduced on the isolated PostgreSQL fixture without waiting
    # five minutes or altering the server's clock.
    row = await pg_session.scalar(
        select(SecurityAuthorization).where(SecurityAuthorization.user_id == user_id)
    )
    assert row is not None
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await pg_session.commit()
    expired = await pg_client.post(
        "/api/v1/auth/reauthentication/factor",
        headers=csrf,
        json={
            "authorization": proof.json()["authorization"],
            "method": "recovery_code",
            "code": codes[1],
        },
    )
    assert expired.status_code == 401

    proof = await start()
    assert proof.status_code == 200 and proof.json()["factor_required"]
    confirmed = await pg_client.post(
        "/api/v1/auth/reauthentication/factor",
        headers=csrf,
        json={
            "authorization": proof.json()["authorization"],
            "method": "recovery_code",
            "code": codes[1],
        },
    )
    assert confirmed.status_code == 200 and not confirmed.json()["factor_required"]
    headers = {**csrf, "X-Reauthentication": confirmed.json()["authorization"]}
    assert (await pg_client.post(path, headers=headers, json=payload)).status_code == 200
    assert (await pg_client.post(path, headers=headers, json=payload)).status_code == 401
    assert (await pg_client.get("/api/v1/auth/me")).status_code == 401
    fresh = await pg_client.post(
        "/api/v1/auth/login", json={"username": user.username, "password": PERMANENT}
    )
    assert fresh.status_code == 200 and fresh.json()["mfa_required"]
    final = await pg_client.post(
        "/api/v1/mfa/recovery-codes/verify",
        json={"mfa_token": fresh.json()["mfa_token"], "recovery_code": codes[2]},
    )
    assert final.status_code == 200
    final_profile = await pg_client.get("/api/v1/auth/me")
    assert final_profile.status_code == 200 and final_profile.json()["session_purpose"] == "full"
