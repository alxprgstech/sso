import os
import sys
import uuid
from collections.abc import Callable
from typing import NamedTuple
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

sys.path.insert(0, os.path.abspath("backend"))

from app.api.deps import (
    get_current_session,
    get_current_user,
)
from app.core.exceptions import AuthorizationException
from app.core.rbac import ROLE_ADMIN, ROLE_USER, ensure_not_last_admin
from app.main import app
from app.models.oidc import OIDCClient, OIDCRedirectUri
from app.models.session import Session
from app.models.user import Role, User
from app.services.admin_service import AdminService
from fastapi.testclient import TestClient

client = TestClient(app)


def test_unauthenticated_admin_access_rejected():
    """Неаутентифицированный пользователь не имеет доступа к админке (401)."""
    r = client.get("/api/v1/admin/users")
    assert r.status_code == 401


def test_non_admin_user_rejected_rbac():
    """Пользователь с ролью 'user' получает 403 Forbidden (USR-03)."""
    normal_user = User(
        id=uuid.uuid4(),
        username="regular_joe",
        email="joe@alxprgs.tech",
        is_active=True,
        is_superuser=False,
    )
    role_user = Role(name=ROLE_USER)
    normal_user.roles = [role_user]

    app.dependency_overrides[get_current_user] = lambda: normal_user
    session = MagicMock(
        spec=Session,
        mfa_verified=False,
        mfa_method=None,
        purpose="full",
    )
    app.dependency_overrides[get_current_session] = lambda: session

    try:
        r = client.get("/api/v1/admin/users")
        assert r.status_code == 403
        assert r.json()["error"] == "forbidden"
        export = client.get("/api/v1/admin/audit/export?format=jsonl")
        assert export.status_code == 403
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_last_admin_protection():
    """
    Инвариант USR-08: Защита от блокировки или снятия прав последнего администратора системы.
    """
    admin_id = uuid.uuid4()
    admin_user = User(
        id=admin_id,
        username="superadmin",
        email="admin@alxprgs.tech",
        is_active=True,
        is_superuser=True,
    )
    role_admin = Role(name=ROLE_ADMIN)
    admin_user.roles = [role_admin]

    mock_db = AsyncMock(spec=AsyncSession)

    # Моделируем, что в базе ровно 1 активный администратор
    mock_db.execute.side_effect = [
        MagicMock(scalar_one_or_none=MagicMock(return_value=1)),  # count = 1
        MagicMock(scalar_one_or_none=MagicMock(return_value=admin_id)),  # this user is the admin
    ]

    with pytest.raises(AuthorizationException) as exc_info:
        await ensure_not_last_admin(mock_db, admin_id)
    assert "последнего активного администратора" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_admin_service_create_and_update_user():
    """Тестирование создания и обновления пользователя администратором."""
    mock_db = AsyncMock(spec=AsyncSession)
    # Проверка существования ограничена одной строкой, даже когда
    # username и email могли бы совпасть с разными аккаунтами.
    mock_db.scalar.return_value = None
    mock_db.execute.side_effect = [
        MagicMock(scalar_one_or_none=MagicMock(return_value=None)),  # select Role
        MagicMock(
            scalar_one_or_none=MagicMock(
                return_value=User(
                    id=uuid.uuid4(),
                    username="newuser",
                    email="new@alxprgs.tech",
                    is_active=True,
                    is_superuser=False,
                    email_verified=False,
                    roles=[Role(name="user")],
                )
            )
        ),  # get_user_by_id return
    ]

    created = await AdminService.create_user(
        db=mock_db,
        username="newuser",
        email="new@alxprgs.tech",
        password="SecurePassword123!",
        roles=["user"],
    )
    assert created.username == "newuser"
    assert created.email == "new@alxprgs.tech"
    mock_db.scalar.assert_awaited_once()
    statement = mock_db.scalar.await_args.args[0]
    assert "LIMIT" in str(statement)


@pytest.mark.asyncio
async def test_admin_client_secret_shown_once():
    """
    Инвариант USR-09:
    Секрет OIDC клиента генерируется и возвращается клиенту ТОЛЬКО ОДИН РАЗ при создании.
    При обычном запросе списка клиентов секрет скрыт.
    """
    mock_db = AsyncMock(spec=AsyncSession)

    created_client = OIDCClient(
        id=uuid.uuid4(),
        client_id="client_12345",
        client_name="Test OIDC App",
        client_type="confidential",
        client_secret_hash="argon2_hash",
        is_active=True,
    )
    created_client.redirect_uris = [
        OIDCRedirectUri(client_id=created_client.id, uri="https://app.alxprgs.tech/callback")
    ]

    mock_db.execute.return_value = MagicMock(scalar_one=MagicMock(return_value=created_client))

    client_obj, raw_secret = await AdminService.create_client(
        db=mock_db,
        client_name="Test OIDC App",
        client_type="confidential",
        redirect_uris=["https://app.alxprgs.tech/callback"],
    )

    # При создании секрет присутствует
    assert raw_secret is not None
    assert raw_secret.startswith("sec_")
    assert client_obj.client_id == "client_12345"

    # При ротации секрет генерируется заново
    mock_db.execute.return_value = MagicMock(
        scalar_one_or_none=MagicMock(return_value=created_client)
    )
    _, rotated_secret = await AdminService.rotate_client_secret(mock_db, "client_12345")
    assert rotated_secret is not None
    assert rotated_secret.startswith("sec_")


