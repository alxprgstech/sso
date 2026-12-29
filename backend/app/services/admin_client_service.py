"""Administrative OIDC client lifecycle and step-up policy."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.core.exceptions import AuthorizationException
from app.core.security import async_hash_password, generate_random_token
from app.core.urls import validate_redirect
from app.models.oidc import OIDCClient, OIDCRedirectUri
from app.services.audit_service import AuditService


def _local_redirects_allowed() -> bool:
    cfg = get_settings()
    return cfg.REDIRECT_TRANSPORT_PROFILE == "local" and cfg.ENVIRONMENT != "production"


def _validate_redirect_target(uri: str, *, local: bool) -> None:
    try:
        validate_redirect(uri, local=local)
    except ValueError:
        raise AuthorizationException("Недопустимый redirect URI") from None


def _validate_exact_redirect(uri: str, *, local: bool) -> None:
    if not isinstance(uri, str):
        raise AuthorizationException("Недопустимый redirect URI")
    if not uri or len(uri) > 512:
        raise AuthorizationException("Недопустимый redirect URI")
    if uri != uri.strip():
        raise AuthorizationException("Недопустимый redirect URI")
    _validate_redirect_target(uri, local=local)


def _validated_redirect_uris(redirect_uris: Sequence[str]) -> tuple[list[str], set[str]]:
    local = _local_redirects_allowed()
    cleaned: list[str] = []
    seen: set[str] = set()
    for uri in redirect_uris:
        _validate_exact_redirect(uri, local=local)
        if uri in seen:
            raise AuthorizationException("Redirect URI не должен повторяться")
        seen.add(uri)
        cleaned.append(uri)
    if not cleaned:
        raise AuthorizationException("Нужен хотя бы один redirect URI")
    return cleaned, seen


def _validate_registration_redirects(redirect_uris: Sequence[str]) -> None:
    """Preserve registration's existing transport rules before secret issuance."""
    local = _local_redirects_allowed()
    for uri in redirect_uris:
        _validate_redirect_target(uri, local=local)


def _require_confidential_step_up(client_type: str, enabled: bool) -> None:
    if enabled and client_type != "confidential":
        raise AuthorizationException(
            "Внешнее подтверждение действий доступно только confidential-клиентам"
        )


def _require_step_up_fields(enabled: bool, levels: Sequence[str], actions: Sequence[str]) -> None:
    if not enabled:
        return
    if not levels or not actions:
        raise AuthorizationException("Для включения step-up укажите разрешённые уровни и действия")


def _normalize_step_up_values(levels: Sequence[str], actions: Sequence[str]) -> tuple[str, str]:
    from app.services.step_up_policy import normalize_client_actions, normalize_client_levels

    try:
        levels_value = normalize_client_levels(levels) if levels else ""
        actions_value = normalize_client_actions(actions) if actions else ""
    except ValueError as error:
        raise AuthorizationException(str(error)) from None
    return levels_value, actions_value


def _require_step_up_ttl(seconds: int) -> None:
    if not 30 <= seconds <= 300:
        raise AuthorizationException("Недопустимый срок action step-up")


async def _issue_client_secret() -> tuple[str, str]:
    raw_secret = f"sec_{generate_random_token(32)}"
    return raw_secret, await async_hash_password(raw_secret)


async def _registration_credentials(client_type: str) -> tuple[str | None, str | None]:
    if client_type != "confidential":
        return None, None
    return await _issue_client_secret()


def _add_registration_redirects(
    db: AsyncSession, client: OIDCClient, redirect_uris: Sequence[str]
) -> None:
    for uri in set(redirect_uris):
        if uri.strip():
            db.add(OIDCRedirectUri(client_id=client.id, uri=uri.strip()))


async def _remove_confirmed_redirects(
    db: AsyncSession,
    client: OIDCClient,
    removed: list[str],
    confirm_removed_redirect_uris: Sequence[str] | None,
) -> None:
    if not removed:
        return
    if set(confirm_removed_redirect_uris or []) != set(removed):
        raise AuthorizationException(
            "Подтвердите удаление существующих redirect URI точным списком"
        )
    await db.execute(
        delete(OIDCRedirectUri).where(
            OIDCRedirectUri.client_id == client.id,
            OIDCRedirectUri.uri.in_(removed),
        )
    )


@dataclass(frozen=True, slots=True)
class ClientStepUpRequest:
    """Requested step-up policy; validation stays inside the service."""

    enabled: bool
    assurance_levels: tuple[str, ...]
    actions: tuple[str, ...]
    max_ttl_seconds: int


@dataclass(frozen=True, slots=True)
class ClientRegistration:
    """One immutable administrative OIDC client registration."""

    client_name: str
    client_type: str
    redirect_uris: tuple[str, ...]
    admin_user_id: uuid.UUID | None
    allowed_scopes: tuple[str, ...] | None
    step_up: ClientStepUpRequest


