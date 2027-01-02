#!/usr/bin/env python3
"""
Скрипт автоматической подготовки синтетических учетных записей для E2E-тестов Playwright (G4-CI, QA-11).
Создает учетные записи первого администратора (compose_admin) и пользователей WebAuthn/Passkey,
обеспечивая полную воспроизводимость и независимость E2E-тестов от ручного bootstrap.
Поддерживает защиту тестовой базы через tests.db_guard.
"""
# ruff: noqa: E402

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import re
import sys
from datetime import datetime, timedelta, timezone

# Обеспечиваем доступ к модулям бэкенда и тестов
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(CURRENT_DIR, ".."))
BACKEND_DIR = os.path.join(ROOT_DIR, "backend")

if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.core.rbac import ROLE_ADMIN, ROLE_USER
from app.core.security import encrypt_totp_secret, hash_password, hash_token
from app.models.mfa import RecoveryCode, TOTPCredential
from app.models.oidc import OIDCClient, OIDCRedirectUri
from app.models.system import SystemConfiguration
from app.models.user import PasswordCredential, Role, User, UserRole
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tests.db_guard import (
    get_test_database_url,
    mask_dsn,
    verify_test_database_marker,
)

# Synthetic administrator factor for the default-on E2E profile. It is a
# deterministic local fixture, never a production credential.
COMPOSE_ADMIN_TOTP_SECRET = "JBSWY3DPEHPK3PXP"  # pragma: allowlist secret

SYNTHETIC_USERS = [
    {
        "username": "e2e_sso_user",
        "email": "e2e_sso@example.test",
        "password": "SSOBrowserSynthetic2026!",  # pragma: allowlist secret -- isolated SSO fixture
        "is_superuser": False,
        "roles": [ROLE_USER],
    },
    {
        "username": "e2e_totp_user",
        "email": "e2e_totp@example.test",
        "password": "TOTPBrowserSynthetic2026!",
        "is_superuser": False,
        "roles": [ROLE_USER],
    },
    {
        "username": "e2e_protocol_user",
        "email": "e2e_protocol@example.test",
        "password": "ProtocolBrowserSynthetic2026!",
        "is_superuser": False,
        "roles": [ROLE_USER],
    },
    {
        "username": "compose_admin",
        "email": "compose_admin@alxprgs.tech",
        "password": "ComposeAdminPass2026!",
        "is_superuser": True,
        "roles": [ROLE_ADMIN, ROLE_USER],
    },
    {
        "username": "e2e_passkey_multi_user",
        "email": "e2e_passkey_multi@alxprgs.tech",
        "password": "PasskeyE2E2026!",
        "is_superuser": False,
        "roles": [ROLE_USER],
    },
    {
        "username": "e2e_passkey_login_user",
        "email": "e2e_passkey_login@alxprgs.tech",
        "password": "PasskeyE2E2026!",
        "is_superuser": False,
        "roles": [ROLE_USER],
    },
    {
        "username": "e2e_passkey_delete_user",
        "email": "e2e_passkey_delete@alxprgs.tech",
        "password": "PasskeyE2E2026!",
        "is_superuser": False,
        "roles": [ROLE_USER],
    },
]


privacy_username = os.environ.get("PRIVACY_E2E_USERNAME")
if privacy_username:
    if not re.fullmatch(r"privacy_e2e_[0-9a-f]{12}", privacy_username):
        raise ValueError("Invalid synthetic privacy username")
    SYNTHETIC_USERS.append(
        {
            "username": privacy_username,
            "email": privacy_username + "@example.test",
            "password": "PasskeyE2E2026!",
            "is_superuser": False,
            "roles": [ROLE_USER],
        }
    )


async def reset_e2e_rate_windows(session: AsyncSession) -> None:
    """Explicit case boundary on a proven, dedicated synthetic test database."""
    await verify_test_database_marker(session)
    await session.execute(text("DELETE FROM privacy_rate_windows"))


async def prepare_forced_password_user(
    session: AsyncSession, user_role: Role, username: str
) -> None:
    """One fresh, synthetic, confirmed-factor fixture; callers must verify the DB marker."""
    if not re.fullmatch(r"force_pw_e2e_[0-9a-f]{12}", username):
        raise ValueError("Invalid forced-password fixture username")
    if os.environ.get("REQUIRE_ADMIN_MFA", "").lower() != "true":
        raise ValueError("Forced-password MFA fixture requires the default-on profile")
    if await session.scalar(select(User.id).where(User.username == username)):
        raise ValueError("Forced-password fixture must be fresh")
    now = datetime.now(timezone.utc)
    user = User(username=username, email=f"{username}@example.test", email_verified=True)
    session.add(user)
    await session.flush()
    session.add(
        PasswordCredential(
            user_id=user.id,
            password_hash=hash_password("ForcedMfaSyntheticTemp2026!"),  # pragma: allowlist secret
            requires_change=True,
            temporary_expires_at=now + timedelta(minutes=15),
        )
    )
    session.add(UserRole(user_id=user.id, role_id=user_role.id))
    # Same public synthetic TOTP fixture secret as the browser test; never
    # provision or expose a real account's credentials.
    session.add(
        TOTPCredential(
            user_id=user.id,
            encrypted_secret=encrypt_totp_secret("JBSWY3DPEHPK3PXP"),  # pragma: allowlist secret
            is_confirmed=True,
            confirmed_at=now,
        )
    )
    for label in ("fresh-login", "second-login"):
        normalized = hashlib.sha256(f"{username}:{label}".encode()).hexdigest()[:32].upper()
        session.add(RecoveryCode(user_id=user.id, code_hash=hash_token(normalized), is_used=False))


