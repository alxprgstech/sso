# WebAuthn / Passkey

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: регистрация и проверка passkey.
> Ключевые файлы: `backend/app/services/mfa_service.py` (`WebAuthnService`), `backend/app/services/webauthn_assertion.py`, `backend/app/core/credential_ids.py`, `backend/app/api/mfa.py`, `backend/app/api/auth.py`.

## Политика доверия

- Библиотека `webauthn` (py_webauthn); RP ID, origin и UV берутся из серверной конфигурации (`WEBAUTHN_RP_ID`, `WEBAUTHN_ORIGIN`), не из запроса.
- Обязательный `user_verification=REQUIRED` и при регистрации, и при аутентификации (`require_user_verification=True`).
- Attestation `NONE`; resident key `PREFERRED`; challenge 5 минут.

## Регистрация

1. `POST /api/v1/mfa/passkey/register/options` (session+CSRF): challenge сохраняется с `user_id`, `session_id`, purpose `registration`.
2. `POST /register/verify`: блокировка пользователя; challenge ищется по подписанному clientDataJSON.challenge, user, session, purpose, TTL под `FOR UPDATE`; проверка подписи (RP ID, origin, UV); credential сохраняется (credential_id base64url, public key hex, sign_count).
3. `invalidate_security_state(preserve_session_id=session)` → прочие сессии/коды отозваны, assurance текущей сессии очищается.

## Аутентификация

- `POST /api/v1/mfa/passkey/auth/options` (публичный) и `/auth/verify`:
  - С `mfa_token` (после пароля) либо discoverable (без токена): пользователь находится по credential_id (canonical base64url).
  - `verify_authentication` блокирует пользователя и credential, находит challenge (подписанный challenge; для purpose `authentication` возможен fallback на последний challenge пользователя), проверяет подпись/origin/RP/UV и обновляет sign_count.
- Elevation (`/api/v1/auth/session/elevate`): challenge с session_id, purpose `session_elevation`, ожидаемый challenge из passkey options.
- Reauth (`X-Reauthentication`): purpose `security_reauth`, ожидаемый challenge из строки `security_authorizations`.
- External step-up: purpose `external_step_up`, ожидаемый challenge из `external_step_up_requests`.
- Deletion: purpose `deletion_request`/`deletion_cancel`, ожидаемый challenge из `deletion_authorizations`.

## Инварианты

- Credential принадлежит указанному пользователю (`locked_assertion_credential` по `user_id`).
- Challenge одноразовый (удаляется после проверки), TTL, purpose-bound; для action-bound потоков fallback запрещён.
- sign_count обновляется; clone detection обеспечивается библиотекой (если счётчик уменьшился).
- canonical credential ID нормализует base64url-варианты (padding и т.п.).

## Наблюдения

- Audit event для любого не-authentication purpose пишется как `deletion_factor_verified` (Issue #52).
- `get_authentication_options` для публичного входа создаёт challenge с `user_id=NULL`; привязка к пользователю происходит на этапе проверки подписи.
- Для `purpose="authentication"` fallback ищет последний challenge пользователя, что ослабляет привязку «один challenge на попытку» (но подпись всё равно проверяется; challenge одноразовый).
