"""Admin redirect URI lifecycle endpoint: RBAC, fresh reauth, CSRF and audit."""

from __future__ import annotations

import secrets

import httpx
import pytest
from app.cli.bootstrap_admin import execute_bootstrap
from app.models.audit import AuditEvent
from app.services.admin_service import AdminService
from sqlalchemy import select

from tests.helpers.mfa import login_admin_with_mfa_direct
from tests.helpers.reauthentication import (
    MutationRequest,
    RequestAuthorization,
    authorized_request,
)

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]

LOGIN_URI = "https://rp.example.test/login/callback"
DELETION_URI = "https://rp.example.test/api/v1/members/deletion/callback"


async def test_admin_redirect_uri_endpoint_requires_auth_rbac_reauth_and_csrf(
    pg_session, pg_client: httpx.AsyncClient
):
    password = f"Synth{secrets.token_urlsafe(18)}"
    code, _ = await execute_bootstrap(
        session=pg_session,
        username="redirect_admin",
        email="redirect_admin@example.test",
        password=password,
        registration_mode="closed",
    )
    assert code == 0
    client, _ = await AdminService.create_client(
        pg_session,
        client_name="Redirect API RP",
        client_type="confidential",
        redirect_uris=[LOGIN_URI],
        allowed_scopes=["openid"],
    )
    await pg_session.commit()
    path = f"/api/v1/admin/clients/{client.client_id}/redirect-uris"
    payload = {"redirect_uris": [LOGIN_URI, DELETION_URI]}

    anonymous = await pg_client.put(path, json=payload)
    assert anonymous.status_code == 401

    admin_mfa = await login_admin_with_mfa_direct(pg_session, pg_client, "redirect_admin", password)
    await assert_redirect_authorization_required(pg_client, path, payload, admin_mfa.headers)

    authorized = await authorized_request(
        pg_client,
        MutationRequest("PUT", path, json_body=payload),
        RequestAuthorization(password, admin_mfa.headers, factor=admin_mfa.factor),
    )
    assert authorized.status_code == 200, authorized.json()
    assert set(authorized.json()["redirect_uris"]) == {LOGIN_URI, DELETION_URI}

    unconfirmed = await authorized_request(
        pg_client,
        MutationRequest(
            "PUT",
            path,
            json_body={"redirect_uris": [LOGIN_URI]},
        ),
        RequestAuthorization(password, admin_mfa.headers, factor=admin_mfa.factor),
    )
    assert unconfirmed.status_code == 403

    confirmed = await authorized_request(
        pg_client,
        MutationRequest(
            "PUT",
            path,
            json_body={
                "redirect_uris": [LOGIN_URI],
                "confirm_removed_redirect_uris": [DELETION_URI],
            },
        ),
        RequestAuthorization(password, admin_mfa.headers, factor=admin_mfa.factor),
    )
    assert confirmed.status_code == 200, confirmed.json()
    assert confirmed.json()["redirect_uris"] == [LOGIN_URI]
    await assert_redirect_audit(pg_session)


async def assert_redirect_authorization_required(pg_client, path, payload, headers):
    without_csrf = await pg_client.put(
        path, headers={"X-Reauthentication": "invalid"}, json=payload
    )
    assert without_csrf.status_code in {401, 403}
    without_proof = await pg_client.put(path, headers=headers, json=payload)
    assert without_proof.status_code == 401
    assert without_proof.json()["error"] == "reauthentication_required"


async def assert_redirect_audit(pg_session):
    events = (
        await pg_session.scalars(
            select(AuditEvent)
            .where(AuditEvent.event_type == "oidc_client_redirects_updated")
            .order_by(AuditEvent.created_at.asc())
        )
    ).all()
    assert len(events) == 2
    assert events[-1].details["removed_count"] == 1
    assert events[-1].details["added_count"] == 0
    assert events[-1].user_id is not None
