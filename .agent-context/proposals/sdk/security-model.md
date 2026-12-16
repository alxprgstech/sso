# Модель безопасности SDK

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Предложение, 2026-12-16.
> Связанные Issues: #66, #67, #68.

## Границы доверия

| Сторона | Доверие |
| --- | --- |
| RP backend (владелец SDK) | Доверенный код, хранит client secret |
| ALXPRGS SSO | Источник подписанных токенов; issuer фиксирован конфигурацией |
| Браузер пользователя | Недоверенный; несёт state/nonce/code, но не секреты клиента |
| Сеть | Недоверенная; TLS обязателен |
| Токены | Недоверенные данные до проверки подписи и claims |

SDK **не** доверяет: `alg` из заголовка без allowlist, `kid` без границ, redirects HTTP-клиента, прокси без явной настройки, содержимому ошибок сервера как данным.

## Угрозы и меры

| Угроза | Мера SDK |
| --- | --- |
| Algorithm confusion / `none` | Allowlist RS256; ключ выбирается по `kid` из JWKS; alg заголовка сверяется с allowlist |
| Подмена ключа | JWKS только от фиксированного issuer URL, TLS; `kty=RSA`, `use=sig`, `alg=RS256`, ≥2048; уникальные kid |
| JWKS cache poisoning | Не кэшировать некорректный набор; сохранять последний валидный; stale только при сетевой ошибке и ограниченно |
| Expired/not-yet-valid | exp/nbf/iat с ограниченным clock skew; обязательные claims |
| Token confusion (ID vs access) | Отдельные профили и методы; `token_use` обязателен; ID token не принимается как Bearer |
| Audience confusion | `audience` — обязательный аргумент; SDK не подставляет «любой» |
| Issuer confusion | `issuer` в конфигурации; сравнение буквальное |
| Replay code/state | PKCE S256 + одноразовый state; хранение flow — у RP, SDK даёт контракт |
| CSRF на callback RP | SDK проверяет state; RP обязан привязать flow к своей cookie |
| Open redirect | SDK не строит редирект из пользовательского ввода; `logout_url` принимает только проверенные RP-параметры |
| SSRF | SDK обращается только к issuer и его метаданным; redirects отключены для token/JWKS |
| Утечка секретов в логи | Redacted Debug/Display, типы-обёртки, отсутствие тел запросов в ошибках |
| DoS через большие ответы | Ограничения JWKS 64 KiB, токены 16 KiB, таймауты |
| Блокировка event loop (Python) | Async-first; sync только отдельной обёрткой |
| Зависание на недоступном SSO | Таймауты, различимая ошибка `NetworkError`, fail-closed |
| Прокси-подмена IP/заголовков | SDK не определяет клиентский IP; это забота RP |
| Небезопасный retry | Нет retry для token exchange; GET JWKS/discovery с backoff |

## Безопасные значения по умолчанию

- TLS verification: всегда on; `transport_profile=local` только для loopback и явно.
- HTTPS issuer обязателен (кроме local-профиля с loopback).
- Никакой телеметрии по умолчанию; логирование опционально и redacted.
- `refresh` не сохраняет старый токен; SDK возвращает новый набор, вызывающий обязан заменить атомарно.
- `validate_*` не имеет «нестрогого» режима.

## Обращение с секретами

- `client_secret`, `code_verifier`, `refresh_token`, `access_token`, `id_token` и step-up proof:
  - redacted в Debug/Display/ToString;
  - не попадают в ошибки (кроме кода ошибки сервера);
  - не кэшируются SDK (кроме JWKS — публичные ключи);
  - хранятся RP: server-side, при необходимости зашифрованы; браузер получает только непрозрачный ID своей сессии RP.
- SDK не пишет токены в файлы.

## Fail-closed

| Ситуация | Поведение |
| --- | --- |
| JWKS недоступен и нет валидного кэша | `JwksUnavailableError`, проверка не проходит |
| Подпись неверна | `InvalidTokenError` |
| Истёк токен | `TokenExpiredError` (RP решает refresh или новый вход) |
| SSO 5xx/timeout | `NetworkError`/`ProtocolError`; не считать аутентификацию успешной |
| Неизвестный `kid` | Один force-refresh (с backoff), затем отказ |
| `nonce` не совпал | `InvalidTokenError` |

## Обязательные проверки (не отключаются конфигурацией)

| Проверка | Где |
| --- | --- |
| RS256 в allowlist, сверка `alg` заголовка | Все проверки токенов |
| `iss` == настроенный issuer (не transport URL) | Все проверки токенов |
| `aud` == ожидаемая аудитория (явный аргумент) | Access и ID token |
| `exp`/`nbf`/`iat`, ограниченный skew | Все проверки |
| `token_use` соответствует профилю | Все проверки |
| `nonce` (constant-time) | ID token, если ожидается |
| JWKS: RSA, `use=sig`, `alg=RS256`, ≥2048, уникальные kid | Загрузка JWKS |
| Bounded ответов (JWKS ≤64 KiB, токен ≤16 KiB) | HTTP-слой |
| TLS verification | HTTP-слой |
| `state` | Callback |
| PKCE S256 | Code flow |

Конфигурацией управляются только: таймауты, TTL кэша, допустимый skew (в пределах), proxy (явно), transport profile (только local loopback).

## Жизненный цикл HTTP-клиента

Один переиспользуемый клиент на экземпляр SDK; закрытие — ответственность приложения (`aclose`/`async with` в Python, Drop в Rust). Подробности: [common-contract.md §13](common-contract.md).

## Ответственность

Разделение SDK/приложение: [common-contract.md §12](common-contract.md). SDK предоставляет проверенные факты (`amr`, `acr`, роли, scope), но не решает бизнес-авторизацию и не хранит RP-сессии.

## Остаточные риски (вне SDK)

- Автономный JWT действителен до `exp` (≤300 с в SSO) даже после отзыва.
- Компрометация client secret или RP-хранилища flow.
- XSS в RP-приложении.
- Разумность выбора assurance (`acr`) для действия — решение RP.
- Step-up proof — доказательство с коротким TTL; RP обязан проверить собственное состояние действия.

## Анти-паттерны, которые SDK должен отклонять

- `verify_ssl=false`, `danger_accept_invalid_certs(true)`, `insecure_skip_verify`.
- `algorithms=["none"]`, `HS256` для проверки токенов SSO.
- `validate_access_token(token)` без audience.
- Передача `client_secret` в браузерный код или в URL.
- Хранение flow в глобальном словаре без привязки к браузеру.
- Использование `security_revision` из токена как доказательства «онлайн-проверки» без обращения к SSO.
