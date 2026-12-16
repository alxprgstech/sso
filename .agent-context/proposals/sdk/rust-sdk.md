# Rust SDK `alxprgs-sso`

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Предложение, 2026-12-16.
> Связанный Issue: #68. Версии зависимостей в этой сессии не проверялись и здесь не выдумываются.

## Имя и форма

- Crate: `alxprgs-sso`; модуль: `alxprgs_sso`.
- Один crate с feature flags (проще для потребителя и supply chain), при необходимости позже выделить `alxprgs-sso-core`.
- `#![forbid(unsafe_code)]`, `#![deny(missing_docs)]` для публичного API.

## Features

| Feature | Default | Зависимости | Назначение |
| --- | --- | --- | --- |
| `client` | да | `reqwest` (rustls-tls), `tokio`, `serde`, `serde_json`, `url`, `thiserror`, `jsonwebtoken`/`josekit` | Async core |
| `axum` | нет | `axum`, `http`, `tower` | Extractor/слой |
| `tracing` | нет | `tracing` | Структурированные события с redaction |
| `blocking` | нет | отдельный sync клиент | Только для CLI/скриптов |

`tokio` с `features=["rt","macros","time"]`; TLS через `rustls` (не OpenSSL) для переносимости.

## Типы и API (проект)

```rust
use alxprgs_sso::{SsoClient, SsoConfig, UserClaims, SsoError};

let config = SsoConfig::builder()
    .issuer("https://auth.alxprgs.tech")?
    .client_id("client_portal")
    .client_secret(secrecy::SecretString::from(env::var("CLIENT_SECRET")?))
    .redirect_uri("https://portal.alxprgs.tech/callback")?
    .build()?;

let client = SsoClient::new(config)?;          // переиспользуемый reqwest::Client

let flow: AuthorizationRequest = client.start_authorization().await?;
let tokens: TokenSet = client.exchange_code(code, &flow).await?;
let user: UserClaims = client
    .validate_access_token(&tokens.access_token, Audience::exact(&config.client_id))
    .await?;
let id_claims = client.validate_id_token(tokens.id_token(), &flow.nonce).await?;

let new_tokens = client.refresh(&tokens.refresh_token).await?;
client.revoke(&tokens.refresh_token).await?;
let logout = client.logout_url(&tokens, Some("https://portal.alxprgs.tech/"));
```

Axum:

```rust
use alxprgs_sso::axum::AuthenticatedUser;

async fn profile(user: AuthenticatedUser) -> Json<Profile> {
    Json(Profile { sub: user.claims.sub.clone(), username: user.claims.preferred_username.clone() })
}

let app = Router::new()
    .route("/profile", get(profile))
    .layer(alxprgs_sso::axum::SsoLayer::new(client.clone()));
```

## Модель типов

```rust
pub struct SsoConfig { issuer: Url, client_id: ClientId, client_secret: Option<SecretString>, ... }
pub struct UserClaims { pub sub: String, pub preferred_username: Option<String>, ..., pub roles: Vec<String>, pub scope: Scope, pub amr: Vec<Amr>, pub acr: Option<Acr>, pub security_revision: Option<u64> }
pub enum SsoError {
  Configuration { .. },
  Discovery { .. },
  JwksUnavailable,
  Network { source: reqwest::Error },
  Protocol { code: String, description: Option<String> },
  InvalidToken { reason: TokenError },
  TokenExpired,
  StepUp(StepUpError),
}
```

- `Debug` для секретов и токенов печатает `<redacted>`.
- `Scope` — новый тип со множеством; `Audience` — обязательный аргумент валидации.
- `Clock` trait для инъекции времени в тестах.

## Axum/Tower

- `AuthenticatedUser: FromRequestParts<S>` извлекает Bearer, валидирует (await), кладёт typed claims; отклоняет с корректным `WWW-Authenticate`.
- `SsoLayer<S>` хранит `Arc<SsoClient>`; ошибки в `Response` с JSON-телом `{"error": ...}` без внутренних деталей.
- `require_role`/`require_scope` как функции-предикаты или второй extractor.
- Не выполнять блокирующие операции в extractor: все вызовы async.

## Эффективность на ограниченном оборудовании

- Один `reqwest::Client` (connection pool) на `SsoClient`; `Arc` для клонирования.
- JWKS: `Arc<RwLock<Cache>>` + `tokio::sync::Mutex` single-flight; без блокирующих примитивов в async.
- Декодирование JWT один раз; заголовок парсится до поиска ключа (bounded kid).
- Минимальные обязательные зависимости; `serde` derive вместо ручных парсеров; без regex там, где достаточно байтовых проверок.
- Отсутствие фоновых задач и глобального состояния; кэш живёт в `SsoClient`.
- Ограничение размера ответов (JWKS ≤64 KiB, токены ≤16 KiB).
- Feature flags уменьшают бинарный размер для встраиваемых/edge сценариев.

## MSRV и совместимость

- MSRV фиксируется в `rust-version` и CI (политика — поддерживать N-2 стабильных версии; конкретное число выбрать при реализации по актуальному stable).
- SemVer; публичный API стабилизируется через `#[non_exhaustive]` для enum/struct.
- `cargo deny`/`cargo audit` в CI; lockfile для приложений, `Cargo.toml` с диапазонами для библиотеки.

## Публикация

- crates.io: API-токен в защищённом GitHub Environment (crates.io не поддерживает OIDC trusted publishing на момент проектирования — проверить актуальность перед реализацией).
- `cargo publish --dry-run`, проверка package contents, `cargo semver-checks`.

## Открытые вопросы

1. Один crate с features или workspace `core` + `axum`?
2. `jsonwebtoken` против `josekit` (проверить поддержку JWKS, алгоритмов, MSRV).
3. Нужна ли Tower-башня в v1 или достаточно extractor?
4. Нужен ли `blocking` feature?
