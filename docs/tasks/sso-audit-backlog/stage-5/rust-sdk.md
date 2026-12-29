## #68: Rust SDK

Новый `packages/rust-sdk` содержит приватный crate `alxprgs-sso` 0.1.0, MSRV 1.100.0. Default `client` использует один пул reqwest/rustls; дополнительные `axum` (Tower Layer/экстрактор) и `tracing` (только HTTP status), без глобального состояния, блокирующего клиента, фонового опроса и публикации. API документирован, `forbid(unsafe_code)`, `deny(missing_docs)`; установленная SemVer-политика.

Discovery проверяет точный issuer, доверенный origin и пути; HTTP разрешён только в явном loopback-профиле, отключены redirects, proxy и неявные повторы POST. Строгий RS256/JWKS через существующую библиотеку, ограничение размеров, единственный параллельный refresh и ограниченный grace только для известных ключей при сетевой ошибке. Проверяются точные типы, audience/azp, exp/iat/nbf/auth_time, token_use, assurance, scopes и роли. PKCE S256/state/nonce, optional prompt/max_age. Исправление независимого ревью: callback валидирует подписи обоих токенов, их тип/аудиторию, одинаковый subject и сохранённые nonce/max_age; тестовые правильно подписанные токены разных субъектов отвергаются. Ротация refresh также проверяет обе идентичности и поддерживает привязку к субъекту RP. Revoke, UserInfo (сверка sub), logout URL. Для confidential step-up есть server-owned record, create/redeem и локальная проверка связанного signed proof. Секреты скрыты при форматировании, upstream body/URL не возвращаются в ошибках.

Результаты изолированного Linux:
- Rust 1.100.0: 11 tests + 1 doctest PASS; fmt, clippy --all-targets --all-features -D warnings, minimal no-default-features, cargo doc с запретом предупреждений PASS.
- Общие 27 signed vectors прошли Rust runner и эталонный сервер; единый runner #69 отдельно фиксирует итог 3 реализаций, HTTP errors и real PostgreSQL lifecycle. Тестовые ключи генерируются, приватных ключей в Git нет.
- cargo-audit 0.23.0 `--deny warnings` PASS с RustSec `bc59f0e1a3b483937cc168f612e1fee83e0216ec` (1691 advisory). В ходе проверки обнаруженный unmaintained chrono устранён заменой на time. cargo-deny 0.22.3: advisories, bans, licenses, sources PASS; остаются диагностические предупреждения о двух версиях транзитивных base64 и windows-sys, исключения advisories не добавлялись.
- Архив cargo package проверен локальной сборкой без публикации. cargo-semver-checks 0.52.0 установлен и закреплён в CI; настоящего предыдущего Rust crate в репозитории нет, поэтому сравнение с предыдущей версией неприменимо. CI на последующих изменениях сравнивает с точной предыдущей ревизией. Запуск hosted CI в этой работе не инициировался вручную.
- Отчёт не означает production-проверку, публикацию crates.io или поддержку Windows/ALX-3, не проверенную отдельно. Постоянное безопасное хранение flow, привязка к браузеру и авторизация действия остаются обязанностью RP.

После независимого cross-SDK review: одинаковый лимит 16 JWKS keys, запрет опасных JOSE header fields даже с null, rustls/identity-only принудительно закреплены даже при feature unification в потребительском crate. Строгий тип security_revision, если расширение присутствует в ID token, согласован с общим контрактом.


Финальный повторный аудит нормализации: общая сеть/429/5xx при step-up — `network`, `step_up_unavailable` только для явного отключения/недоступности функции. 12 tests + doctest, fmt/clippy/minimal PASS; full 28/12 parity PASS на MSRV и stable.
