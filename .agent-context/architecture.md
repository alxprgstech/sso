# Архитектура ALXPRGS SSO

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` (main, 2026-12-04) · Проверено: 2026-12-16 · Область: общая архитектура и границы доверия.
> Источник истины для версии: `VERSION` (0.3.0). Требования: `docs/01-technical-specification.md`, `AGENTS.md`.

## Компоненты

| Компонент | Расположение | Роль |
| --- | --- | --- |
| Backend | `backend/app` | FastAPI: OAuth 2.0/OIDC Provider, API аутентификации, MFA, администрирования, privacy |
| Frontend | `frontend/src` | React 18 + TypeScript + Vite SPA; отдельный nginx-контейнер |
| PostgreSQL | `backend/alembic` | Единственное хранилище состояния (17 миграций, head `0017_canonical_email_uniqueness`) |
| Python SDK | `packages/python-sdk` | `alxprgs-sso`: OIDC-клиент и FastAPI-интеграция |
| Deployment | `deploy/`, `.github/workflows/` | Docker Compose (локально), EC2 + systemd/nginx (production), GitHub Actions CI/CD |

## Топология

```
Browser → nginx (frontend container, :8080/:3000 или host nginx :443 на EC2)
        → FastAPI backend (:8000, только loopback на EC2)
        → PostgreSQL (:5432, internal network, не публикуется)
```

- Локально: `docker-compose.yml`, публикуется только `127.0.0.1:3000` (frontend). Backend/DB недоступны с хоста.
- Production: `deploy/ec2/`; host nginx терминирует TLS, `127.0.0.1:8000` — backend, БД в internal сети.
- Backend запускается `uvicorn ... --no-proxy-headers`: заголовки пересылки разбирает только `get_client_ip` с `TRUSTED_PROXIES`.

## Границы доверия

1. **Сервер SSO (backend + PostgreSQL)** — единственный источник решений о безопасности: роли, MFA-assurance, сессии, одноразовость.
2. **Frontend** недоверен: отображает состояние, но не принимает security-решений. Server-side RBAC/assurance обязателен (`require_admin_user`).
3. **RP (клиентское приложение)** недоверенно: получает только подписанные токены; его redirect URI, scope, step-up policy регистрируются администратором.
4. **Браузер** недоверен: cookies HttpOnly, CSRF-заголовок + exact Origin, PKCE/state/nonce.
5. **Reverse proxy** доверен только по точному адресу из `TRUSTED_PROXIES`; входящие forwarding-заголовки перезаписываются.

## Слои backend

`app/api/*` (HTTP-маршруты и зависимости) → `app/services/*` (сценарии, транзакции, блокировки) → `app/core/*` (криптография, JWT-профили, RBAC, rate limit, URL-политика) → `app/models/*` (SQLAlchemy 2.0) → PostgreSQL.

Инварианты слоёв:
- Блокировки: сначала строка `users` (`lock_user`), затем связанные строки (`sessions`, `refresh_tokens`, `authorization_codes`, ...). Единый порядок во всех сервисах.
- Секреты (токены, коды, refresh) хранятся только как SHA-256/HMAC-хеши; TOTP-секрет — Fernet.
- Одноразовость гарантируется строкой БД под `FOR UPDATE` либо атомарным `UPDATE ... RETURNING`, а не предварительным SELECT.
- `security_revision` пользователя инвалидирует сессии, коды и refresh-токены при критических изменениях.

## Ключевые инварианты

1. Authorization Code + обязательный PKCE S256; точный redirect URI; code одноразовый, TTL 60 с.
2. Access/ID Token — RS256, `token_use` различает типы; ID Token нельзя использовать как access token.
3. Refresh-токены ротируются; повторное использование отзывает семейство.
4. `Session.mfa_verified`/`mfa_method`/`amr` пишет только сервер после реальной проверки фактора; `auth_time`/cookie/поля клиента не считаются доказательством MFA.
5. Административные API требуют живую сессию + RBAC + assurance; admin-роль не попадает в OIDC grant без assurance.
6. MFA-факторы и email-подтверждение включены по умолчанию; явный `false` — аварийный режим, не bypass для настроенного фактора.

## Связанные документы

[backend.md](backend.md) · [frontend.md](frontend.md) · [database.md](database.md) · [oauth-oidc.md](oauth-oidc.md) · [security.md](security.md) · [deployment.md](deployment.md) · [repository-map.md](repository-map.md)

## Неопределённости и устаревание

- Внешняя production-инфраструктура (DNS, TLS, IAM, SES) кодом не подтверждается; см. `docs/security.md`.
- Документ устаревает при изменении состава сервисов, миграций, топологии или границ доверия.
