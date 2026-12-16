# Сессии

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: browser-сессии SSO.
> Ключевые файлы: `backend/app/models/session.py`, `backend/app/api/deps.py`, `backend/app/services/auth_service.py`, `backend/app/services/session_assurance.py`, `backend/app/services/security_state.py`.

## Модель

- Серверная сессия в `sessions`: cookie содержит случайный секрет (32 байта url-safe), в БД — SHA-256.
- Cookie: production `__Host-alx_session` (`Secure`, `HttpOnly`, `SameSite=Lax`, `Path=/`, без Domain); dev/HTTP — `alx_session`.
- TTL: idle 12 ч (`last_activity_at`), absolute 7 дней (`expires_at`); оба проверяются и обновляются на каждом аутентифицированном запросе.
- `purpose`: `full`, `password_change` (временный пароль, ≤10 мин), `admin_mfa_enrollment` (admin без фактора), `deletion_management` (1 ч после запроса удаления).
- Assurance: `mfa_verified`, `mfa_method` ∈ {totp, passkey, recovery_code}, `mfa_verified_at`, `amr`. Пишет только сервер.
- `security_revision` сессии должен совпадать с ревизией пользователя; при изменении безопасности сессии удаляются/обновляются (`invalidate_security_state`).

## Жизненный цикл

1. Login (пароль): новая случайная сессия; при наличии фактора сначала `mfa_step`, затем `/mfa/*/verify` вызывает `create_user_session` с одноразовым MFA step.
2. Passkey: discoverable assertion либо assertion после пароля; сессия может получить `mfa_verified=true` без `mfa_token`, потому что сам WebAuthn-фактор является доказательством (см. `create_user_session`).
3. Elevate (`POST /api/v1/auth/session/elevate`): подтверждение фактора для конкретной сессии (TOTP/recovery/passkey), обновляет `auth_time`, `amr`, `purpose` из `admin_mfa_enrollment` → `full`.
4. Logout: удаление текущей сессии + отзыв OIDC grants; cookie удаляется без `Secure` (Issue #47).
5. Пароль/факторы/роли/блокировка: `invalidate_security_state` удаляет прочие сессии, инкрементирует `security_revision`, отзывает коды/refresh/MFA-steps/proofs; сохраняемая сессия теряет assurance (кроме явного `preserve_assurance` после свежего фактора).

## CSRF

- `X-CSRF-Token = HMAC-SHA256(session_id, SESSION_SECRET_KEY)`; обязателен для cookie-auth мутаций.
- Дополнительно exact Origin/Referer (`validate_cookie_origin`), кроме GET-навигации `/oauth/authorize` и `/oauth/logout`.

## Ограничения

- Просмотр списка сессий требует 5-минутный read grant (reauth proof) для GET `/api/v1/auth/sessions`; mutation proof одноразовый.
- Сессии не привязаны к IP/UA (сознательно).
- `get_current_session` коммитит обновление `last_activity_at` на каждом запросе (нагрузка на БД).
- Cookie `max_age` устанавливается на 7 дней при login, но absolute TTL на сервере остаётся источником истины.
