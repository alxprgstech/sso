# Токены

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: выпуск, форматы, проверка.
> Ключевые файлы: `backend/app/core/security.py`, `backend/app/core/token_profiles.py`, `token_claims.py`, `token_audience.py`, `token_dates.py`, `backend/app/services/oidc_service.py`, `packages/python-sdk/alxprgs_sso/client.py`, `token_*.py`.

## Типы JWT

| `token_use` | Назначение | TTL | Проверка |
| --- | --- | --- | --- |
| `access_token` | Bearer для UserInfo/API RP | 300 с | подпись RS256, iss, exp/nbf/iat, профиль claims; aud не проверяется на UserInfo |
| `id_token` | OIDC identity | 300 с | подпись, iss, aud, nonce (клиентом) |
| `mfa_step` | Промежуточный шаг после пароля | 300 с | aud `alxprgs:mfa`, purpose, `security_revision`, строка `authentication_steps` |
| `authorization_interaction` | Cookie привязки prompt=login/max_age | 300 с | aud `alxprgs:interaction`, `flow`, `started_at` |
| `external_step_up_proof` | Доказательство операции для RP | ≤60 с | подпись, iss, aud, action, payload_hash, acr, amr, nonce, security_revision |

## Подпись и ключи

- RS256, `kid` в заголовке; приватный ключ из `JWT_PRIVATE_KEY_PEM` (production обязателен), в dev может генерироваться ephemeral.
- `JWKS` содержит активный и «retired» ключи; прошлый ключ перестаёт публиковаться по `JWT_PREVIOUS_KEY_VALID_UNTIL`.
- `_decode_signed_jwt`: alg строго RS256, kid 1–128, поиск ключа до проверки, `require=[iss, sub, exp, iat]`, длина JWT ≤16384.
- Ротация в production запрещена в процессе (`rotate_active_signing_key` бросает): нужен рестарт с новой конфигурацией.

## Claims assurance

- `amr`: подмножество {pwd, otp, hwk, mfa}; `acr`: `urn:alxprgs:acr:pwd` или `urn:alxprgs:acr:mfa`.
- `roles` не содержит `admin` без assurance при `REQUIRE_ADMIN_MFA`.
- `security_revision` в access/refresh/code/step-up; UserInfo и refresh сверяют с текущей ревизией пользователя.

## Refresh / code

- Коды и refresh хранятся как SHA-256; одноразовость через блокировку строки.
- Rotation: старый помечается `is_revoked`; повтор → отзыв семейства + аудит.
- Семейство ограничено `REFRESH_FAMILY_MAX_LIFETIME_SECONDS` (30 дней).

## SDK (`SSOClient`)

- JWKS: потоково ≤64 KiB, 1–16 уникальных RSA ≥2048, `kty=RSA`, `alg=RS256`, `use=sig`, kid уникален; кэш TTL 3600 с + `max_stale_seconds=300`; принудительное обновление не чаще 5 с.
- Access Token: обязательные `exp/iat/sub/aud/iss/token_use`, reject `id_token`, issuer по умолчанию `server_url`, audience по умолчанию `client_id`.
- ID Token: aud=client_id, iss, nonce сравнение constant-time, `max_age`/`auth_time` с 5-секундным transit-окном только для `max_age=0`.
- Step-up proof: полная локальная проверка после server-side redemption.
- Ограничения: `verify_*` синхронные (блокируют event loop в async-контексте); валидаторы профилей — копии серверных и уже разошлись (SDK не проверяет `amr`/`acr`; `token_audience` строже/мягче в разных местах).

## Известные ограничения

- Access JWT автономен: отзыв до истечения TTL (≤300 с) не мгновенный.
- SDK не публикует эндпоинт интроспекции (сервер его тоже не реализует).
- `roles` в access token зависят от scope `profile`.

## Связанные документы

[oauth-oidc.md](oauth-oidc.md) · [sessions.md](sessions.md) · [mfa.md](mfa.md) · [security.md](security.md)
