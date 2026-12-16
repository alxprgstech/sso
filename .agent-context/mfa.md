# MFA

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: TOTP, recovery codes, assurance.
> Ключевые файлы: `backend/app/services/totp_service.py`, `recovery_codes_service.py`, `mfa_service.py`, `session_assurance.py`, `backend/app/api/mfa.py`, `api/auth.py`.

## Флаги (default-on)

`FEATURE_TOTP_ENABLED=true`, `FEATURE_PASSKEY_ENABLED=true`, `FEATURE_RECOVERY_CODES_ENABLED=true`, `REQUIRE_ADMIN_MFA=true`; отсутствие env сохраняет true. Explicit-disabled профиль: эндпоинты 404 `feature_disabled`.

## TOTP

- Секрет: `pyotp.random_base32()`, Fernet-шифрование (`TOTP_ENCRYPTION_KEY`) при хранении.
- Enrollment: `setup` создаёт/перезаписывает pending secret (5 мин, привязан к session_id) → `confirm` проверяет код (±1 шаг) только при совпадении сессии и pending, затем сохраняет подтверждённый секрет, удаляет recovery codes и инвалидирует состояние.
- Login: после пароля `mfa_step`; `verify` проверяет TOTP под блокировкой, монотонный `last_verified_step` (повтор шага невозможен), затем создаёт сессию и погашает step.
- Replay-диагностика: `TOTPReplayException` (401 `totp_code_reused` + `Retry-After`) для authenticated elevation/reauthentication; для login — обычный 401.
- Удаление TOTP удаляет также recovery codes и инвалидирует сессии.

## Recovery codes

- Выпуск: только при подтверждённом TOTP **или** Passkey, после fresh reauth; 10 кодов по 32 символа A–Z/0–9 (≈165 бит), SHA-256, показываются один раз.
- Повторная генерация инвалидирует прежний набор; удаление последнего фактора удаляет коды.
- Погашение атомарное (`UPDATE ... RETURNING`), одноразовое; используется после пароля, не как самостоятельный вход; не удовлетворяет strict/Passkey-only assurance и не участвует в external step-up.

## Session assurance

- `Session.mfa_verified/mfa_method/amr`; `session_is_mfa_assured` требует `mfa_verified` и метод из {totp, passkey, recovery_code}.
- `amr_for_method`: totp→`pwd otp`, passkey→`pwd hwk` или `hwk`, recovery→`pwd mfa`.
- `auth_time` не является доказательством MFA; cookie/поля клиента не принимаются.
- Изменение/удаление фактора очищает assurance сохранённой сессии и отзывает остальные.

## Администратор

- Без фактора: `purpose=admin_mfa_enrollment`, доступны только me/logout/legal, настройка факторов, elevate, reauth.
- `POST /api/v1/auth/session/elevate` после реальной проверки фактора переводит сессию в `full`, обновляет `auth_time`, `amr`.

## Наблюдения

- `create_user_session` принимает `mfa_method="passkey"` без `mfa_token`; безопасность зависит от того, что вызывающий код уже проверил WebAuthn assertion. Это неявный контракт сервиса (см. SDK/architecture review).
- Passkey-аудит для elevation/step-up/reauth помечается `deletion_factor_verified` (Issue #52).