class FacadeSignatureCase(NamedTuple):
    method: Callable
    required: tuple[str, ...]
    optional: dict
    annotations: tuple[str, ...]
    result: str
    keyword_only: tuple[str, ...] = ()


@pytest.mark.parametrize(
    "case",
    [
        FacadeSignatureCase(
            AdminService.create_user,
            ("db", "username", "email", "password"),
            {"roles": None, "is_superuser": False, "admin_user_id": None},
            ("AsyncSession", "str", "str", "str", "list[str] | None", "bool", "uuid.UUID | None"),
            "User",
        ),
        FacadeSignatureCase(
            AdminService.create_client,
            ("db", "client_name", "client_type", "redirect_uris"),
            {
                "admin_user_id": None,
                "allowed_scopes": None,
                "step_up_enabled": False,
                "step_up_assurance_levels": None,
                "step_up_actions": None,
                "step_up_max_ttl_seconds": 300,
            },
            (
                "AsyncSession",
                "str",
                "str",
                "list[str]",
                "uuid.UUID | None",
                "list[str] | None",
                "bool",
                "list[str] | None",
                "list[str] | None",
                "int",
            ),
            "tuple[OIDCClient, str | None]",
        ),
        FacadeSignatureCase(
            AdminService.update_user,
            ("db", "user_id", "current_admin"),
            {
                "email": None,
                "is_active": None,
                "is_superuser": None,
                "roles": None,
                "new_password": None,
            },
            (
                "AsyncSession",
                "uuid.UUID",
                "User",
                "str | None",
                "bool | None",
                "bool | None",
                "list[str] | None",
                "str | None",
            ),
            "User",
        ),
        FacadeSignatureCase(
            AdminService.update_client_redirect_uris,
            ("db", "client_id", "redirect_uris"),
            {"confirm_removed_redirect_uris": None, "admin_user_id": None},
            ("AsyncSession", "str", "list[str]", "list[str] | None", "uuid.UUID | None"),
            "OIDCClient",
            keyword_only=("confirm_removed_redirect_uris", "admin_user_id"),
        ),
        FacadeSignatureCase(
            AdminService.update_client_step_up,
            ("db", "client_id", "enabled", "assurance_levels", "actions", "max_ttl_seconds"),
            {"admin_user_id": None},
            ("AsyncSession", "str", "bool", "list[str]", "list[str]", "int", "uuid.UUID | None"),
            "OIDCClient",
            keyword_only=(
                "enabled",
                "assurance_levels",
                "actions",
                "max_ttl_seconds",
                "admin_user_id",
            ),
        ),
    ],
)
def test_admin_facade_signatures_preserve_public_contract(case):
    import inspect

    signature = inspect.signature(case.method)
    assert tuple(signature.parameters) == (*case.required, *case.optional)
    assert tuple(param.annotation for param in signature.parameters.values()) == case.annotations
    assert (
        tuple(
            name
            for name, param in signature.parameters.items()
            if param.kind == inspect.Parameter.KEYWORD_ONLY
        )
        == case.keyword_only
    )
    assert all(
        param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        for param in signature.parameters.values()
    )
    assert all(
        signature.parameters[name].default is inspect.Parameter.empty for name in case.required
    )
    assert {name: signature.parameters[name].default for name in case.optional} == case.optional
    assert signature.return_annotation == case.result
    assert inspect.iscoroutinefunction(case.method)


@pytest.mark.asyncio
async def test_user_registration_facade_freezes_inputs_and_hides_password(monkeypatch):
    from dataclasses import FrozenInstanceError

    from app.services.admin_user_service import AdminUserService

    create = AsyncMock(return_value=MagicMock(spec=User))
    monkeypatch.setattr(AdminUserService, "create", create)
    db, admin_id = AsyncMock(spec=AsyncSession), uuid.uuid4()
    roles = ["support"]
    password = uuid.uuid4().hex + "!Aa1"
    result = await AdminService.create_user(
        db, "new_user", "user@example.test", password, roles, True, admin_id
    )
    assert result is create.return_value
    registration = create.await_args.args[1]
    assert create.await_args.args[0] is db
    assert (registration.username, registration.email, registration.admin_user_id) == (
        "new_user",
        "user@example.test",
        admin_id,
    )
    assert registration.password == password and password not in repr(registration)
    assert registration.is_superuser and registration.roles == ("support",)
    roles.append("admin")
    assert registration.roles == ("support",)
    with pytest.raises(FrozenInstanceError):
        registration.is_superuser = False