@dataclass(frozen=True, slots=True)
class ClientRedirectUpdate:
    """Exact requested allowlist and explicit removal confirmation."""

    client_id: str
    redirect_uris: tuple[str, ...]
    confirmed_removals: tuple[str, ...] | None
    admin_user_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class ClientStepUpUpdate:
    """Target client and exact requested authorization policy."""

    client_id: str
    policy: ClientStepUpRequest
    admin_user_id: uuid.UUID | None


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
    async def create(
        db: AsyncSession, registration: ClientRegistration
    ) -> tuple[OIDCClient, str | None]:
        """Register a client, issuing its raw confidential secret only once."""
        policy = registration.step_up
        _require_confidential_step_up(registration.client_type, policy.enabled)
        _require_step_up_fields(policy.enabled, policy.assurance_levels, policy.actions)
        levels_value, actions_value = _normalize_step_up_values(
            policy.assurance_levels, policy.actions
        )
        _require_step_up_ttl(policy.max_ttl_seconds)

        client_id = f"client_{generate_random_token(16)}"
        _validate_registration_redirects(registration.redirect_uris)
        raw_secret, secret_hash = await _registration_credentials(registration.client_type)

        client = OIDCClient(
            id=uuid.uuid4(),
            client_id=client_id,
            client_name=registration.client_name.strip(),
            client_type=registration.client_type,
            client_secret_hash=secret_hash,
            is_active=True,
            allowed_scopes=" ".join(registration.allowed_scopes or ("openid", "profile", "email")),
            step_up_enabled=policy.enabled,
            step_up_assurance_levels=levels_value,
            step_up_actions=actions_value,
            step_up_max_ttl_seconds=policy.max_ttl_seconds,
        )
        db.add(client)
        await db.flush()

        _add_registration_redirects(db, client, registration.redirect_uris)

        await AuditService.log_event(
            db,
            event_type="oidc_client_created",
            user_id=registration.admin_user_id,
            details={"client_id": client_id, "client_name": registration.client_name},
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
    async def update_redirects(db: AsyncSession, update: ClientRedirectUpdate) -> OIDCClient:
        """Replace a client's exact redirect URI allowlist with audit evidence.

        Existing URIs may only be removed when the caller explicitly confirms
        the exact set being removed. Every URI is validated with the same exact
        transport rules as client registration and no wildcard is allowed.
        """
        cleaned, seen = _validated_redirect_uris(update.redirect_uris)

        client = await db.scalar(
            select(OIDCClient)
            .options(selectinload(OIDCClient.redirect_uris))
            .where(OIDCClient.client_id == update.client_id)
            .with_for_update()
        )
        if client is None:
            raise AuthorizationException("Клиент не найден")

        existing = {entry.uri for entry in client.redirect_uris}
        removed = sorted(existing - seen)
        added = [uri for uri in cleaned if uri not in existing]
        await _remove_confirmed_redirects(db, client, removed, update.confirmed_removals)
        for uri in added:
            db.add(OIDCRedirectUri(client_id=client.id, uri=uri))
        await db.flush()
        await AuditService.log_event(
            db,
            event_type="oidc_client_redirects_updated",
            user_id=update.admin_user_id,
            details={
                "client_id": update.client_id,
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

        raw_secret, client.client_secret_hash = await _issue_client_secret()

        await AuditService.log_event(
            db,
            event_type="oidc_client_secret_rotated",
            user_id=admin_user_id,
            details={"client_id": client_id},
        )
        return client, raw_secret

    @staticmethod
    async def update_step_up(db: AsyncSession, update: ClientStepUpUpdate) -> OIDCClient:
        policy = update.policy
        client = await db.scalar(
            select(OIDCClient)
            .options(selectinload(OIDCClient.redirect_uris))
            .where(OIDCClient.client_id == update.client_id)
            .with_for_update()
        )
        if client is None:
            raise AuthorizationException("Клиент не найден")
        _require_confidential_step_up(client.client_type, policy.enabled)
        _require_step_up_fields(policy.enabled, policy.assurance_levels, policy.actions)
        _require_step_up_ttl(policy.max_ttl_seconds)
        levels_value, actions_value = _normalize_step_up_values(
            policy.assurance_levels, policy.actions
        )
        client.step_up_enabled = policy.enabled
        client.step_up_assurance_levels = levels_value
        client.step_up_actions = actions_value
        client.step_up_max_ttl_seconds = policy.max_ttl_seconds
        await AuditService.log_event(
            db,
            event_type="oidc_client_step_up_policy_updated",
            user_id=update.admin_user_id,
            details={"client_id": update.client_id, "step_up_enabled": policy.enabled},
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
