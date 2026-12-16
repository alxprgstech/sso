# Тестирование

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: тестовый стенд и покрытие.
> Ключевые документы: `docs/testing/README.md`, `docs/03-test-procedure.md`, `pytest.ini`, `frontend/package.json`.

## Backend (pytest)

- Требуется выделенная PostgreSQL и `TEST_DATABASE_URL`; маркер создаётся `python -m scripts.init_fresh_ci_test_marker`; guard — `tests/db_guard.py`.
- Unit: `tests/test_*.py`. PostgreSQL: `tests/integration/*_pg.py` (маркер `postgres`).
- Основные области: OIDC-протокол, PKCE/redirect/replay, refresh rotation, MFA/Passkey/WebAuthn, recovery, admin RBAC/assurance, reauth/step-up, registration/pending, privacy/deletion, rate limits и конкурентность, миграционный drift, security revision, password timing.
- Запуск в этой сессии не выполнялся: зависимости (FastAPI/SQLAlchemy и др.) в окружении не установлены, PostgreSQL-стенд не поднят. Выполнена только синтаксическая проверка `compileall`.

## Frontend

- Vitest unit/component (`npm test`, `npm run test:components`), ESLint, `typecheck`, `typecheck:tests`, production build.
- Playwright E2E: вход/выход, два клиента, протокол, passkey, TOTP, step-up, privacy, телеметрия, CSP, внешний вид; конфигурации `playwright*.config.ts`.

## SDK

- `packages/python-sdk/tests/`: изоляция от сервера, transport policy, step-up.
- Корневые `tests/test_python_sdk.py`, `tests/test_sdk_freshness_and_jwks.py`: контракт и JWKS-кэш.
- Сборка wheel/sdist и установка в чистую venv проверяется в CI.

## CI-профили

- Default-on: `pytest tests/` с включёнными MFA-флагами.
- Explicit-disabled: адресные тесты 404/fail-closed.
- MFA-профиль: `test_mfa_features.py`, email/passkey/rate-limit integration.
- E2E: два backend-профиля (default-off и enabled) + Playwright.

## Пробелы покрытия (наблюдение)

- Нет тестов на UserInfo audience, на `response_mode`, на admin PATCH-ответ после смены ролей (есть ли regression?), на сбой аудита после выпуска токенов (Issue #54 требует regression).
- Нет нагрузочных тестов в репозитории (только overnight stability runner).
- Windows-специфичные тесты существуют (`test_windows_native_encoding.py`).

## Локальные команды (проверять применимость)

```powershell
# backend (нужны зависимости и PostgreSQL)
python -m pytest tests/ -v
# frontend
cd frontend; npm ci; npm run lint; npm run typecheck; npm test; npm run test:components; npm run build
```
