# External step-up

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: cross-application transaction authorization.
> Ключевые файлы: `backend/app/services/step_up_service.py`, `step_up_policy.py`, `backend/app/api/step_up.py`, `backend/app/models/step_up.py`, `backend/app/schemas/step_up.py`, `packages/python-sdk/alxprgs_sso/client.py`, `examples/step_up_rp.py`.

## Назначение

RP backend просит SSO подтвердить одну конкретную операцию пользователя. Браузер проходит hosted-подтверждение на SSO origin, после чего RP backend погашает одноразовый код с PKCE и получает короткоживущий JWT `external_step_up_proof` (не access/ID token).

## Поток

1. `POST /api/v1/step-up/requests` (Basic client auth, confidential + `step_up_enabled`): RP передаёт `subject`, `action`, `payload_hash`, `description`, `assurance`, `redirect_uri`, `state`, `nonce`, `code_challenge(S256)`, `ttl_seconds`.
2. Сервер проверяет клиентскую политику (уровень, действие, TTL ≤ min(300, client TTL)), redirect URI, rate limits (source/client/subject), пользователя, наличие планов assurance, лимиты pending (per user/client). Создаёт `external_step_up_requests` + аудит.
3. Браузер открывает `{FRONTEND_URL}/step-up/{request_token}`; фронтенд вызывает `GET /api/v1/step-up/requests/{token}` (cookie-сессия SSO). Первое обращение привязывает запрос к сессии.
4. Пользователь проходит факторы плана (password → TOTP/Passkey) через `POST .../verify` (CSRF). Для Passkey предварительно `POST .../passkey/options`.
5. По завершении плана сервер помечает `approved`, создаёт одноразовый `proof_token_hash`, возвращает redirect с `code`, `state`, `iss` (RFC 9207).
6. RP backend: `POST /api/v1/step-up/redeem` (Basic auth) с `code`, `code_verifier`, `redirect_uri` → атомарное погашение, выпуск proof JWT.

## Уровни assurance (`step_up_policy`)

| Уровень | Допустимые планы |
| --- | --- |
| `reauth_basic` | password; passkey |
| `reauth_mfa` | passkey; password+TOTP |
| `reauth_password_mfa` | password+TOTP; password+passkey |
| `reauth_strict` | password+passkey |

Recovery codes не участвуют. `available_factors` учитывает только включённые и подтверждённые факторы.

## Инварианты и проверки при redemption

- Клиент confidential + `step_up_enabled`; redirect точно зарегистрирован.
- Request не истёк, не consumed/replayed, привязан к тому же клиенту и redirect.
- PKCE S256 проверяется.
- Policy клиента всё ещё разрешает action/assurance.
- Пользователь активен, не удаляется, доступ разрешён, `security_revision` не изменился.
- Привязанная SSO-сессия жива (expiry, idle, ревизия).
- План удовлетворён (свежие отметки verified methods).
- Proof: `iss`, `aud=client_id`, `token_use`, `transaction_id`, `action`, `payload_hash`, `acr`, `amr`, `nonce`, `auth_time`, `security_revision`, `jti`.
- Повторное погашение: обнаружение replay по `consumed_at` → 409 `proof_replayed` + аудит.

## Ограничения

- Proof — доказательство на короткий TTL; RP обязан проверять его вместе со своим action state; offline JWT после redemption не переотзывается.
- `feature` и per-client policy выключены по умолчанию.
- Аудит и ошибки: стабильные коды без отражения payload.
