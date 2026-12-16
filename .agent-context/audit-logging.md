# Аудит и логирование

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: audit_events, stdout, телеметрия.
> Ключевые файлы: `backend/app/services/audit_service.py`, `denied_audit.py`, `backend/app/models/audit.py`, `backend/app/logging_config.py`, `backend/app/telemetry.py`, `backend/app/core/diagnostics.py`.

## Audit events (PostgreSQL)

- Таблица `audit_events`: `event_type`, `user_id` (SET NULL), `ip_address`, короткий `user_agent`, JSONB `details`, `created_at` (90 дней).
- Запись через `AuditService.log_event`: поля details проходят scrubbing:
  - ключи с `password/secret/token/code/private_key/cookie` → `[REDACTED]`;
  - `identifier/username/email/name/credential_id/city/country` удаляются;
  - значения: только allowlist-лейблы, UUID, числа/bool; прочее `[REDACTED]`;
  - вложенные структуры ограничены глубиной 4 и 32 элементами.
- `request_id` добавляется автоматически.
- События уведомлений (`NOTICES`) ставятся в outbox в той же транзакции.
- Аудит с `commit=True` (default) коммитит текущую транзакцию: порядок «мутация → аудит → commit» надо проверять в каждом сервисе (см. Issue #54).

## Анонимные отказы

- 401/403/429 без аутентифицированного субъекта агрегируются в памяти (`DeniedAuditBuffer`, до 256 route+status пар), сбрасываются раз в 60 с одной транзакцией и при shutdown.
- Агрегат: `action_denied` с `count`, `aggregated=true`, `window_seconds=60`; IP/request_id/субъект не приписываются.
- Аутентифицированные отказы пишутся индивидуально с `route`, `reason`.

## stdout

- `SafeFormatter`: JSON с фиксированными полями; uvicorn access log → только route-шаблон (или `unmatched`), method, status; SQLAlchemy → «Database operation»; никаких значений исключений, SQL, заголовков, query.
- `diagnostic()` допускает только конечные коды `CODES` (`http_request`, `database_readiness`, `privacy_maintenance`, `email_delivery`).
- `X-Request-ID` канонизируется как UUID либо генерируется.

## Телеметрия (Sentry)

- Backend/frontend DSN по отдельности, default-off, sample rate 0; браузерный конфиг через публичный `/api/v1/auth/telemetry-config` (без БД).
- Приватность: allowlist projection, удаление headers/body/query/user/IP, Replay только staging и по согласию; production hard-off.
- `register_routes(app)` вызывается только при активной телеметрии → access-лог без Sentry показывает `unmatched` (Issue #53).

## Наблюдения

- Нет канала alerts: JSON stdout не является настроенной системой оповещения (так и задокументировано).
- Аудит успеха при отсутствии эффекта: `session_revoked`/`sessions_revoked` пишутся даже при 0 затронутых строк (Issue #61).
- Некоторые сервисы добавляют `AuditEvent` напрямую (privacy deletion) в обход scrubbing; там details пусты.
