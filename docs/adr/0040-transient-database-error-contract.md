# ADR-0040: Безопасный контракт временной недоступности PostgreSQL

Статус: принято 26.12.2026. Закрывает Issue #49; дополняет [ADR-0032](0032-default-on-mfa-and-admin-policy.md) и fail-closed readiness/rate-limit политику.

## Контекст

При недоступности PostgreSQL необработанные `OperationalError`/`InterfaceError` уходили в Starlette `ServerErrorMiddleware` и давали plain-text `500 Internal Server Error`. Frontend не мог разобрать код ошибки, а временный инфраструктурный сбой выглядел как ошибка приложения. `IntegrityError` уже обрабатывается как `409`, `/health/ready` и `/health/identity` имеют собственные `503`-контракты. При этом слишком широкий перехват SQLAlchemy ошибок скрыл бы `ProgrammingError`/`DataError` — дефекты кода и данных.

## Решение

- Обработчики `OperationalError`, `InterfaceError` и `DBAPIError` с `connection_invalidated=True` возвращают `503` с `Retry-After: 2`:
  - обычные API: `{"error":"service_unavailable","detail":"Сервис временно недоступен. Повторите попытку позже."}`;
  - `/oauth/*`: RFC-совместимый `{"error":"temporarily_unavailable","error_description":"..."}`.
- `IntegrityError` сохраняет более специфичный `409 conflict`; `ProgrammingError` и `DataError` не превращаются в `503` и остаются `500` (не маскируются).
- В ответ и structured logs не попадают SQL, параметры, DSN, имя роли и текст исключения; фиксируется только allowlisted diagnostic `database_request/database_unavailable`.
- `get_db` безопасно игнорирует ошибку rollback/close уже сломанного соединения, не подменяя исходное исключение; `pool_pre_ping=True` позволяет пулу восстановиться после возвращения БД без перезапуска процесса.
- Установка соединения ограничена 5 секундами (`connect_timeout` для psycopg, `timeout` для asyncpg), чтобы недоступный хост не удерживал запрос бесконечно.
- `/health/ready` и `/health/identity` сохраняют собственные ответы.

## Альтернативы

1. **Перехватывать все `SQLAlchemyError` → 503.** Отклонено: скрывает `ProgrammingError`/`DataError` и превращает баги в мнимые сбои инфраструктуры.
2. **Отдавать `503 text/plain`.** Отклонено: ломает JSON-контракт frontend и OAuth error format.
3. **Раскрывать `str(exc)` для диагностики.** Отклонено: текст SQLAlchemy может содержать SQL, параметры и DSN; диагностика должна идти через allowlisted structured logs.
4. **Отключать соединения/перезапускать процесс при сбое.** Отклонено: `pool_pre_ping` и транзакционный rollback уже обеспечивают восстановление без downtime.

## Последствия

- Frontend и OAuth-клиенты получают предсказуемый машиночитаемый `503` и могут сохранять состояние пользователя и повторять запрос.
- Ошибки программирования/данных остаются заметными как `500`; новые типы инфраструктурных ошибок требуют явного классификатора.
- `/health/*` контракты не меняются.

## Проверки

`tests/test_database_unavailable.py` (JSON 503 на `/me`, registration, OAuth format, 409 для `IntegrityError`, 500 для `ProgrammingError`/`DataError`, health contracts, отсутствие SQL/DSN в ответе и логах, ограниченный `connect_timeout` драйверов), `tests/integration/test_database_unavailable_recovery_pg.py` (реальный отказ psycopg, восстановление без рестарта процесса).
