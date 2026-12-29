# Доказательства проверок этапа 1/5

Все команды выполнялись локально из корня репозитория (Windows, PowerShell, `.venv\Scripts\python.exe`, Node 24). Секреты и реальные данные не использовались; PostgreSQL — локальный Docker-контейнер `sso-audit-backlog-pg` на `127.0.0.1:5433` с отдельной БД `alxprgs_sso_test` и guard-маркером.

## Backend static checks

```text
.venv\Scripts\python.exe -m ruff check backend/ tests/ packages/python-sdk/ scripts/ examples/
All checks passed!

.venv\Scripts\python.exe -m ruff format --check backend/ tests/ packages/python-sdk/ scripts/ examples/
289 files already formatted

.venv\Scripts\python.exe -m mypy --explicit-package-bases packages/python-sdk/alxprgs_sso backend/app --ignore-missing-imports
Success: no issues found in 86 source files
```

## Backend unit/regression tests

```text
pytest tests/test_identity_and_limits.py tests/test_email_request_duplicates.py tests/test_database_unavailable.py tests/test_documentation_migration_head.py tests/test_registration.py tests/test_bootstrap_admin.py tests/test_admin_api.py tests/test_migration_metadata.py tests/test_documented_api_contract.py tests/test_diagnostic_codes.py tests/test_ci_security_policy.py -q -m "not postgres"
76 passed, 2 deselected
```

После добавления bounded connection timeout и финальной проверки: `tests/test_database_unavailable.py` — 8 passed; `tests/test_server_lifecycle.py::test_real_server_lifecycle_and_port_release` — 1 passed; `tests/test_server_lifecycle.py -m "not postgres"` (без длительного реального сервера) — 18 passed.

```text
pytest tests/test_email_request_duplicates.py tests/test_mfa_features.py tests/test_security_and_negative_scenarios.py -q -m "not postgres"
8 passed, 10 deselected
```

`tests/test_database_unavailable.py` проверяет: JSON 503 для `/api/v1/auth/me` и регистрации; OAuth `temporarily_unavailable` для `/oauth/authorize`; `409` для `IntegrityError`; `500` (не 503) для `ProgrammingError`/`DataError`; safety логов/ответа без SQL/DSN/исключения; `/health/ready` и `/health/identity`.

## PostgreSQL integration tests

```text
pytest tests/integration/test_database_unavailable_recovery_pg.py -q
1 passed
```

```text
pytest tests/integration/test_bootstrap_pg.py tests/integration/test_email_identity_uniqueness_pg.py -q
9 passed
```

```text
pytest tests/integration/test_registration_pg.py::test_registration_success_open_mode_pg \
  tests/integration/test_registration_pg.py::test_registration_duplicate_collisions_pg \
  tests/integration/test_email_verification_pg.py::test_email_verification_negative_expired_reused_and_rate_limit \
  tests/integration/test_privacy_pg.py::test_overdue_worker_erases_cascades_and_scrubs_audit -q
4 passed
```

```text
pytest tests/integration/test_email_identity_canonical_pg.py tests/integration/test_canonical_email_migration_pg.py tests/integration/test_migration_drift_pg.py -q
```

Проверяются mixed-case вход по 255-символьному email, регистрозависимость username, admin create/update дубликатов и bootstrap, canonical email verification, privacy erasure, отказ миграции при коллизиях и отсутствие schema drift после появления функционального индекса.

## Миграции на чистой БД и обновлении существующей схемы

1. Чистая БД `alxprgs_sso_test`: `alembic upgrade head` с `0001` до `0017_canonical_email_uniqueness` — PASS, затем `alembic current` вернул `0017_canonical_email_uniqueness (head)`, маркер fresh test DB создан `scripts.init_fresh_ci_test_marker --local-fresh`.
2. Существующая БД на `0016_session_assurance` (`alxprgs_sso_test_upgrade`) с `Legacy@Example.Test` и pending `Pending@Example.Test`: после `alembic upgrade head` версия `0017_canonical_email_uniqueness`; email стали `legacy@example.test` и `pending@example.test`; индекс `uq_users_email_lower` создан.
3. Конфликтная БД (`alxprgs_sso_test_collision`) на `0016` с `Case@Example.Test` и `case@example.test`: `alembic upgrade head` завершился exit code 1 и сообщением `Canonical email migration detected 1 collision group(s) covering 2 users; ... no accounts were changed`; `alembic_version` остался `0016_session_assurance`; обе строки сохранены без изменений; индекс не создан.

## Frontend

```text
cd frontend
npm run lint            # PASS
npm run typecheck       # PASS
npm run typecheck:tests # PASS
npm test                # 20 passed
npm run test:components # 85 passed (10 files)
npm run build           # PASS (vite build, ALX_BUILD_SHA=git rev-parse HEAD)
```

Playwright (реальный Chromium, production build SPA, mock API contracts):

```text
npx playwright test e2e/session-resilience.spec.ts
1 passed (7.9s)
```

Скриншоты:

- `docs/tasks/sso-audit-backlog/screenshots/01-session-503-user-preserved.png` — после входа `/auth/me` вернул 503: баннер «Сервис временно недоступен (503). Сессия сохранена», пользователь `resilience_admin` остаётся в оболочке.
- `docs/tasks/sso-audit-backlog/screenshots/02-session-retry-restored.png` — после «Повторить» `/auth/me` вернул 200 без перезагрузки документа; баннер скрыт, профиль и пользователь на месте.

## Контракты и документация

- `tests/test_documented_api_contract.py` — PASS (маршруты OpenAPI совпадают с `docs/api-routes.json` и `docs/api.md`).
- `tests/test_documentation_migration_head.py` — PASS: Alembic head == `database_policy.SCHEMA_REVISION` == `0017_canonical_email_uniqueness`; активные упоминания head в README/operations/02/data-model/releases/migration совпадают; `alembic upgrade head` присутствует в активных разделах.
- Исторические разделы помечены как история и не переписывают прежние даты/ревизии.

## Ограничения

- Hosted CI, merge, release, deploy и production не запускались/не изменялись.
- Полный `pytest tests/` локально не прогонялся из-за длительности Argon2/PG на нагруженной Windows-машине; выполнены перечисленные выше связанные unit/PG-регрессии; полный CI-прогон остаётся следующим шагом review.
- `scripts/check_secret_scan.py --self-test`: 148 candidates, 4 new — только pre-existing `.agent-context/audit-state.json`/`manifest.json`, относящиеся к baseline/open PR #72; новые файлы этапа не дают находок. Baseline не изменялся.
- Все проверки относятся к code commit `68aeacd2841bfb9465ae9f16fa493dccabbd100c` и последующему accounting/docs commit; hosted CI на новом HEAD не запускался.
