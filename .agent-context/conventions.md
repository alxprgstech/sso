# Соглашения кода и документации

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: стиль, именование, структура.
> Источник истины: `AGENTS.md`, `docs/agent-policies.md`, `ruff.toml`, `mypy.ini`, `frontend/eslint.config.js`, `frontend/tsconfig*.json`.

## Общие

- Язык документации и PR — русский; имена сущностей/кода — английский.
- Версия продукта — SemVer, единый источник `VERSION` (0.3.0) для backend/frontend/SDK.
- Ветки: `new/<задача>`; в этой сессии — `agent/comprehensive-sso-context-audit`.
- Один корневой файл правил `AGENTS.md`; тематические правила в `docs/agent-policies.md`.

## Backend (Python)

- Python 3.11+ (образ 3.13), SrcLayout: `backend/app`.
- Ruff: line-length и правила в `ruff.toml`; mypy с `--ignore-missing-imports` для SDK/backend.
- Слои: `api` → `services` → `core`/`models`; приватные зависимости БД через `get_db`.
- Явные Pydantic-схемы (часто `extra="forbid"` там, где вход чувствителен).
- Транзакции: сервис владеет commit, если не указано `commit=False`; блокировки через helper-функции.
- Ошибки: доменные исключения (`AuthenticationException`, `AuthorizationException`, `OAuthErrorException`, `StepUpError`), не «голые» 500.
- Секреты/токены в строках логов и аудита запрещены.

## Frontend (TypeScript/React)

- Функциональные компоненты, явные типы API (`types/api.ts`), Tailwind-классы и дизайн-токены.
- Доступность: focus management, ARIA, reduced motion.
- API-доступ только через `api` клиент (CSRF/reauth обрабатываются централизованно).

## Тесты

- pytest: маркер `postgres` для интеграционных; фикстуры в `tests/conftest.py`, helpers для MFA/WebAuthn/email.
- Frontend: Vitest + Testing Library; E2E Playwright.
- Не ослаблять проверки безопасности ради зелёного результата (жёсткое правило проекта).

## Документация

- `docs/` по профилю ЕСПД (`docs/standards-profile.md`); каждый документ имеет область, ограничения и ссылки.
- Состояние — `docs/status.md`, задачи/ID — `docs/plan.md`, хронология — `docs/worklog.md`; `.agent-context/` дополняет их, не дублирует.

## Git

- Коммиты атомарные; подпись через 1Password, force push запрещён.
