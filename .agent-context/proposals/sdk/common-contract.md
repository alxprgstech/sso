# Общий контракт SDK (языконезависимый)

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Предложение, 2026-12-16.
> Связанный Issue: #66.

## 1. Слои

```
┌─ Adapters ────────────────────────────────┐
│ Python: FastAPI/Starlette                 │
│ Rust:   Axum/Tower extractors             │
├─ SDK Core (протокол) ────────────────────┤
│ Discovery · JWKS · Flow (PKCE/state/nonce)│
│ Token exchange · Validation · Step-up     │
│ Errors · Types · Secret redaction         │
├─ Caller-owned ────────────────────────────┤
│ FlowStore · RP session store · CSRF       │
│ Business authorization · UI redirects     │
└──────────────────────────────────────────┘
```

Core не знает о фреймворках и не хранит состояние между вызовами, кроме ограниченных кэшей (discovery, JWKS).

## 2. Конфигурация

| Параметр | Обязателен | Default | Правило |
| --- | --- | --- | --- |
| `issuer` | Да (или discovery URL) | — | Точный HTTPS URL; в production сравнивается буквально |
| `client_id` | Да | — | ≤64 символов |
| `client_secret` | Для confidential | None | Секрет; redacted в Debug/логах |
| `redirect_uri` | Для flow | None | Точный зарегистрированный URI |
| `scopes` | Нет | `openid profile email` | `openid` обязателен для ID token |
| `http_timeout` | Нет | 10 с | connect ≤5 с |
| `jwks_ttl` | Нет | 3600 с | Границы 60…86400 |
| `jwks_max_stale` | Нет | 300 с | Только для сетевой ошибки |
| `clock_skew` | Нет | 60 с | Только для проверки времени, не для полей безопасности |
| `transport_profile` | Нет | `strict` | `local` только для loopback HTTP и явно |

Отключение TLS-проверки, алгоритмов или проверки issuer/audience конфигурацией **не предусматривается**.

## 3. Модели

```text
TokenSet { access_token, id_token?, refresh_token?, token_type, expires_in, scope? }
UserClaims {
  sub: string, preferred_username?, email?, email_verified?,
  roles: string[], scope: string[], scopes: set,
  amr: string[], acr?, auth_time?, security_revision?
}
AuthorizationRequest { url, code_verifier, state, nonce }
IdTokenClaims { sub, aud, iss, exp, iat, auth_time?, nonce?, amr?, acr? }
StepUpRequest / StepUpProofClaims (см. step-up.md)
```

`sub` непрозрачен (UUID в текущей реализации SSO); SDK не парсит его.

## 4. Операции Core

| Операция | Обязанности SDK | Не входит |
| --- | --- | --- |
| `discovery()` | GET `/.well-known/openid-configuration`, кэш, проверка issuer | доверие метаданным без issuer-проверки |
| `jwks()` | Bounded fetch, TTL, stale-while-error, force-refresh с backoff | хранение приватных ключей |
| `authorization_url()` | PKCE S256, state, nonce, параметры prompt/max_age | хранение flow |
| `exchange_code()` | POST form, client auth, разбор `TokenSet` | выбор redirect |
| `validate_access_token()` | Подпись, iss, aud (обязательно задана вызывающим), exp/nbf/iat, token_use, профиль | доверие без подписи |
| `validate_id_token()` | Подпись, iss, aud, nonce (если ожидается), auth_time/max_age | проверка «сессии браузера» |
| `refresh()` | Rotation, возврат нового набора | хранение старого refresh |
| `revoke()` | RFC 7009 | отзыв браузерной cookie |
| `logout_url()` | id_token_hint + post_logout_redirect_uri | back-channel logout |
| `step_up_*` | create/redeem/verify proof | выполнение действия RP |

## 5. Ошибки (единые имена и семантика)

```
SsoError
├── ConfigurationError
├── DiscoveryError            (сеть/формат метаданных)
├── JwksUnavailableError      (нет валидного кэша)
├── NetworkError              (timeout, DNS, TLS)
├── ProtocolError             (OAuth error response: code, description)
├── InvalidTokenError         (подпись/claims/тип/aud/iss)
│   └── TokenExpiredError
├── AuthorizationError        (RP должен повторить вход/получить права)
└── StepUpError
    ├── StepUpUnavailableError
    ├── StepUpPolicyError
    ├── StepUpAuthenticationError
    ├── StepUpExpiredError
    ├── StepUpReplayError
    └── StepUpBindingError
```

Правила:
- Ошибка аутентификации и временная недоступность SSO различаются (`InvalidTokenError` vs `NetworkError`/`JwksUnavailableError`).
- Fail-closed: невозможность проверить подпись/ключи → отказ, не «пропустить».
- Сообщения не содержат токенов, секретов, тел ответов.

## 6. Безопасные значения по умолчанию

1. Алгоритмы: `RS256` (allowlist, не «по alg из токена»).
2. Обязательные issuer и audience на уровне API: audience — параметр без неявного «пропуска».
3. JWKS: только `kty=RSA`, `use=sig`, `alg=RS256`, key size ≥2048, уникальные `kid`.
4. Никаких редиректов HTTP-клиента для token/jwks (кроме явно разрешённого discovery? лучше тоже без).
5. TLS verification всегда включена.
6. `state`/`nonce`/`code_verifier` генерируются CSPRNG; сравнение constant-time.
7. Секреты обёрнуты типом с redacted Debug/Display.
8. Телеметрия отсутствует; трассировка только по явному решению вызывающего.
9. Нет автоматического retry для неидемпотентных операций (token exchange). GET (jwks/discovery) — ограниченный retry с backoff.
10. Прокси: учитывается только при явной конфигурации вызывающего.

## 7. Расширения ALXPRGS поверх OIDC

- `amr`/`acr` assurance: типизированы; SDK предоставляет `has_mfa(claims)` и `assurance_level(claims)` как **информацию**, не как авторизационное решение.
- Роль `admin` может отсутствовать при отсутствии MFA — это штатно.
- `security_revision` — непрозрачное число, доступно для логирования/диагностики.
- Step-up: только confidential client; recovery codes не участвуют.

## 8. Что остаётся ответственностью RP

- Хранение flow (одноразово, привязано к браузерной cookie) и RP-сессии.
- CSRF своих мутаций, cookie-флаги, redirect-логика.
- Бизнес-роли и объектные права.
- Решение, достаточно ли assurance (`acr`) для конкретного действия.
- Проверка `state`/`nonce` до принятия callback.

## 9. Совместимость

- SemVer; публичный контракт = экспортируемые типы/функции + документированные коды ошибок.
- Стандартные OIDC-клиенты без SDK должны продолжать работать с SSO; SDK не вводит обязательных серверных расширений.
- Test vectors версионируются (`vectors/v1`), SDK обязан проходить их все.
