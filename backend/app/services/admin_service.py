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
    RegistrationStepUp,
)
from app.services.admin_user_service import AdminUserService, UserRegistration


class AdminService:
    """Preserve method signatures while delegating user and client operations."""

    system_counts = staticmethod(AdminUserService.system_counts)
    list_users = staticmethod(AdminUserService.list_users)
    get_user_by_id = staticmethod(AdminUserService.get_user_by_id)
    update_user = staticmethod(AdminUserService.update_user)
    revoke_all_user_sessions = staticmethod(AdminUserService.revoke_all_user_sessions)

    list_clients = staticmethod(AdminClientService.list_clients)
    update_client_redirect_uris = staticmethod(AdminClientService.update_client_redirect_uris)
    rotate_client_secret = staticmethod(AdminClientService.rotate_client_secret)
    update_client_step_up = staticmethod(AdminClientService.update_client_step_up)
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
        policy = RegistrationStepUp(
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
