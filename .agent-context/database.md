# База данных

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: PostgreSQL 16, SQLAlchemy 2.0 async (psycopg), Alembic.
> Ключевые файлы: `backend/app/models/*.py`, `backend/alembic/versions/*.py`, `backend/app/database.py`, `backend/app/core/database_policy.py`.

## Состояние схемы

- Head: `0017_canonical_email_uniqueness` (`down_revision=0016_session_assurance`); источник истины — `database_policy.SCHEMA_REVISION`.
- Production startup сверяет `alembic_version` с `SCHEMA_REVISION` (`database_policy.py`) и проверяет, что runtime-роль БД без owner/superuser/DDL-прав.
- Источник истины схемы — миграции; модели SQLAlchemy должны совпадать (тест `tests/integration/test_migration_drift_pg.py`).
- `Base` добавляет `id` (UUID PK) и `created_at` (timestamptz) всем таблицам; naming convention задаёт имена ограничений.

## Таблицы (модели)

| Таблица | Ключевые поля/ограничения |
| --- | --- |
| `users` | `username` unique, `email` unique (case-sensitive), `is_active`, `is_superuser`, `email_verified`, `security_revision`, `deletion_*` |
| `roles`, `user_roles` | `roles.name` unique (50); M2M с CASCADE |
| `password_credentials` | 1:1 user, Argon2id hash, `requires_change`, `temporary_expires_at`, `temporary_consumed_at` |
| `sessions` | SHA-256 cookie-секрет unique, `purpose` CHECK, `security_revision`, `mfa_verified/method/verified_at/amr` CHECK, TTL |
| `oidc_clients` | `client_id` unique, hash секрета, `allowed_scopes`, step-up policy + CHECK TTL 30–300 |
| `oidc_redirect_uris` | точные URI (512), CASCADE |
| `authorization_codes` | code_hash unique, client/user FK CASCADE, PKCE, nonce, scope, assurance snapshot, `is_used`, TTL |
| `refresh_tokens` | token_hash unique, `family_id`, rotation, `is_revoked`, assurance snapshot, TTL |
| `totp_credentials` | 1:1 user, Fernet ciphertext, pending enrollment (secret/expiry/session), `last_verified_step` |
| `webauthn_credentials` | credential_id unique, hex public key, sign_count, name |
| `webauthn_challenges` | challenge unique, purpose, user/session nullable, TTL |
| `recovery_codes` | code_hash unique, одноразовые |
| `email_verification_tokens` | token_hash unique, code_hash, email, `security_revision`, failed_attempts, TTL |
| `authentication_steps` | MFA step token_hash unique, `security_revision`, `consumed_at`, TTL |
| `security_authorizations` | Reauth proof: session-bound, action, payload_hash, stage, failed_attempts, TTL |
| `external_step_up_requests` | client/user/session FK, request/proof hashes, action/payload/assurance, verified timestamps, status CHECK, TTL |
| `deletion_authorizations` | session-bound deletion proof, action/stage CHECK, failed_attempts |
| `legal_acceptances` | unique (user, document, version) |
| `privacy_rate_windows` | key_hash unique, attempts, expires_at |
| `deleted_subjects` | subject_id unique без FK (переживает restore backup) |
| `pending_registrations` | email unique, link_hash unique, action_hash unique, code/browser hashes, `send_count` CHECK 1–3 |
| `security_notifications` | Outbox писем об изменении безопасности, attempts, TTL |
| `system_configuration` | Одна строка (`id=1` CHECK), registration_mode CHECK, bootstrap-поля |
| `audit_events` | event_type, user_id (SET NULL), ip, short UA, JSONB details, индекс по created_at |

## Транзакции и блокировки

- `get_db` (`database.py`): rollback при исключении, иначе закрытие; обработчик сам коммитит.
- Единый порядок блокировок: `users` → `sessions` → коды/токены/proofs. Административные операции дополнительно берут advisory lock (`pg_advisory_xact_lock(1129466199)`), maintenance — `1129466198`.
- Одноразовость: `SELECT ... FOR UPDATE` + отметка использования, либо `UPDATE ... RETURNING`.
- `consume_rate_limit` коммитит счётчик сразу, чтобы он сохранялся и при последующей ошибке валидации.

## Обслуживание (`privacy_service.maintenance`, каждые 60 с в каждом процессе под advisory lock)

- Удаление аккаунтов по `deletion_scheduled_for` (до 100 за цикл) + очистка аудита старше 90 дней.
- Удаление pending-регистраций, истёкших steps/authorizations/step-up/challenges/email-токенов/rate windows.
- Удаление истёкших/неактивных сессий; authorization codes по TTL; refresh-токенов старше family max + refresh TTL; `deleted_subjects` старше 30 дней.
- Отправка outbox-уведомлений (`notification_service.dispatch`).

## Риски и наблюдения

- Рост `refresh_tokens`: ротация создаёт новые строки; очистка только по возрасту family max lifetime + refresh TTL (37 дней). Ограничено объёмом логинов.
- `audit_events.details` хранит только allowlist-значения после `AuditService` scrubbing.
- Email хранится как введён (case-sensitive unique) — источник проблем нормализации (Issue #50).
- Pydantic-поля не всегда ограничены длиной колонок (Issue #51).
