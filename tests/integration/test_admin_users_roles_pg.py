"""PATCH /admin/users must return committed roles that match PostgreSQL."""

from __future__ import annotations

import uuid

import httpx
import pytest
from app.cli.bootstrap_admin import execute_bootstrap
from app.models.user import Role, UserRole
from sqlalchemy import select

from tests.helpers.mfa import login_admin_with_mfa_direct
from tests.helpers.reauthentication import (
    MutationRequest,
    RequestAuthorization,
    authorized_request,
)

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]
PASSWORD = "SyntheticAdminRoles2026!"  # pragma: allowlist secret -- synthetic fixture


async def committed_roles(pg_session, user_id: uuid.UUID) -> set[str]:
    rows = (
        (
            await pg_session.execute(
                select(Role.name)
                .join(UserRole, UserRole.role_id == Role.id)
                .where(UserRole.user_id == user_id)
            )
        )
        .scalars()
        .all()
    )
    return set(rows)


async def test_admin_patch_roles_returns_committed_roles_pg(
    pg_session, pg_client: httpx.AsyncClient
):
    code, message = await execute_bootstrap(
        session=pg_session,
        username="roles_admin",
        email="roles_admin@example.test",
        password=PASSWORD,
        registration_mode="closed",
    )
    assert code == 0, message
    admin = await login_admin_with_mfa_direct(pg_session, pg_client, "roles_admin", PASSWORD)
    authorization = RequestAuthorization(PASSWORD, admin.headers, admin.factor)

    created = await authorized_request(
        pg_client,
        MutationRequest(
            "POST",
            "/api/v1/admin/users",
            json_body={
                "username": "role_target",
                "email": "role_target@example.test",
                "password": PASSWORD,
                "roles": ["user"],
                "is_superuser": False,
            },
        ),
        authorization,
    )
    assert created.status_code == 201, created.json()
    target_id = uuid.UUID(created.json()["id"])
    assert created.json()["roles"] == ["user"]

    path = f"/api/v1/admin/users/{target_id}"
    changed = await authorized_request(
        pg_client,
        MutationRequest(
            "PATCH",
            path,
            json_body={"roles": ["admin", "support"]},
        ),
        authorization,
    )
    assert changed.status_code == 200, changed.json()
    assert set(changed.json()["roles"]) == {"admin", "support"}
    assert await committed_roles(pg_session, target_id) == {"admin", "support"}

    fetched = await pg_client.get(path)
    assert fetched.status_code == 200
    assert set(fetched.json()["roles"]) == {"admin", "support"}

    no_role_change = await authorized_request(
        pg_client,
        MutationRequest("PATCH", path, json_body={"is_active": True}),
        authorization,
    )
    assert no_role_change.status_code == 200, no_role_change.json()
    assert set(no_role_change.json()["roles"]) == {"admin", "support"}
    assert await committed_roles(pg_session, target_id) == {"admin", "support"}

    same_roles = await authorized_request(
        pg_client,
        MutationRequest(
            "PATCH",
            path,
            json_body={"roles": ["support", "admin"]},
        ),
        authorization,
    )
    assert same_roles.status_code == 200, same_roles.json()
    assert set(same_roles.json()["roles"]) == {"admin", "support"}
    assert await committed_roles(pg_session, target_id) == {"admin", "support"}


@pytest.mark.parametrize(
    ("roles", "expected"),
    [
        (None, {"user", "admin"}),
        ([], {"user", "admin"}),
        (["support"], {"support", "admin"}),
        (["admin"], {"admin"}),
    ],
)
async def test_admin_registration_role_intent_is_immutable_and_committed(
    pg_session, roles, expected
):
    from app.services.admin_service import AdminService

    original = None if roles is None else list(roles)
    user = await AdminService.create_user(
        pg_session, "registration_target", "registration@example.test", PASSWORD, roles, True
    )
    assert user.is_superuser
    assert {role.name for role in user.roles} == expected
    assert await committed_roles(pg_session, user.id) == expected
    assert roles == original
    assert user.password_credential.requires_change
