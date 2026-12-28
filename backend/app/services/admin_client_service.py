"""Administrative OIDC client lifecycle and step-up policy."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.core.exceptions import AuthorizationException
from app.core.security import async_hash_password, generate_random_token
from app.core.urls import validate_redirect
from app.models.oidc import OIDCClient, OIDCRedirectUri
from app.services.audit_service import AuditService


def _validated_redirect_uris(redirect_uris: list[str]) -> tuple[list[str], set[str]]:
    cfg = get_settings()
    local = cfg.REDIRECT_TRANSPORT_PROFILE == "local" and cfg.ENVIRONMENT != "production"
    cleaned: list[str] = []
    seen: set[str] = set()
    for uri in redirect_uris:
        if not isinstance(uri, str) or not uri or len(uri) > 512 or uri != uri.strip():
            raise AuthorizationException("Недопустимый redirect URI")
        try:
            validate_redirect(uri, local=local)
        except ValueError:
            raise AuthorizationException("Недопустимый redirect URI") from None
        if uri in seen:
            raise AuthorizationException("Redirect URI не должен повторяться")
        seen.add(uri)
        cleaned.append(uri)
    if not cleaned:
        raise AuthorizationException("Нужен хотя бы один redirect URI")

    return cleaned, seen


class AdminClientService:
    @staticmethod
    async def list_clients(
        db: AsyncSession,
        offset: int = 0,
        limit: int = 50,
    ) -> list[OIDCClient]:
        stmt = (
            select(OIDCClient)
            .options(selectinload(OIDCClient.redirect_uris))
            .order_by(OIDCClient.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def create_client(
        db: AsyncSession,
        client_name: str,
        client_type: str,
        redirect_uris: list[str],
        admin_user_id: uuid.UUID | None = None,
        allowed_scopes: list[str] | None = None,
        step_up_enabled: bool = False,
        step_up_assurance_levels: list[str] | None = None,
        step_up_actions: list[str] | None = None,
        step_up_max_ttl_seconds: int = 300,
    ) -> tuple[OIDCClient, str | None]:
        """
        Регистрация нового OIDC клиента.
        Секрет генерируется и возвращается ТОЛЬКО ОДИН РАЗ (USR-09).
        Внешнее step-up право по умолчанию выключено и включается отдельной политикой.
        """
        from app.services.step_up_policy import (
            normalize_client_actions,
            normalize_client_levels,
        )

        if step_up_enabled and client_type != "confidential":
            raise AuthorizationException(
                "Внешнее подтверждение действий доступно только confidential-клиентам"
            )
        levels = list(step_up_assurance_levels or [])
        actions = list(step_up_actions or [])
        if step_up_enabled and (not levels or not actions):
            raise AuthorizationException(
                "Для включения step-up укажите разрешённые уровни и действия"
            )
        try:
            levels_value = normalize_client_levels(levels) if levels else ""
            actions_value = normalize_client_actions(actions) if actions else ""
        except ValueError as error:
            raise AuthorizationException(str(error)) from None
        if not 30 <= step_up_max_ttl_seconds <= 300:
            raise AuthorizationException("Недопустимый срок action step-up")

        client_id = f"client_{generate_random_token(16)}"
        cfg = get_settings()
        for uri in redirect_uris:
            try:
                validate_redirect(
                    uri,
                    local=cfg.REDIRECT_TRANSPORT_PROFILE == "local"
                    and cfg.ENVIRONMENT != "production",
                )
            except ValueError:
                raise AuthorizationException("Недопустимый redirect URI") from None
        raw_secret: str | None = None
        secret_hash: str | None = None

        if client_type == "confidential":
            raw_secret = f"sec_{generate_random_token(32)}"
            secret_hash = await async_hash_password(raw_secret)

        client = OIDCClient(
            id=uuid.uuid4(),
            client_id=client_id,
            client_name=client_name.strip(),
            client_type=client_type,
            client_secret_hash=secret_hash,
            is_active=True,
            allowed_scopes=" ".join(allowed_scopes or ["openid", "profile", "email"]),
            step_up_enabled=step_up_enabled,
            step_up_assurance_levels=levels_value,
            step_up_actions=actions_value,
            step_up_max_ttl_seconds=step_up_max_ttl_seconds,
        )
        db.add(client)
        await db.flush()

        for uri in set(redirect_uris):
            if uri.strip():
                redirect = OIDCRedirectUri(client_id=client.id, uri=uri.strip())
                db.add(redirect)

        await AuditService.log_event(
            db,
            event_type="oidc_client_created",
            user_id=admin_user_id,
            details={"client_id": client_id, "client_name": client_name},
        )

        loaded_client = (
            await db.execute(
                select(OIDCClient)
                .options(selectinload(OIDCClient.redirect_uris))
                .where(OIDCClient.id == client.id)
            )
        ).scalar_one()

        return loaded_client, raw_secret

    @staticmethod
    async def update_client_redirect_uris(
        db: AsyncSession,
        client_id: str,
        redirect_uris: list[str],
        *,
        confirm_removed_redirect_uris: list[str] | None = None,
        admin_user_id: uuid.UUID | None = None,
    ) -> OIDCClient:
        """Replace a client's exact redirect URI allowlist with audit evidence.

        Existing URIs may only be removed when the caller explicitly confirms
        the exact set being removed. Every URI is validated with the same exact
        transport rules as client registration and no wildcard is allowed.
        """
        cleaned, seen = _validated_redirect_uris(redirect_uris)

        client = await db.scalar(
            select(OIDCClient)
            .options(selectinload(OIDCClient.redirect_uris))
            .where(OIDCClient.client_id == client_id)
            .with_for_update()
        )
        if client is None:
            raise AuthorizationException("Клиент не найден")

        existing = {entry.uri for entry in client.redirect_uris}
        removed = sorted(existing - seen)
        added = [uri for uri in cleaned if uri not in existing]
        if removed:
            confirmed = set(confirm_removed_redirect_uris or [])
            if confirmed != set(removed):
                raise AuthorizationException(
                    "Подтвердите удаление существующих redirect URI точным списком"
                )
            await db.execute(
                delete(OIDCRedirectUri).where(
                    OIDCRedirectUri.client_id == client.id,
                    OIDCRedirectUri.uri.in_(removed),
                )
            )
        for uri in added:
            db.add(OIDCRedirectUri(client_id=client.id, uri=uri))
        await db.flush()
        await AuditService.log_event(
            db,
            event_type="oidc_client_redirects_updated",
            user_id=admin_user_id,
            details={
                "client_id": client_id,
                "added_count": len(added),
                "removed_count": len(removed),
            },
        )
        loaded = await db.scalar(
            select(OIDCClient)
            .options(selectinload(OIDCClient.redirect_uris))
            .where(OIDCClient.id == client.id)
            .execution_options(populate_existing=True)
        )
        if loaded is None:
            raise AuthorizationException("Клиент не найден")
        return loaded

    @staticmethod
    async def rotate_client_secret(
        db: AsyncSession,
        client_id: str,
        admin_user_id: uuid.UUID | None = None,
    ) -> tuple[OIDCClient, str]:
        stmt = (
            select(OIDCClient)
            .options(selectinload(OIDCClient.redirect_uris))
            .where(OIDCClient.client_id == client_id)
        )
        client = (await db.execute(stmt)).scalar_one_or_none()
        if not client:
            raise AuthorizationException("Клиент не найден")

        raw_secret = f"sec_{generate_random_token(32)}"
        client.client_secret_hash = await async_hash_password(raw_secret)

        await AuditService.log_event(
            db,
            event_type="oidc_client_secret_rotated",
            user_id=admin_user_id,
            details={"client_id": client_id},
        )
        return client, raw_secret

    @staticmethod
    async def update_client_step_up(
        db: AsyncSession,
        client_id: str,
        *,
        enabled: bool,
        assurance_levels: list[str],
        actions: list[str],
        max_ttl_seconds: int,
        admin_user_id: uuid.UUID | None = None,
    ) -> OIDCClient:
        from app.services.step_up_policy import (
            normalize_client_actions,
            normalize_client_levels,
        )

        client = await db.scalar(
            select(OIDCClient)
            .options(selectinload(OIDCClient.redirect_uris))
            .where(OIDCClient.client_id == client_id)
            .with_for_update()
        )
        if client is None:
            raise AuthorizationException("Клиент не найден")
        if enabled and client.client_type != "confidential":
            raise AuthorizationException(
                "Внешнее подтверждение действий доступно только confidential-клиентам"
            )
        if enabled and (not assurance_levels or not actions):
            raise AuthorizationException(
                "Для включения step-up укажите разрешённые уровни и действия"
            )
        if not 30 <= max_ttl_seconds <= 300:
            raise AuthorizationException("Недопустимый срок action step-up")
        try:
            levels_value = normalize_client_levels(assurance_levels) if assurance_levels else ""
            actions_value = normalize_client_actions(actions) if actions else ""
        except ValueError as error:
            raise AuthorizationException(str(error)) from None
        client.step_up_enabled = enabled
        client.step_up_assurance_levels = levels_value
        client.step_up_actions = actions_value
        client.step_up_max_ttl_seconds = max_ttl_seconds
        await AuditService.log_event(
            db,
            event_type="oidc_client_step_up_policy_updated",
            user_id=admin_user_id,
            details={"client_id": client_id, "step_up_enabled": enabled},
        )
        return client

    @staticmethod
    async def delete_client(
        db: AsyncSession,
        client_id: str,
        admin_user_id: uuid.UUID | None = None,
    ) -> bool:
        stmt = delete(OIDCClient).where(OIDCClient.client_id == client_id)
        res = await db.execute(stmt)
        if (getattr(res, "rowcount", 0) or 0) > 0:
            await AuditService.log_event(
                db,
                event_type="oidc_client_deleted",
                user_id=admin_user_id,
                details={"client_id": client_id},
            )
            return True
        return False
