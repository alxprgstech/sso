# Backend

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: FastAPI-приложение.
> Ключевые файлы: `backend/app/main.py`, `config.py`, `database.py`, `api/*`, `services/*`, `core/*`.

## Запуск и middleware

- `uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers`; образ `python:3.13.18-alpine3.24`, пользователь 10001, read-only FS, healthcheck `wget /health/live`.
- Порядок middleware в `main.py`: `BodyLimitMiddleware` (64 KiB, 10 с receive) → `TrustedHostMiddleware` (только production) → CORS (`allow_origins=[FRONTEND_URL]`, credentials) → correlation/security-headers middleware.
- CORS: один точный origin, методы GET/POST/PUT/DELETE/PATCH/OPTIONS, expose `X-Request-ID`, `X-CSRF-Token`. CSP задаётся nginx, не backend.
- `X-Request-ID` принимается только как canonical UUID, иначе генерируется новый.
- `/oauth/*`, `/api/v1/step-up/*`, `/health/*` получают `Cache-Control: no-store`.
- Sentry route table регистрируется только при активной телеметрии (связано с Issue #53).

## Обработчики ошибок (`main.py`)

| Исключение | Ответ |
| --- | --- |
| `IntegrityError` | 409 `{"error":"conflict"}` без имени ограничения/SQL |
| `FeatureDisabledException` | 404 `feature_disabled` |
| `AuthenticationException` | 401 из `detail`, заголовки сохраняются (`Retry-After`) |
| `AuthorizationException` | 403 |
| `StepUpError` | стабильный `{"error", "detail"}` |
| `OAuthErrorException` | OAuth-формат; 401 с `WWW-Authenticate` |
| `RequestValidationError` | `/oauth/*` → 400 OAuth-ошибка; иначе 422 без отражения payload |
| `StarletteHTTPException` | `/oauth/*` → OAuth-формат; иначе `{"detail": ...}` |

## API-роутеры

| Роутер | Префикс | Ключевые зависимости |
| --- | --- | --- |
| `api/auth.py` | `/api/v1/auth` | reauth для чувствительных действий; регистрация, login, logout, me, change-password, elevate, sessions |
| `api/oidc.py` | `/oauth` | запрет дублирующихся параметров, rate limit; authorize/token/userinfo/revoke/logout/client-context |
| `api/mfa.py` | `/api/v1/mfa` | feature gates, rate limit, reauth; TOTP, recovery, passkey, email |
| `api/admin.py` | `/api/v1/admin` | `require_admin_user` + reauth; users, clients, audit, system |
| `api/privacy.py` | без префикса | legal documents, acceptance, deletion lifecycle |
| `api/reauthentication.py` | `/api/v1/auth/reauthentication` | CSRF; выдача/подтверждение proof |
| `api/step_up.py` | `/api/v1/step-up` | feature gate; внешний step-up |
| `main.py` | `/health`, `/.well-known` | live/ready/identity, discovery, JWKS |

## Зависимости (`api/deps.py`)

- `get_current_session`: cookie → SHA-256 → блокировка пользователя → блокировка сессии → проверка `security_revision`, absolute/idle TTL → обновление `last_activity_at` (commit) → кэш в `request.state`.
- `get_current_user`: кэшированный пользователь, проверка `is_active`, `require_account_access`, ограничения purpose (`password_change`, `admin_mfa_enrollment`, `deletion_management`), `require_access` (согласия/удаление).
- `require_admin_user`: RBAC (`is_superuser` или роль `admin`) + `admin_access_allowed` (assurance при `REQUIRE_ADMIN_MFA`).
- `verify_csrf`: HMAC-SHA256(session_id, `SESSION_SECRET_KEY`) против `X-CSRF-Token` для POST/PUT/DELETE/PATCH.
- `validate_cookie_origin`: exact Origin/Referer для cookie-auth; исключения только GET `/oauth/authorize`, `/oauth/logout`.
- `require_recent_reauthentication`: для `sensitive_action` требует `X-Reauthentication` proof; проверяет feature gates до сессии.
- `limit_security_endpoint`: распределённые квоты `/oauth/token`, `/oauth/revoke` (30/60 с на IP) и MFA-эндпоинтов (40/60 с на IP).

## Конфигурация (`config.py`)

- Production-инварианты: HTTPS issuer для всех внешних URL, `__Host-` cookie, отключённый DEBUG, непустой RSA-ключ и явный `kid`, не-default `SESSION_SECRET_KEY`/`TOTP_ENCRYPTION_KEY`, SMTP STARTTLS, границы TTL, `WEBAUTHN_RP_ID == issuer host`.
- `FEATURE_EMAIL_VERIFICATION_ENABLED=false` отвергается.
- Recovery codes требуют хотя бы один MFA-фактор; `REQUIRE_ADMIN_MFA` требует доступный фактор.
- `TRUSTED_PROXIES`: список IP/CIDR (до 16), wildcard `0.0.0.0/0` запрещён.
- В dev/testing допустимы ephemeral RSA и dev-секреты (с явной валидацией только в production).

## Наблюдения для аудита

- `SystemService.get_or_create_configuration` может выполнять запись/commit из GET (`/capabilities`).
- `get_current_session` делает commit на каждый аутентифицированный запрос (обновление `last_activity_at`).
- Ошибки БД в обработчиках не перехватываются в `main.py` → plain-text 500 (Issue #49).
- Доступ-лог зависит от Sentry-таблицы маршрутов (Issue #53).

## Связанные документы

[api.md](api.md) · [database.md](database.md) · [oauth-oidc.md](oauth-oidc.md) · [authentication.md](authentication.md) · [security.md](security.md)
