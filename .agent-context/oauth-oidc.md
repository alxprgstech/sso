# OAuth 2.0 / OpenID Connect

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: протокол OP.
> Ключевые файлы: `backend/app/api/oidc.py`, `backend/app/services/oidc_service.py`, `backend/app/core/security.py`, `backend/app/core/token_*.py`, `backend/app/models/oidc.py`.

## Discovery (`/.well-known/openid-configuration`)

`issuer`, `authorization_endpoint`, `token_endpoint`, `userinfo_endpoint`, `jwks_uri`, `revocation_endpoint`, `end_session_endpoint`, `response_types_supported=[code]`, `response_modes_supported=[query]`, `grant_types_supported=[authorization_code, refresh_token]`, `subject_types_supported=[public]`, `id_token_signing_alg_values_supported=[RS256]`, `scopes_supported=[openid, profile, email]`, `token_endpoint_auth_methods_supported=[client_secret_basic, client_secret_post, none]`, `claims_supported`, `acr_values_supported`, `code_challenge_methods_supported=[S256]`, `external_step_up_*`.

## Authorization endpoint

Проверки по порядку:
1. Клиент существует и активен; redirect URI точно зарегистрирован и проходит `validate_redirect` (HTTPS, кроме local-профиля и loopback).
2. `response_type=code`; `prompt` ∈ {null, login, none}; `code_challenge_method=S256`; `code_challenge` ровно 43 символа base64url.
3. `openid` в scope и scope ⊆ allowed_scopes клиента.
4. Активная SSO-сессия (`get_current_session`), пользователь; при `REQUIRE_VERIFIED_EMAIL` — подтверждённый email.
5. `prompt=login`/`max_age` требуют «взаимодействия» после начала этого запроса: подписанная HttpOnly cookie `__Host-oidc_interaction` (JWT aud `alxprgs:interaction`, `flow=sha256(query)`, `started_at`), плюс `session.auth_time >= started_at`.
6. `prompt=none` при необходимости взаимодействия → `login_required`.
7. Ограничения purpose: `password_change` → `/change-password`; удаление → `/account-deletion`; отсутствие актуальных согласий → `/accept-terms`.
8. Создание кода: `create_authorization_code` блокирует `users`, проверяет доступ/согласия/сессию (`full`/`admin_mfa_enrollment`), снимает assurance snapshot (`mfa_verified`, `amr`), пишет код и коммитит.

Ошибки до валидации redirect URI не перенаправляются; после — redirect с `error` и `state`.

## Token endpoint

- Client auth: Basic или form (взаимоисключающе, RFC 6749 §2.3), длина ограничена; секрет проверяется Argon2. Public-клиент проходит без секрета (PKCE обязателен).
- `authorization_code`: обязательны `code`, `code_verifier`, `redirect_uri`; код ищется по SHA-256 и client_id под `FOR UPDATE` (сначала блокируется `users`); проверки: не использован, не истёк, redirect совпадает, PKCE S256 (regex 43–128, `secrets.compare_digest`); отметка использования.
- `refresh_token`: rotation; при `is_revoked` отзывается всё семейство и пишется аудит replay; проверка абсолютного срока семейства.
- Ошибки: `invalid_grant`, `invalid_client`, `unsupported_grant_type`, `invalid_request`.

## Выпуск токенов (`_generate_tokens_for_user`)

- Повторная проверка пользователя под блокировкой: активность, отсутствие удаления, актуальность согласий, `require_account_access`, `security_revision == expected`.
- Access Token: `sub`, `aud=client_id`, `scope`, `token_use=access_token`, `jti`, `security_revision`, `amr[]`, `acr`, `iss`, `iat/nbf/exp` (300 с); `preferred_username`/`roles` только при `profile`; `email`/`email_verified` только при `email`.
- ID Token: `sub`, `aud`, `token_use=id_token`, `auth_time`, `amr`, `acr`, `nonce` (если был), опционально profile/email claims; TTL 300 с.
- Refresh Token: CSPRNG 32 байта, SHA-256 в БД, `family_id`, TTL 7 дней, ограничен family max (30 дней).
- Порядок записи: `db.add(refresh)` → `db.commit()` → аудит `token_issued` (Issue #54: при сбое аудита refresh уже выдан).

## UserInfo

- Принимает только `Authorization: Bearer`; `decode_jwt(..., expected_use="access_token")` **без проверки audience** (aud не передаётся).
- Проверяет: пользователь активен, не удаляется, согласия актуальны, `require_account_access`, `security_revision` токена = текущая ревизия.
- Claims фильтруются по scope токена; `roles` фильтруются `userinfo_roles` (admin не выдаётся без MFA в `amr`).

## Revoke

- Client auth обязательна (для confidential); ищет refresh token этого клиента, помечает отозванным. Access-токены stateless не отзываются (допустимо RFC 7009, короткий TTL).

## Logout

- Параметры строго: `id_token_hint`, `post_logout_redirect_uri`, `state`, `client_id`, `csrf_token` (лимиты длины).
- `id_token_hint` проверяется как ID Token (`decode_logout_hint`, допускает истёкший exp), клиент совпадает.
- При активной сессии без hint GET показывает HTML-подтверждение (CSP `default-src 'none'`), POST требует CSRF.
- Удаление текущей сессии + отзыв всех OIDC grants пользователя под блокировкой пользователя; redirect только на зарегистрированный URI.

## Соответствие практикам (сводка)

- Хорошо: PKCE обязателен, redirect exact match, code одноразовый, refresh rotation + replay detection, RS256-only с kid, issuer/audience/типы в SDK-проверке, `amr`/`acr` подписаны, admin-роль фильтруется по assurance, `iss` в step-up redirect (RFC 9207).
- Замечания: UserInfo не проверяет audience access token (токен любого клиента принимается, если подпись/issuer валидны); `response_mode` игнорируется; ID Token не содержит `azp` при единственной audience (не обязателен); `auth_time` в ID Token из сессии.

## Связанные документы

[tokens.md](tokens.md) · [sessions.md](sessions.md) · [mfa.md](mfa.md) · [step-up.md](step-up.md) · [security.md](security.md)
