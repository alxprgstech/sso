"""Stable administrative API and audit-log query service."""

from __future__ import annotations

import uuid

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent
from app.services.admin_client_service import AdminClientService
from app.services.admin_user_service import AdminUserService


class AdminService:
    """Preserve method signatures while delegating user and client operations."""

    system_counts = staticmethod(AdminUserService.system_counts)
    list_users = staticmethod(AdminUserService.list_users)
    get_user_by_id = staticmethod(AdminUserService.get_user_by_id)
    create_user = staticmethod(AdminUserService.create_user)
    update_user = staticmethod(AdminUserService.update_user)
    revoke_all_user_sessions = staticmethod(AdminUserService.revoke_all_user_sessions)

    list_clients = staticmethod(AdminClientService.list_clients)
    create_client = staticmethod(AdminClientService.create_client)
    update_client_redirect_uris = staticmethod(AdminClientService.update_client_redirect_uris)
    rotate_client_secret = staticmethod(AdminClientService.rotate_client_secret)
    update_client_step_up = staticmethod(AdminClientService.update_client_step_up)
    delete_client = staticmethod(AdminClientService.delete_client)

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
