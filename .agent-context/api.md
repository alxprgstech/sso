# API

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: HTTP-контракты.
> Ключевые файлы: `backend/app/api/*.py`, `backend/app/main.py`, `backend/app/schemas/*.py`, `docs/api.md`, `docs/api-routes.json`.

## Служебные и OIDC

| Метод | Путь | Примечание |
| --- | --- | --- |
| GET | `/health/live` | liveness, всегда 200 |
| GET | `/health/ready` | 200/503 по PostgreSQL, timeout 2 с |
| GET | `/health/identity` | readiness + build SHA (40 hex) или 503 |
| GET | `/.well-known/openid-configuration` | Discovery |
| GET | `/.well-known/jwks.json` | Активный + непросроченные прошлые ключи |
| GET | `/oauth/client-context` | Имя клиента и origin зарегистрированного redirect URI |
| GET | `/oauth/authorize` | Code flow + PKCE S256 |
| POST | `/oauth/token` | `authorization_code`, `refresh_token` |
| GET/POST | `/oauth/userinfo` | Только Bearer access token |
| POST | `/oauth/revoke` | RFC 7009 (refresh grants) |
| GET/POST | `/oauth/logout` | RP-initiated logout; GET с активной сессией без hint показывает HTML-подтверждение |

## Аутентификация (`/api/v1/auth`)

`POST /register`, `POST /register/confirm-code`, `POST /register/confirm-link`, `POST /register/preview-link`, `POST /register/resend`, `POST /register/confirm-gmail`, `POST /login`, `POST /logout`, `GET /me`, `POST /change-password`, `POST /session/elevate`, `POST /session/elevate/passkey/options`, `GET /sessions`, `DELETE /sessions/{id}`, `DELETE /sessions`, `GET /capabilities`, `GET /telemetry-config`.

## MFA (`/api/v1/mfa`)

- TOTP: `POST /totp/setup`, `POST /totp/confirm`, `POST /totp/verify` (login step 2), `DELETE /totp`.
- Recovery: `POST /recovery-codes/generate`, `POST /recovery-codes/verify` (login step 2).
- Passkey: `POST /passkey/register/options|verify`, `POST /passkey/auth/options|verify`, `GET /passkey/credentials`, `DELETE /passkey/credentials/{id}`.
- Email: `POST /email/request|confirm|confirm-code`.

## Администрирование (`/api/v1/admin`)

`GET/POST /users`, `GET/PATCH /users/{id}`, `POST /users/{id}/sessions/revoke`, `GET/POST /clients`, `POST /clients/{id}/rotate-secret`, `PATCH /clients/{id}/step-up`, `DELETE /clients/{id}`, `GET /audit`, `GET /audit/export`, `GET /system/status`, `POST /system/registration-mode`.

Требуют живую сессию, RBAC и admin assurance; мутации дополнительно `X-Reauthentication`.

## Privacy

`GET /api/v1/legal/documents`, `POST /api/v1/auth/legal-acceptance`, `GET /api/v1/auth/account-deletion`, `POST .../reauthenticate`, `POST .../confirm-factor`, `POST/DELETE /api/v1/auth/account-deletion`.

## Reauthentication

`POST /api/v1/auth/reauthentication`, `POST /api/v1/auth/reauthentication/factor` (CSRF обязателен).

## External step-up (`/api/v1/step-up`)

`POST /requests` (confidential client auth), `GET /requests/{token}` (cookie+сессия), `POST /requests/{token}/passkey/options|verify|deny` (cookie+CSRF), `POST /redeem` (confidential client auth).

## Контрактные инварианты

- OAuth-endpoints не отражают payload и возвращают `{"error", "error_description"}`; остальные API — `{"error", "detail"}` или `{"detail"}`.
- Cookie-auth мутации требуют `X-CSRF-Token` и exact Origin (кроме GET-навигации OIDC).
- Bearer-токены принимаются только на `/oauth/userinfo` (access token).
- Дублирующиеся query/form-параметры на `/oauth/*` отклоняются (400).
- Ответы `/oauth/*`, `/api/v1/step-up/*`, `/health/*` — `no-store`.

## Замечания

- `response_mode` не валидируется (поддерживается только `query`).
- `/oauth/client-context` раскрывает имя клиента любому, кто знает client_id и зарегистрированный redirect URI (в том числе неизвестному redirect origin).
- Юридические тексты и `llms.txt` расходятся с default-on MFA (см. Issue #56 и legal-based findings).
