"""Stable administrative API and audit-log query service."""

from __future__ import annotations

import uuid

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent
from app.models.oidc import OIDCClient
from app.models.user import User
from app.services.admin_client_service import (
    AdminClientService,
    ClientRegistration,
    ClientRedirectUpdate,
    ClientStepUpRequest,
    ClientStepUpUpdate,
)
from app.services.admin_user_service import (
    AdminUserService,
    UserAccessChange,
    UserRegistration,
    UserUpdate,
)


class AdminService:
    """Preserve method signatures while delegating user and client operations."""

    system_counts = staticmethod(AdminUserService.system_counts)
    list_users = staticmethod(AdminUserService.list_users)
    get_user_by_id = staticmethod(AdminUserService.get_user_by_id)
    revoke_all_user_sessions = staticmethod(AdminUserService.revoke_all_user_sessions)

    list_clients = staticmethod(AdminClientService.list_clients)
    rotate_client_secret = staticmethod(AdminClientService.rotate_client_secret)
    delete_client = staticmethod(AdminClientService.delete_client)

    @staticmethod
    async def create_user(
        db: AsyncSession,
        username: str,
        email: str,
        password: str,
        roles: list[str] | None = None,
        is_superuser: bool = False,
        admin_user_id: uuid.UUID | None = None,
    ) -> User:
        """Register a user through an immutable administrative intent."""
        registration = UserRegistration(
            username=username,
            email=email,
            password=password,
            roles=None if roles is None else tuple(roles),
            is_superuser=is_superuser,
            admin_user_id=admin_user_id,
        )
        return await AdminUserService.create(db, registration)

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
        policy = ClientStepUpRequest(
            enabled=step_up_enabled,
            assurance_levels=tuple(step_up_assurance_levels or ()),
            actions=tuple(step_up_actions or ()),
            max_ttl_seconds=step_up_max_ttl_seconds,
        )
        registration = ClientRegistration(
            client_name=client_name,
            client_type=client_type,
            redirect_uris=tuple(redirect_uris),
            admin_user_id=admin_user_id,
            allowed_scopes=None if allowed_scopes is None else tuple(allowed_scopes),
            step_up=policy,
        )
        return await AdminClientService.create(db, registration)

    @staticmethod
    async def update_user(
        db: AsyncSession,
        user_id: uuid.UUID,
        current_admin: User,
        email: str | None = None,
        is_active: bool | None = None,
        is_superuser: bool | None = None,
        roles: list[str] | None = None,
        new_password: str | None = None,
    ) -> User:
        access = UserAccessChange(
            is_active=is_active,
            is_superuser=is_superuser,
            roles=None if roles is None else tuple(roles),
        )
        update = UserUpdate(user_id, email, access, new_password)
        return await AdminUserService.update(db, current_admin, update)

    @staticmethod
    async def update_client_redirect_uris(
        db: AsyncSession,
        client_id: str,
        redirect_uris: list[str],
        *,
        confirm_removed_redirect_uris: list[str] | None = None,
        admin_user_id: uuid.UUID | None = None,
    ) -> OIDCClient:
        """Replace the exact redirect allowlist, confirming removals explicitly."""
        update = ClientRedirectUpdate(
            client_id=client_id,
            redirect_uris=tuple(redirect_uris),
            confirmed_removals=(
                None
                if confirm_removed_redirect_uris is None
                else tuple(confirm_removed_redirect_uris)
            ),
            admin_user_id=admin_user_id,
        )
        return await AdminClientService.update_redirects(db, update)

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
        policy = ClientStepUpRequest(
            enabled=enabled,
            assurance_levels=tuple(assurance_levels),
            actions=tuple(actions),
            max_ttl_seconds=max_ttl_seconds,
        )
        return await AdminClientService.update_step_up(
            db, ClientStepUpUpdate(client_id, policy, admin_user_id)
        )

    @staticmethod
    async def list_audit_events(
        db: AsyncSession,
        offset: int = 0,
        limit: int = 50,
        user_id: uuid.UUID | None = None,
        event_type: str | None = None,
        query: str | None = None,
    ) -> list[AuditEvent]:
        stmt = AdminService.audit_statement(user_id=user_id, event_type=event_type, query=query)
        stmt = stmt.offset(offset).limit(limit)

        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    def audit_statement(
        user_id: uuid.UUID | None = None,
        event_type: str | None = None,
        query: str | None = None,
    ) -> Select[tuple[AuditEvent]]:
        stmt = select(AuditEvent)
        if user_id:
            stmt = stmt.where(AuditEvent.user_id == user_id)
        if event_type:
            stmt = stmt.where(AuditEvent.event_type == event_type)
        if query:
            literal = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{literal}%"
            stmt = stmt.where(
                or_(
                    AuditEvent.event_type.ilike(pattern, escape="\\"),
                    AuditEvent.ip_address.ilike(pattern, escape="\\"),
                )
            )
        return stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