async def prepare_forced_password_fixture(username: str) -> None:
    engine = create_async_engine(get_test_database_url(), echo=False)
    try:
        async with AsyncSession(engine) as session:
            await verify_test_database_marker(session)
            role = await session.scalar(select(Role).where(Role.name == ROLE_USER))
            if role is None:
                raise ValueError("Prepare the isolated E2E fixture roles first")
            await prepare_forced_password_user(session, role, username)
            await session.commit()
    finally:
        await engine.dispose()


async def prepare_e2e_data(*, reset_rate_limits: bool = False) -> None:
    db_url = get_test_database_url()
    print(f"[INFO] Подготовка E2E данных на тестовой базе: {mask_dsn(db_url)}")

    engine = create_async_engine(db_url, echo=False)

    async with AsyncSession(engine) as session:
        # Marker provisioning is a separate fresh-database operation.
        await verify_test_database_marker(session)
        if reset_rate_limits:
            # Explicit case boundary only; never called during a browser scenario.
            await reset_e2e_rate_windows(session)

        # 1. Обеспечиваем наличие базовых ролей
        role_map: dict[str, Role] = {}
        for role_name in (ROLE_ADMIN, ROLE_USER):
            res = await session.execute(select(Role).where(Role.name == role_name))
            role = res.scalar_one_or_none()
            if not role:
                role = Role(name=role_name, description=f"E2E {role_name} role")
                session.add(role)
                await session.flush()
            role_map[role_name] = role

        # 2. Обеспечиваем SystemConfiguration id=1
        cfg_res = await session.execute(
            select(SystemConfiguration).where(SystemConfiguration.id == 1)
        )
        cfg = cfg_res.scalar_one_or_none()
        if not cfg:
            cfg = SystemConfiguration(
                id=1,
                bootstrap_completed=True,
                bootstrap_completed_at=datetime.now(timezone.utc),
                registration_mode="closed",
                updated_at=datetime.now(timezone.utc),
            )
            session.add(cfg)
        else:
            cfg.bootstrap_completed = True
            if not cfg.bootstrap_completed_at:
                cfg.bootstrap_completed_at = datetime.now(timezone.utc)
            cfg.registration_mode = "closed"
        await session.flush()

        # 3. Создаем/обновляем синтетических пользователей
        for u_data in SYNTHETIC_USERS:
            res = await session.execute(select(User).where(User.username == u_data["username"]))
            user = res.scalar_one_or_none()
            if not user:
                user = User(
                    username=u_data["username"],
                    email=u_data["email"],
                    is_active=True,
                    email_verified=True,
                    is_superuser=u_data["is_superuser"],
                )
                session.add(user)
                await session.flush()

                # Устанавливаем пароль
                pwd_cred = PasswordCredential(
                    user_id=user.id,
                    password_hash=hash_password(u_data["password"]),
                )
                session.add(pwd_cred)

                # Назначаем роли
                for r_name in u_data["roles"]:
                    ur = UserRole(user_id=user.id, role_id=role_map[r_name].id)
                    session.add(ur)
                print(f"[OK] Создан синтетический пользователь {u_data['username']}")
            else:
                user.is_active = True
                user.email_verified = True
                user.is_superuser = u_data["is_superuser"]
                # Обновляем пароль на детерминированный
                pwd_res = await session.execute(
                    select(PasswordCredential).where(PasswordCredential.user_id == user.id)
                )
                pwd_cred = pwd_res.scalar_one_or_none()
                if pwd_cred:
                    pwd_cred.password_hash = hash_password(u_data["password"])
                else:
                    session.add(
                        PasswordCredential(
                            user_id=user.id,
                            password_hash=hash_password(u_data["password"]),
                        )
                    )
                print(f"[OK] Обновлен синтетический пользователь {u_data['username']}")

        # 3.0 Deterministic confirmed TOTP for the synthetic administrator, so
        # default-on E2E can complete the mandatory admin MFA login. The
        # explicitly-disabled profile removes it to preserve that profile.
        compose_admin = (
            await session.execute(select(User).where(User.username == "compose_admin"))
        ).scalar_one()
        admin_mfa_enforced = os.environ.get("REQUIRE_ADMIN_MFA", "false").lower() == "true"
        totp = (
            await session.execute(
                select(TOTPCredential).where(TOTPCredential.user_id == compose_admin.id)
            )
        ).scalar_one_or_none()
        if not admin_mfa_enforced:
            if totp is not None:
                await session.delete(totp)
            print("[OK] Explicitly-disabled profile: synthetic admin TOTP removed")
        else:
            encrypted = encrypt_totp_secret(COMPOSE_ADMIN_TOTP_SECRET)
            if totp is None:
                session.add(
                    TOTPCredential(
                        user_id=compose_admin.id,
                        encrypted_secret=encrypted,
                        is_confirmed=True,
                        confirmed_at=datetime.now(timezone.utc),
                    )
                )
            else:
                totp.encrypted_secret = encrypted
                totp.is_confirmed = True
                totp.confirmed_at = datetime.now(timezone.utc)
                totp.last_verified_step = None
                totp.pending_encrypted_secret = None
                totp.pending_expires_at = None
                totp.pending_session_id = None
            print("[OK] Синтетический администратор получил детерминированный TOTP")

        # 3.1 Обеспечиваем наличие двух независимых демонстрационных OIDC клиентов
        demo_clients = [
            {
                "client_id": "client_analytics_app",
                "client_name": "Analytics Portal",
                "client_type": "confidential",
                "secret": "analytics_client_secret_123",
                "redirect_uris": [
                    "http://localhost:8001/callback",
                    "http://127.0.0.1:8001/callback",
                ],
            },
            {
                "client_id": "client_docs_app",
                "client_name": "Documentation Portal",
                "client_type": "confidential",
                "secret": "docs_client_secret_123",
                "redirect_uris": [
                    "http://localhost:8002/callback",
                    "http://127.0.0.1:8002/callback",
                ],
            },
        ]
        for c_data in demo_clients:
            c_res = await session.execute(
                select(OIDCClient).where(OIDCClient.client_id == c_data["client_id"])
            )
            c_obj = c_res.scalar_one_or_none()
            if not c_obj:
                c_obj = OIDCClient(
                    client_id=c_data["client_id"],
                    client_name=c_data["client_name"],
                    client_type=c_data["client_type"],
                    client_secret_hash=hash_password(c_data["secret"]),
                    is_active=True,
                )
                session.add(c_obj)
                await session.flush()
                for uri in c_data["redirect_uris"]:
                    session.add(OIDCRedirectUri(client_id=c_obj.id, uri=uri))
                print(f"[OK] Создан OIDC клиент {c_data['client_id']}")
            else:
                c_obj.client_secret_hash = hash_password(c_data["secret"])
                c_obj.is_active = True
                existing_uris = {r.uri for r in c_obj.redirect_uris}
                for uri in c_data["redirect_uris"]:
                    if uri not in existing_uris:
                        session.add(OIDCRedirectUri(client_id=c_obj.id, uri=uri))
                print(f"[OK] Обновлен OIDC клиент {c_data['client_id']}")

        # Reset only these owned, synthetic factor fixtures on the guarded test DB.
        for table in ("totp_credentials", "recovery_codes"):
            await session.execute(
                text(
                    f"DELETE FROM {table} WHERE user_id IN (SELECT id FROM users WHERE username='e2e_totp_user')"
                )
            )
        # 4. Очищаем устаревшие webauthn credentials для синтетических passkey пользователей
        await session.execute(
            text(
                "DELETE FROM webauthn_credentials WHERE user_id IN (SELECT id FROM users WHERE username LIKE 'e2e_passkey_%')"
            )
        )
        await session.execute(
            text(
                "DELETE FROM webauthn_challenges WHERE user_id IN (SELECT id FROM users WHERE username LIKE 'e2e_passkey_%')"
            )
        )
        # 5. Очищаем аудит-события лимитов и динамические тестовые аккаунты
        await session.execute(
            text(
                "DELETE FROM audit_events WHERE event_type IN ('registration_attempt', 'user_registered', 'email_verification_requested')"
            )
        )
        await session.execute(text("DELETE FROM users WHERE username LIKE 'pw_user_%'"))

        await session.commit()
        print("[SUCCESS] Все E2E данные и учетные записи успешно подготовлены.")

    await engine.dispose()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset-rate-limits", action="store_true")
    parser.add_argument("--forced-password-user")
    args = parser.parse_args()
    if args.forced_password_user:
        if args.reset_rate_limits:
            parser.error("Use --forced-password-user separately from resetting rate limits")
        asyncio.run(prepare_forced_password_fixture(args.forced_password_user))
    else:
        asyncio.run(prepare_e2e_data(reset_rate_limits=args.reset_rate_limits))
