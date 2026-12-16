# Карта репозитория

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · 547 файлов в индексе.

## Верхний уровень

| Путь | Назначение |
| --- | --- |
| `backend/` | FastAPI-приложение, Alembic-миграции, Dockerfile, `pyproject.toml` |
| `frontend/` | React/TypeScript SPA, nginx-конфиги, Playwright E2E, Dockerfile |
| `packages/python-sdk/` | Python SDK `alxprgs-sso` (публикуемый пакет) |
| `examples/` | Демо RP: `client1`, `client2`, `demo_app.py`, `demo_sessions.py`, `step_up_rp.py` |
| `deploy/` | nginx-шаблоны, EC2 bootstrap/compose/ssoctl, PostgreSQL init-роли, GH Actions CD-шаблон |
| `scripts/` | Эксплуатация, сборка, проверки, backup/restore, release |
| `tests/` | pytest: unit + `tests/integration` (PostgreSQL)
| `docs/` | ЕСПД-комплект, ADR (38), аудит, план/статус/журнал, тестовые методики |
| `.github/workflows/` | `ci.yml`, `cd.yml`, `release.yml` (Actions закреплены полными SHA) |
| `AGENTS.md` | Корневые правила агентов (единственный корневой файл правил) |

## Backend (`backend/app`)

| Модуль | Ответственность |
| --- | --- |
| `main.py` | Фабрика приложения, middleware, обработчики ошибок, health/readiness, discovery, JWKS |
| `config.py` | Pydantic Settings, валидация production-конфигурации и инвариантов флагов |
| `database.py` | Async engine/session (`psycopg`), `get_db`, `Base`/`TimestampedBase` |
| `api/` | `auth.py`, `oidc.py`, `mfa.py`, `admin.py`, `privacy.py`, `profile.py`, `reauthentication.py`, `step_up.py`, `deps.py` |
| `services/` | Сценарии: `auth_service`, `oidc_service`, `mfa_service`, `admin_service`, `privacy_service`, `registration_service`, `step_up_service`, `session_assurance`, `security_state`, `audit_service`, `denied_audit`, ... |
| `core/` | `security` (Argon2, JWT, JWKS, PKCE), `token_*` (профили claims), `rbac`, `rate_limit`, `urls`, `client_auth`, `key_material`, `body_limit`, `diagnostics`, `privacy`, `exceptions` |
| `models/` | SQLAlchemy: `user`, `session`, `oidc`, `mfa`, `authentication`, `privacy`, `registration`, `step_up`, `audit`, `notification`, `system` |
| `schemas/` | Pydantic-контракты API |
| `cli/` | `bootstrap_admin.py`, `admin_recovery.py` |

## Frontend (`frontend/src`)

| Путь | Ответственность |
| --- | --- |
| `App.tsx` | Маршруты, gating по серверному состоянию |
| `api/client.ts` | Типизированный API-клиент, CSRF, reauth retry, session-read grant |
| `context/AuthContext.tsx` | Загрузка `/me` и capabilities |
| `routing/gates.ts` | Приоритеты password → login → deletion → legal → application |
| `pages/` | `LoginPage`, `RegisterPage`, `VerifyEmailPage`, `LegalPage`, `AccountDeletionPage`, `ForcedPasswordPage`, `StepUpPage`, `DashboardPage`, `AdminPage`, `AdminMfaPage` |
| `features/account`, `features/admin` | Контроллеры личного кабинета и админки |
| `components/`, `utils/`, `telemetry/` | UI-примитивы, security-утилиты, Sentry-интеграция |

## Тесты

- `tests/test_*.py` — unit/интеграционные с маркером; PostgreSQL-тесты в `tests/integration/*_pg.py`.
- `frontend/e2e/*.spec.ts` и `frontend/src/**/*.test.tsx` — Playwright и Vitest.
- `packages/python-sdk/tests/` — тесты SDK.
- Требуют выделенной PostgreSQL и `TEST_DATABASE_URL`; маркер создаётся `scripts.init_fresh_ci_test_marker`.

## Точки входа

- Backend: `uvicorn app.main:app` (`backend/Dockerfile`).
- Frontend: `nginx` (`frontend/Dockerfile`), статика `dist`.
- SDK: `alxprgs_sso.SSOClient` (`packages/python-sdk/alxprgs_sso/__init__.py`).
- Миграции: `cd backend && alembic upgrade head`.
- Локальный запуск: `start.ps1` (Windows), `start.sh` (Linux/macOS).

## Устаревание

Карта устаревает при добавлении/удалении модулей, роутеров, миграций или изменении структуры пакетов.
