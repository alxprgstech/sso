# Авторизация и RBAC

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: роли, административный доступ, ownership.
> Ключевые файлы: `backend/app/core/rbac.py`, `backend/app/api/deps.py`, `backend/app/services/admin_service.py`, `backend/app/services/session_assurance.py`.

## Роли

- Таблицы `roles`/`user_roles`; известные роли: `user`, `admin`.
- Признак администратора: `User.is_superuser OR role "admin"` (`is_admin_user`).
- Роль `admin` не выдаётся в OIDC-токен без MFA-assurance (`roles_for_token`, `userinfo_roles`).

## Проверки административного доступа

`require_admin_user` = живая сессия (`get_current_session`) + RBAC + `admin_access_allowed`:
- при `REQUIRE_ADMIN_MFA=false` достаточно RBAC;
- иначе сессия должна иметь `mfa_verified=true` и допустимый `mfa_method`.

Порядок в `api/admin.py`: `require_admin_user` выполняется до `require_recent_reauthentication`, чтобы обычный пользователь получил 403 без запроса пароля.

## Инвариант последнего администратора

- Advisory lock `1129466199` + подсчёт активных администраторов (`is_active`, не удаляемых, superuser/role admin).
- `ensure_not_last_admin` блокирует понижение/блокировку/удаление последнего.
- Применяется в admin update, deletion request/cancel, maintenance.

## Isolation / ownership

- Пользовательские ресурсы адресуются через `user_id` из серверной сессии; `DELETE /api/v1/auth/sessions/{id}` ограничен `Session.user_id == user.id` (чужой ID → not found).
- Admin endpoints дают полный доступ к списку пользователей; это осознанная привилегия, требует assurance.
- OIDC refresh/code привязаны к `client_id`; чужой клиент не может погасить код.

## Изменение полномочий

- `PATCH /api/v1/admin/users/{id}`: смена ролей/superuser/active/email/пароля → инвалидация сессий, кодов, refresh.
- `POST /users/{id}/sessions/revoke` → `invalidate_security_state`.
- Роль `admin` в токене фильтруется по assurance; `roles` claim доступен только при scope `profile`.

## Замечания

- `AdminService.update_user` возвращает устаревшую коллекцию ролей в ответе (Issue #55).
- `revoke_session`/`revoke_all_sessions` пишут success-аудит даже при 0 удалённых строк (Issue #61).
- RBAC-проверка в `require_admin_user` повторно загружает зависимости (`get_current_session` дважды в цепочке), но результат кэшируется в `request.state`.
