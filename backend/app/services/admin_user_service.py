"""Administrative user identity, role and security-state operations."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AuthorizationException
from app.core.identity import canonical_email, validate_email, validate_username
from app.core.rbac import ROLE_ADMIN, ROLE_USER, ensure_not_last_admin, lock_admin_invariant
from app.core.security import async_hash_password
from app.models.session import Session
from app.models.user import PasswordCredential, Role, User, UserRole
from app.services.audit_service import AuditService
from app.services.security_state import invalidate_security_state, lock_user


@dataclass(frozen=True, slots=True)
class UserRegistration:
    """Immutable registration intent. Password never appears in its repr."""

    username: str
    email: str
    password: str = field(repr=False)
    roles: tuple[str, ...] | None
    is_superuser: bool
    admin_user_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class _AdminAccessChange:
    """One immutable access transition for both invariant check and application.

    None means unchanged; an empty role tuple explicitly removes every role.
    """

    is_active: bool | None
    is_superuser: bool | None
    roles: tuple[str, ...] | None

    @property
    def may_remove_admin(self) -> bool:
        # Preserve the conservative guard even if another admin mechanism
        # would remain (e.g. admin role after is_superuser is set to False).
        return (
            self.is_active is False
            or self.is_superuser is False
            or (self.roles is not None and ROLE_ADMIN not in self.roles)
        )


async def _protect_last_admin(db: AsyncSession, user: User, change: _AdminAccessChange) -> None:
    is_admin_now = user.is_superuser or any(role.name == ROLE_ADMIN for role in user.roles)
    if is_admin_now and change.may_remove_admin:
        await ensure_not_last_admin(db, user.id)


async def _change_email(
    db: AsyncSession,
    user: User,
    current_admin: User,
    email: str | None,
) -> bool:
    if email is None:
        return False
    try:
        clean_email = validate_email(email)
    except ValueError as error:
        raise AuthorizationException(str(error)) from None
    if clean_email == canonical_email(user.email):
        return False
    duplicate = await db.scalar(
        select(User.id).where(func.lower(User.email) == clean_email, User.id != user.id)
    )
    if duplicate is not None:
        raise AuthorizationException("Пользователь с таким email уже существует")
    from app.services.notification_service import enqueue

    enqueue(db, user, "email_changed")
    user.email = clean_email
    user.email_verified = False
    await AuditService.log_event(
        db,
        event_type="admin_email_changed",
        user_id=current_admin.id,
        details={"target_user_id": str(user.id)},
        commit=False,
    )
    return True


async def _assign_roles(db: AsyncSession, user: User, role_names: Sequence[str]) -> None:
    for name in set(role_names):
        role = (await db.execute(select(Role).where(Role.name == name))).scalar_one_or_none()
        if role is None:
            role = Role(name=name)
            db.add(role)
            await db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))


async def _replace_roles(
    db: AsyncSession,
    user: User,
    current_admin: User,
    roles: Sequence[str] | None,
) -> bool:
    if roles is None:
        return False
    changed = set(roles) != {role.name for role in user.roles}
    if changed:
        await AuditService.log_event(
            db,
            "admin_roles_changed",
            user_id=current_admin.id,
            details={"target_user_id": str(user.id)},
            commit=False,
        )
    await db.execute(delete(UserRole).where(UserRole.user_id == user.id))
    await _assign_roles(db, user, roles)
    return changed


async def _reset_password(
    db: AsyncSession,
    user: User,
    current_admin: User,
    new_password: str | None,
) -> bool:
    if new_password is None:
        return False
    from app.services.notification_service import enqueue

    enqueue(db, user, "password_change")
    pwd_hash = await async_hash_password(new_password)
    if user.password_credential:
        user.password_credential.password_hash = pwd_hash
    else:
        user.password_credential = PasswordCredential(user_id=user.id, password_hash=pwd_hash)
    credential = user.password_credential
    credential.requires_change = True
    credential.temporary_expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
    credential.temporary_consumed_at = None
    await AuditService.log_event(
        db,
        commit=False,
        event_type="admin_password_reset",
        user_id=current_admin.id,
        details={"target_user_id": str(user.id)},
    )
    return True


def _validated_new_identity(username: str, email: str) -> tuple[str, str]:
    try:
        clean_username = validate_username(username)
        clean_email = validate_email(email)
    except ValueError as error:
        raise AuthorizationException(str(error)) from None
    return clean_username, clean_email


async def _require_available_identity(
    db: AsyncSession,
    clean_username: str,
    clean_email: str,
) -> None:
    # Username stays case-sensitive for login, but claims remain unambiguous;
    # email is the single canonical lowercase identity.
    # Username and email can independently match two different existing
    # accounts. This is an existence check, not a uniqueness assumption
    # over their disjunction.
    stmt = (
        select(User.id)
        .where(
            (func.lower(User.username) == clean_username.lower())
            | (func.lower(User.email) == clean_email)
        )
        .limit(1)
    )
    if await db.scalar(stmt) is not None:
        raise AuthorizationException("Пользователь с таким именем или email уже существует")


async def _create_temporary_password(db: AsyncSession, user: User, password: str) -> None:
    pwd_hash = await async_hash_password(password)
    pwd_cred = PasswordCredential(
        user_id=user.id,
        password_hash=pwd_hash,
        algorithm="argon2id",
        requires_change=True,
        temporary_expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
    )
    db.add(pwd_cred)


def _initial_roles(roles: tuple[str, ...] | None, is_superuser: bool) -> list[str]:
    # The caller-provided list is not mutated when assigning the admin role.
    role_names = list(roles or (ROLE_USER,))
    if is_superuser and ROLE_ADMIN not in role_names:
        role_names.append(ROLE_ADMIN)
    return role_names


class AdminUserService:
    @staticmethod
    async def system_counts(db: AsyncSession) -> tuple[int, int]:
        total_users = (await db.execute(select(func.count(User.id)))).scalar_one()
        active_admins = (
            await db.execute(
                select(func.count(func.distinct(User.id)))
                .select_from(User)
                .outerjoin(UserRole, UserRole.user_id == User.id)
                .outerjoin(Role, Role.id == UserRole.role_id)
                .where(
                    User.is_active.is_(True),
                    User.deletion_scheduled_for.is_(None),
                    or_(User.is_superuser.is_(True), Role.name == ROLE_ADMIN),
                )
            )
        ).scalar_one()
        return total_users, active_admins

    # =========================================================================
    # 1. УПРАВЛЕНИЕ ПОЛЬЗОВАТЕЛЯМИ (USR-01..03, USR-07, USR-08)
    # =========================================================================

    @staticmethod
    async def list_users(
        db: AsyncSession,
        offset: int = 0,
        limit: int = 50,
        search: str | None = None,
    ) -> list[User]:
        stmt = (
            select(User)
            .options(
                selectinload(User.roles),
                selectinload(User.password_credential),
            )
            .order_by(User.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        if search:
            search_pattern = f"%{search.strip()}%"
            stmt = stmt.where(
                (User.username.ilike(search_pattern)) | (User.email.ilike(search_pattern))
            )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def get_user_by_id(
        db: AsyncSession,
        user_id: uuid.UUID,
        *,
        lock: bool = False,
        refresh: bool = False,
    ) -> User | None:
        stmt = (
            select(User)
            .options(
                selectinload(User.roles),
                selectinload(User.password_credential),
            )
            .where(User.id == user_id)
        )
        if lock:
            stmt = stmt.with_for_update()
        if lock or refresh:
            stmt = stmt.execution_options(populate_existing=True)
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    @staticmethod
    async def create(db: AsyncSession, registration: UserRegistration) -> User:
        clean_username, clean_email = _validated_new_identity(
            registration.username, registration.email
        )
        await _require_available_identity(db, clean_username, clean_email)

        user = User(
            id=uuid.uuid4(),
            username=clean_username,
            email=clean_email,
            is_active=True,
            is_superuser=registration.is_superuser,
            email_verified=False,
        )
        db.add(user)
        await db.flush()

        await _create_temporary_password(db, user, registration.password)
        await _assign_roles(db, user, _initial_roles(registration.roles, registration.is_superuser))

        # Аудит создания
        await AuditService.log_event(
            db,
            event_type="user_created",
            user_id=registration.admin_user_id,
            details={"created_user_id": str(user.id), "username": clean_username},
        )

        return await AdminUserService.get_user_by_id(db, user.id)  # type: ignore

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
        await lock_admin_invariant(db)
        user = await AdminUserService.get_user_by_id(db, user_id, lock=True)
        if not user:
            raise AuthorizationException("Пользователь не найден")

        change = _AdminAccessChange(
            is_active=is_active,
            is_superuser=is_superuser,
            roles=None if roles is None else tuple(roles),
        )
        await _protect_last_admin(db, user, change)

        # Apply each requested modification in order; one final revocation
        # and commit cover every successful change and its audit evidence.
        must_revoke_sessions = await _change_email(db, user, current_admin, email)

        if change.is_active is not None and change.is_active != user.is_active:
            user.is_active = change.is_active
            must_revoke_sessions = True
            await AuditService.log_event(
                db,
                commit=False,
                event_type="user_blocked" if not change.is_active else "user_unblocked",
                user_id=current_admin.id,
                details={"target_user_id": str(user.id)},
            )

        if change.is_superuser is not None and change.is_superuser != user.is_superuser:
            user.is_superuser = change.is_superuser
            must_revoke_sessions = True
            await AuditService.log_event(
                db,
                "admin_privileges_changed",
                user_id=current_admin.id,
                details={"target_user_id": str(user.id)},
                commit=False,
            )

        must_revoke_sessions |= await _replace_roles(db, user, current_admin, change.roles)
        must_revoke_sessions |= await _reset_password(db, user, current_admin, new_password)

        if must_revoke_sessions:
            await invalidate_security_state(db, user)

        await db.commit()
        # The identity map keeps the pre-mutation roles collection because
        # expire_on_commit=False; refresh the committed relationship state.
        return await AdminUserService.get_user_by_id(db, user.id, refresh=True)  # type: ignore

    @staticmethod
    async def revoke_all_user_sessions(
        db: AsyncSession,
        user_id: uuid.UUID,
        admin_user_id: uuid.UUID,
    ) -> int:
        user = await lock_user(db, user_id)
        count = (
            await db.scalar(select(func.count(Session.id)).where(Session.user_id == user_id)) or 0
        )
        await invalidate_security_state(db, user)
        await AuditService.log_event(
            db,
            event_type="admin_revoked_sessions",
            user_id=admin_user_id,
            details={"target_user_id": str(user_id), "revoked_count": count},
        )
        return count
