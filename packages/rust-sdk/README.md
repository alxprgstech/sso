# alxprgs-sso (Rust)

Асинхронный клиент ALXPRGS SSO для доверенного сервера приложения. Одна
копируемая ручка `SsoClient` разделяет HTTP-пул rustls и ограниченные кэши.
Используйте как path-зависимость; `publish = false`. MSRV 1.100, edition 2024.

```toml
[dependencies]
alxprgs-sso = { path = "../sso/packages/rust-sdk", features = ["axum"] }
```

```rust,no_run
use alxprgs_sso::{Audience, Scope, SsoClient, SsoConfig, SsoError, SecretString};
async fn callback(client: &SsoClient, code: SecretString, callback_state: &str,
                  flow: alxprgs_sso::AuthorizationRequest) -> Result<String, SsoError> {
    let tokens = client.exchange_code(&code, callback_state, flow).await?;
    let user = client.validate_access_token(&tokens.access_token, &Audience::exact("portal")?).await?;
    Ok(user.identity.sub)
}
async fn begin() -> Result<(), SsoError> {
    let client = SsoClient::new(SsoConfig::new("https://sso.example.test", "portal")?)?;
    let flow = client.start_authorization("https://rp.example.test/callback", &Scope::parse("openid profile")?).await?;
    // Save state/nonce/verifier, redirect_uri, issuer, client_id in ONE private RP record
    // associated with this browser. Redirect to flow.url.expose(). Never log it.
    Ok(())
}
```

Для нового кода с optional prompt/max_age используйте типизированный AuthorizationOptions и begin_authorization. Ранее опубликованные start_authorization и start_authorization_with_options сохраняют прежние аргументы и поведение: они делегируют той же проверке PKCE, state, nonce, redirect и max_age. Это дополнение, а не несовместимая миграция.

**Доверительные границы.** Issuer задаётся буквально и независимо от адреса
транспорта; строгий профиль разрешает HTTPS. Только явно заданный `local`
разрешает HTTP на loopback. Никаких отключений проверки TLS, системных proxy,
HTTP redirects, телеметрии или повторов POST. Доверяйте только зарегистрированным
callback URI. Ключи: RS256, RSA signing с уникальным kid, 2048–8192 бит;
не более 16 публичных ключей; общий refresh на экземпляр, ограничение повторного refresh 5 с, документы не
более 64 КиБ, JWT не более 16 КиБ. При сетевой ошибке известный ключ годен
только в пределах TTL + max_stale, неверный JWKS не продлевает кэш. Время
проверяется без положительного допуска, кроме документированного окна max_age=0
(5 секунд на доставку). При неизвестном ключе запрос не авторизуется.

**Flow.** Храните `AuthorizationRequest`/его защищённую запись на стороне RP,
привяжите к сессии, извлеките и удалите атомарно до callback. `exchange_code`
проверяет state, использует S256 verifier, проверяет access и ID token и требует одинаковый subject и ожидаемый nonce. При запросе max_age используйте start_authorization_with_options и сохраните max_age с записью flow; он повторно проверяется после callback.
Ротация refresh требует атомарной замены в хранилище RP; refresh_for_subject позволяет привязать новый подписанный набор к уже известному subject. `revoke` не очищает
браузерную сессию; `logout_url` строит браузерную ссылку, которую нельзя
логировать. `userinfo` привязывает subject к подписанному access token.

**Step-up.** `with_frontend` задаёт точный origin SSO-hosted UI, если он
отличается от issuer. Для confidential RP доступны `create_step_up` и
`redeem_step_up`. Держите неизменяемые subject/action/payload_hash/assurance,
state и приватный verifier в хранилище RP, привязанном к браузеру. При callback
сравните текущую операцию с сохранённой, удалите запись один раз и погасите код
на SSO. `validate_step_up_proof` сам по себе **не** погашает одноразовый код:
не используйте его вместо `redeem_step_up`. RP отвечает за CSRF, реальную
возможность выполнения действия и собственную политику прав.

**Axum.** Добавьте `SsoLayer::new(client)` в Router, извлекайте
`AuthenticatedUser`. Для бизнес-операций явно вызывайте `require_role` /
`require_scope`. Обе проверки точные, скрытого исключения для роли admin нет. Недействительный bearer → 401, недостаточные права → 403,
недоступность SSO/JWKS → 503, отсутствие конфигурации → 500. Ответы и ошибки
не содержат JWT/сырой upstream body. `SecretString` скрывает Debug/Display
и очищает собственную строку при освобождении; не логируйте явные копии
`expose()`. Опциональный `tracing` сообщает только HTTP status, без URL и тела.

**Совместимость.** Версия 0.x: несовместимое изменение повышает minor;
дополнение и исправление повышают patch или minor. Изменения валидации
отражайте новым нормативным вектором. Перед 1.0 зафиксируйте API после
интеграции потребителей. CI сравнивает API с настоящей предыдущей
ревизией (не с самим собой); при первом введении crate базы ещё нет.
Синхронный фасад не предлагается: эти операции требуют async runtime.

Проверки: `cargo test --locked --all-features`, `cargo clippy --locked
--all-targets --all-features -- -D warnings`, `cargo audit --deny warnings`,
`cargo deny --locked check`. Протокольные примеры `contract_vectors` и
`contract_flow` предназначены только для синтетического стенда, не production.