@pytest.mark.asyncio
async def test_client_registration_facade_preserves_positional_arguments(monkeypatch):
    from app.services.admin_client_service import AdminClientService, ClientStepUpRequest

    create = AsyncMock(return_value=(MagicMock(spec=OIDCClient), uuid.uuid4().hex))
    monkeypatch.setattr(AdminClientService, "create", create)
    db, admin_id = AsyncMock(spec=AsyncSession), uuid.uuid4()
    redirects, scopes = ["https://rp.example.test/callback"], ["openid"]
    levels, actions = ["reauth_mfa"], ["settings_change"]
    result = await AdminService.create_client(
        db, "Client name", "confidential", redirects, admin_id, scopes, True, levels, actions, 90
    )
    assert result is create.return_value
    registration = create.await_args.args[1]
    assert create.await_args.args[0] is db
    assert (registration.client_name, registration.client_type, registration.admin_user_id) == (
        "Client name",
        "confidential",
        admin_id,
    )
    assert registration.step_up == ClientStepUpRequest(
        True, ("reauth_mfa",), ("settings_change",), 90
    )
    for values in (redirects, scopes, levels, actions):
        values.clear()
    assert registration.redirect_uris == ("https://rp.example.test/callback",)
    assert registration.allowed_scopes == ("openid",)
    assert registration.step_up.assurance_levels == ("reauth_mfa",)
    assert registration.step_up.actions == ("settings_change",)


@pytest.mark.asyncio
async def test_user_update_facade_retains_none_and_empty_roles_distinction(monkeypatch):
    from app.services.admin_user_service import AdminUserService

    change = AsyncMock(return_value=MagicMock(spec=User))
    monkeypatch.setattr(AdminUserService, "update", change)
    db, admin, user_id = AsyncMock(spec=AsyncSession), MagicMock(spec=User), uuid.uuid4()
    await AdminService.update_user(db, user_id, admin)
    assert change.await_args.args[2].access.roles is None

    roles = []
    password = uuid.uuid4().hex + "!Aa1"
    result = await AdminService.update_user(
        db, user_id, admin, "new@example.test", False, False, roles, password
    )
    assert result is change.return_value
    observed_db, observed_admin, update = change.await_args.args
    assert observed_db is db and observed_admin is admin
    assert update.user_id == user_id and update.email == "new@example.test"
    assert update.access.roles == ()
    assert update.access.is_active is False and update.access.is_superuser is False
    assert update.new_password == password and password not in repr(update)
    roles.append("admin")
    assert update.access.roles == ()


@pytest.mark.asyncio
async def test_client_redirect_update_facade_freezes_both_exact_uri_lists(monkeypatch):
    from app.services.admin_client_service import AdminClientService

    change = AsyncMock(return_value=MagicMock(spec=OIDCClient))
    monkeypatch.setattr(AdminClientService, "update_redirects", change)
    db, actor = AsyncMock(spec=AsyncSession), uuid.uuid4()
    target = ["https://rp.example.test/new"]
    removed = ["https://rp.example.test/old"]
    result = await AdminService.update_client_redirect_uris(
        db, "client_id", target, confirm_removed_redirect_uris=removed, admin_user_id=actor
    )
    assert result is change.return_value
    observed_db, update = change.await_args.args
    assert observed_db is db
    target.clear()
    removed.clear()
    assert update.client_id == "client_id" and update.admin_user_id == actor
    assert update.redirect_uris == ("https://rp.example.test/new",)
    assert update.confirmed_removals == ("https://rp.example.test/old",)


@pytest.mark.asyncio
async def test_step_up_update_facade_retains_exact_policy_snapshot(monkeypatch):
    from app.services.admin_client_service import AdminClientService, ClientStepUpRequest

    change = AsyncMock(return_value=MagicMock(spec=OIDCClient))
    monkeypatch.setattr(AdminClientService, "update_step_up", change)
    db, actor = AsyncMock(spec=AsyncSession), uuid.uuid4()
    levels, actions = ["reauth_mfa"], ["settings_change"]
    result = await AdminService.update_client_step_up(
        db,
        "client_id",
        enabled=True,
        assurance_levels=levels,
        actions=actions,
        max_ttl_seconds=90,
        admin_user_id=actor,
    )
    assert result is change.return_value
    observed_db, update = change.await_args.args
    assert observed_db is db
    levels.clear()
    actions.clear()
    assert update.client_id == "client_id" and update.admin_user_id == actor
    assert update.policy == ClientStepUpRequest(True, ("reauth_mfa",), ("settings_change",), 90)
