# SSO Audit Backlog — этап 1/5 (Issues #48, #49, #50, #51, #57)

Ветка: `new/sso-audit-backlog` от актуального `origin/main` `ad327dfb4fb1519a1e41c4e9dd23bde0b038550e`; реализация — commit `68aeacd2841bfb9465ae9f16fa493dccabbd100c`; накопительный Draft PR — https://github.com/alxprgstech/sso/pull/74.
Этап 1 закрывает пять Issues аудита; остальные Issues накопительного Draft PR (#45, #47–#70) остаются на следующие этапы.

## Матрица приёмки этапа 1

| Issue | Критерий | Статус | Доказательства |
| --- | --- | --- | --- |
| #49 | Синтетический `OperationalError` на `/api/v1/auth/me` и регистрации → JSON `503`, не plain-text `500` | выполнено | `tests/test_database_unavailable.py`; ответ `{"error":"service_unavailable","detail":"..."}` + `Retry-After: 2` |
| #49 | `IntegrityError` по-прежнему `409`; programming/data errors не маскируются | выполнено | `test_integrity_error_still_returns_safe_409`, `test_programming_and_data_errors_are_not_masked_as_503` |
| #49 | В ответе и логах нет SQL, DSN, роли БД и текста исключения | выполнено | оценка `assert_safe_error_body` + allowlisted `SafeFormatter` в unit-тесте; `database_request/database_unavailable` без деталей |
| #49 | После восстановления БД запросы проходят без перезапуска процесса | выполнено | `tests/integration/test_database_unavailable_recovery_pg.py` (реальный отказ psycopg → 503, затем 200 с тем же cookie) |
| #49 | `/health/ready` и `/health/identity` сохраняют свои 503-контракты | выполнено | `test_health_routes_keep_their_own_503_contracts` |
| #49 | Regression test с реальным `AsyncSession`-отказом | выполнено | `test_database_unavailable_recovery_pg.py`; ADR-0040 |
| #48 | При 503/500/network текущий `user` сохраняется, показывается повторяемая ошибка | выполнено | `frontend/src/context/AuthContext.component.test.tsx` (503/500-класс, `TypeError`), `App.component.test.tsx` [503 → retry] |
| #48 | При 401 пользователь сбрасывается | выполнено | `AuthContext.component.test.tsx` («clears the user only on an explicit 401») |
| #48 | Повторный запрос после восстановления API возвращает интерфейс без полной перезагрузки | выполнено | `App.component.test.tsx` retry без remount; Playwright `e2e/session-resilience.spec.ts` с маркером `same-document` |
| #48 | Component/unit тест на 503 vs 401 | выполнено | 6 новых component-тестов; полный `npm run test:components` — 85 passed |
| #48 | UI-скриншоты | выполнено | `docs/tasks/sso-audit-backlog/screenshots/01-session-503-user-preserved.png`, `02-session-retry-restored.png` (реальный Chromium, mocked API) |
| #50 | Вход по email работает при любом регистре и длине до 255 | выполнено | `tests/integration/test_email_identity_canonical_pg.py` (255-символьный mixed-case email + padded uppercase), `test_identity_and_limits.py` |
| #50 | Нельзя создать двух пользователей с email, отличающимся только регистром; bootstrap нормализует | выполнено | PG-тесты admin create/update/duplicate `IntegrityError`, bootstrap mixed-case + collision; уникальный индекс `uq_users_email_lower` |
| #50 | Анонимный запрос подтверждения при аномальных дубликатах возвращает нейтральный ответ, не 500 | выполнено | `tests/test_email_request_duplicates.py` (direct + TestClient `/api/v1/mfa/email/request` → 200) |
| #50 | Лимиты логина применяются к канонической идентичности | выполнено | `LoginRequest` strip + max 255; frontend `LoginPage` `maxLength=255`; `test_identity_and_limits.py` |
| #50 | PostgreSQL/unit регрессии на все четыре пункта | выполнено | `test_email_identity_canonical_pg.py`, `test_canonical_email_migration_pg.py`, `test_email_request_duplicates.py`, `test_identity_and_limits.py`; ADR-0041 |
| #50 | Сохранена регистрозависимость username | выполнено | PG-тест: `casesensitiveuser` → 401, `CaseSensitiveUser` → 200; username не нормализуется в lower |
| #50 | Миграция проверяет коллизии без автоматического слияния/удаления | выполнено | `0017_canonical_email_uniqueness.py` + `test_canonical_email_migration_pg.py` + ручной прогон на existing/collision БД (см. `evidence.md`) |
| #51 | Все четыре сценария дают 422/доменную ошибку, не 500 | выполнено | `test_identity_and_limits.py`: redirect URI 629→422, passkey name 129→422, role 51→422, email 256→422 (на границе 512/128/50/255 приняты) |
| #51 | Граничные валидные значения 512/128/50/255 принимаются | выполнено | те же тесты; константы `core/limits.py` совпадают с колонками моделей |
| #51 | API-контракты и frontend-лимиты согласованы | выполнено | `LoginPage` 255, passkey name input 128, admin redirect URI client validation 512; `test_documented_api_contract.py` |
| #57 | Ни один действующий раздел README/operations/02/data-model/releases не называет 0010/0015 текущим head | выполнено | `tests/test_documentation_migration_head.py` + актуализация документов на `0017_canonical_email_uniqueness` |
| #57 | `alembic upgrade head` остаётся основной командой | выполнено | активные разделы README/operations/migration содержат `alembic upgrade head`; docs-check проверяет это |
| #57 | Исторические разделы явно помечены | выполнено | README, releases, migration, operations (исторические пометки), `data-model` historical range |
| #57 | docs-check сверяет упоминания с `database_policy.SCHEMA_REVISION` | выполнено | `test_documentation_migration_head.py`: Alembic head == `SCHEMA_REVISION` и активные head-паттерны совпадают |

## Изменённые области

- Backend: `app/main.py`, `app/database.py`, `app/core/diagnostics.py`, `app/core/limits.py`, `app/core/identity.py`, `app/core/database_policy.py`, модели/схемы/сервисы identity/admin/bootstrap/registration/mfa/privacy, миграция `0017_canonical_email_uniqueness`.
- Frontend: `context/AuthContext.tsx`, `components/SessionNotice.tsx`, `App.tsx`, `index.css`, лимиты `LoginPage`/`AccountSections`/`useAdminController`, тесты, Playwright spec.
- Документация: `docs/adr/0040-*`, `docs/adr/0041-*`, `docs/api.md`, `docs/security.md`, `docs/frontend.md`, `docs/data-model.md`, `docs/privacy.md`, `docs/migration.md`, `docs/operations.md`, `docs/releases.md`, `docs/02-program-description.md`, `README.md`, `CHANGELOG.md`, `.agent-context/`.
- CI/runners: новый Playwright spec добавлен в `ci.yml` default-off набор, `scripts/run_e2e_suite.py` и policy-тест.

## Ограничения и следующий шаг

- Полный hosted CI, merge, release и production не запускались и не выполнялись по условиям задачи.
- Playwright-скриншоты сняты на реальном Chromium против production build SPA с детерминированными API-fixture (не real backend); сквозные backend/UI сценарии покрыты отдельными PG и существующими E2E наборами.
- Локально на Windows полный PostgreSQL suite очень медленный из-за Argon2/нагрузки окружения; выполнены целевые и относящиеся PG-тесты + новые регрессии; CI должен выполнить полный набор.
- `scripts/check_secret_scan.py --self-test` показывает 4 pre-existing кандидата в `.agent-context/audit-state.json` и `.agent-context/manifest.json` (плюс baseline-долг PR #72); новые файлы этапа очищены inline allowlist-комментариями. `.secrets.baseline`, чужие PR #44/#72/#73 и их файлы не изменялись.
- Этап 2 продолжает остальные Issues накопительного Draft PR; следующие шаги — review этапа 1, зелёный hosted CI после push и последовательное закрытие оставшихся Issues.
