"""Password change keeps the current session but resets server MFA assurance."""

from __future__ import annotations

import httpx
import pytest
from app.cli.bootstrap_admin import execute_bootstrap
from app.models.session import Session
from sqlalchemy import func, select

from tests.helpers.mfa import login_admin_with_mfa_direct
from tests.helpers.reauthentication import (
    MutationRequest,
    RequestAuthorization,
    authorized_request,
)

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
CURRENT_PASSWORD = "SyntheticAssurance2026!"  # pragma: allowlist secret -- synthetic fixture
NEW_PASSWORD = "SyntheticAssuranceNew2026!"  # pragma: allowlist secret -- synthetic fixture


async def test_password_change_resets_admin_assurance_without_losing_session_pg(
    pg_session, pg_client: httpx.AsyncClient
):
    code, message = await execute_bootstrap(
        session=pg_session,
        username="assurance_admin",
        email="assurance_admin@example.test",
        password=CURRENT_PASSWORD,
        registration_mode="closed",
    )
    assert code == 0, message
    admin = await login_admin_with_mfa_direct(
        pg_session, pg_client, "assurance_admin", CURRENT_PASSWORD
    )
    user_id = admin.user_id

    before = await pg_client.get("/api/v1/auth/me")
    assert before.status_code == 200
    assert before.json()["mfa_verified"] is True
    assert before.json()["admin_mfa_required"] is False
    assert (await pg_client.get("/api/v1/admin/users")).status_code == 200

    changed = await authorized_request(
        pg_client,
        MutationRequest(
            "POST",
            "/api/v1/auth/change-password",
            json_body={
                "current_password": CURRENT_PASSWORD,
                "new_password": NEW_PASSWORD,
            },
        ),
        RequestAuthorization(CURRENT_PASSWORD, admin.headers, admin.factor),
    )
    assert changed.status_code == 200, changed.json()
    assert changed.json()["status"] == "ok"
    assert changed.json()["requires_login"] is False

    after = await pg_client.get("/api/v1/auth/me")
    assert after.status_code == 200
    profile = after.json()
    assert profile["id"] == user_id
    assert profile["mfa_verified"] is False
    assert profile["admin_mfa_required"] is True
    assert profile["session_purpose"] == "full"
    sessions = await pg_session.scalar(
        select(func.count(Session.id)).where(Session.user_id == user_id)
    )
    assert sessions == 1

    denied = await pg_client.get("/api/v1/admin/users")
    assert denied.status_code in {401, 403}
    assert denied.json().get("error") == "admin_mfa_required"
