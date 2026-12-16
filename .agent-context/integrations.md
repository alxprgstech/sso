# Интеграции и потребители

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: SDK, примеры, внешние системы.
> Ключевые файлы: `packages/python-sdk/`, `examples/`, `docs/sdk.md`, `docs/06-programmer-guide.md`.

## Внутри репозитория

| Потребитель | Как интегрируется |
| --- | --- |
| `examples/client1`, `client2` | FastAPI demo на `SSOClient.start_authorization`/`handle_web_callback`, локальная серверная сессия (in-memory, один worker) |
| `examples/step_up_rp.py` | Полный step-up цикл: challenge → hosted подтверждение → redemption → проверка `StepUpProof` |
| `examples/demo_app.py` | Общий каркас демо-RP |
| `frontend` | Прямой HTTP к backend (cookie+CSRF), без SDK |

## Python SDK (`alxprgs-sso` 0.3.0)

- Расположение: `packages/python-sdk`; публичной публикации нет (закрытый проект).
- Зависимости: `httpx`, `pyjwt[crypto]`, `pydantic`; extra `fastapi`.
- Публичный API: `SSOClient` (JWKS, токены, authorize/callback, refresh, revoke, logout, step-up), `UserClaims`, `TokenResponse`, `WebSessionInfo`, step-up модели, `alxprgs_sso.fastapi.SSOFastAPISecurity` (`get_current_user`, `require_role`, `require_scope`).
- Не импортирует `app.*` сервера; валидаторы claims скопированы в пакет (риск дрейфа, см. proposals/sdk/common-contract.md).
- Конфигурация: `server_url`, `client_id`, `client_secret`, `expected_issuer`, `expected_audience`, `jwks_cache_ttl_seconds`, `max_stale_seconds`, `transport_profile`; `verify_ssl` обязан быть True.
- Синхронные методы `verify_*`/`get_jwks` используют sync httpx; `handle_web_callback` асинхронный, но вызывает sync-проверку (блокировка event loop).

## Внешние интеграции (по коду)

- **Email**: SMTP (default), Amazon SES API v2 Raw MIME, Resend HTTP API; outbox уведомлений безопасности.
- **Google**: проверка Gmail action JWT по публичным ключам `https://www.googleapis.com/oauth2/v3/certs` (фиксированный URL, bounded cache).
- **Sentry**: опционально backend/frontend, EU-проекты по документации.
- **PostgreSQL**: единственная БД.
- **1Password**: только подпись коммитов в рабочем процессе (не в коде); см. `AGENTS.md`.

## Внешние потребители экосистемы

Упомянуты в задании/документации: MP Ryazanskiy, ALXPRGS Code Agent, CTL. Их код вне этого репозитория; в этой сессии их закрытые материалы не читались. Публичный контракт, на который они опираются: OIDC discovery, JWKS, authorization code + PKCE, UserInfo, revoke, logout, external step-up, Python SDK.

## Нестандартные расширения SSO поверх OIDC

1. `amr`/`acr` с assurance-фильтрацией admin-роли.
2. `security_revision` и отзыв grants при изменении безопасности.
3. External transaction step-up (`/api/v1/step-up/*` + proof JWT).
4. Внутренний `X-Reauthentication` proof (только для SSO-фронтенда, не для внешних RP).
5. Session-read grant для просмотра сессий.
6. Регистрация с browser-binding и email proof.
7. Политика удаления аккаунта с ограниченной сессией.

## Связанные документы

[proposals/sdk/README.md](proposals/sdk/README.md) · [oauth-oidc.md](oauth-oidc.md) · [step-up.md](step-up.md) · [api.md](api.md)
