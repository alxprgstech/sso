# Текущие интеграции и дублирование

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16.
> Источники: `packages/python-sdk/`, `examples/`, `docs/sdk.md`, `docs/06-programmer-guide.md`.

## Как подключаются сейчас

### Python SDK (существующий)

| Возможность | Реализация |
| --- | --- |
| OIDC discovery | Не реализовано: `SSOClient` требует `server_url`, issuer по умолчанию = `server_url` |
| JWKS | Синхронный и асинхронный fetch, TTL-кэш, bounded 64 KiB, 1–16 RSA ≥2048, force-refresh не чаще 5 с |
| Authorization flow | `start_authorization` → (url, verifier, state, nonce); `handle_web_callback` проверяет state, обменивает code, проверяет ID/access token |
| Токены | PyJWT + cryptography, RS256 only, профили claims (копия серверных) |
| Refresh/revoke/logout | `refresh_token`, `revoke_token`, `create_logout_url` |
| Step-up | `create_step_up_request`, `build_step_up_url`, `consume_step_up_proof` (полная локальная проверка proof) |
| FastAPI | `SSOFastAPISecurity.get_current_user`, `require_role`, `require_scope` |
| Ошибки | `SSOError`, `InvalidTokenError`, `TokenExpiredError`, `StepUp*` |

Ограничения существующего пакета:
- Синхронные `verify_*` вызываются из async `handle_web_callback` → блокировка event loop.
- `expected_issuer`/`expected_audience` опциональны; issuer по умолчанию приравнен к transport URL.
- Нет discovery, нет управления сессией RP, нет rate limit/retry-политики, нет `py.typed`? (проверить при реализации).
- Копии `token_profiles/claims/audience/dates` расходятся с сервером (SDK не проверяет `amr`/`acr`).
- Step-up `auth_time`/TTL проверяются локально, но многоразовость/полный набор ошибок зависит от сервера.

### Демо-RP (`examples/`)

- `demo_app.py`: FastAPI, серверное in-memory хранилище flow/сессий (один worker), cookie с непрозрачным ID, CSRF своих мутаций, `handle_web_callback`.
- `client1`/`client2`: два независимых клиента для демонстрации SSO.
- `step_up_rp.py`: OIDC login + создание step-up challenge + hosted подтверждение + redemption + проверка proof + однократное действие.
- Дублирование: хранение flow, проверка state/nonce, cookie-сессии, CSRF, обработка ошибок callback.

### Фактические интеграции потребителей (read-only исследование)

| Проект | Факт | Источник |
| --- | --- | --- |
| MP Ryazanskiy | Вход только через ALXPRGS SSO (`WEB_ORIGIN`, callback `/api/v1/auth/callback`, `INITIAL_ADMIN_ISSUER/SUB`, mobile SSO); локальные пароли не предусмотрены. В репозитории вендорится готовый wheel `alxprgs_sso-0.3.0-py3-none-any.whl` (`vendor/`) и устанавливается с `--no-deps`. | README MP, manifest MP (только документация) |
| CTL | Общий операторский core для MP и SSO (`mpctl`/`ssoctl`); не является OIDC-клиентом SSO. В SSO вендорится как `deploy/ec2/operator/ssoctl.py` с пиннингом SHA-256. | README CTL |
| ALXPRGS Code Agent (ACA) | Публично доступных материалов об интеграции с SSO нет (README — заглушка); код не читался. | `code-agent` README |

Вывод: MP уже использует Python SDK 0.3.0 как вендоренный wheel, поэтому миграция для него — обновление версии и адаптация к новым API, а не первый вход. Для ACA интеграция не подтверждена; рекомендации по миграции остаются **предварительными**. CTL не требует OIDC-миграции.

## Другие потребители (вне репозитория)

Их код вне этого репозитория и не читался в этой сессии (закрытые материалы). Перечень доступных материалов и фактических интеграций — в таблице выше. Для неподтверждённых интеграций ожидаемый паттерн: собственный OIDC-клиент/сессии/проверки, плюс возможный прямой HTTP к SSO.

## Что дублируется между потребителями

1. PKCE/state/nonce генерация и хранение flow.
2. Обмен code и разбор token response.
3. Проверка подписи/claims/issuer/audience/nonce.
4. JWKS-кэш и rotation.
5. Refresh rotation и обработка replay.
6. Логирование ошибок без секретов.
7. Step-up challenge/redeem/proof.
8. CSRF/cookie-политика собственных сессий (должно остаться у RP, но шаблон полезен).

## Специфика отдельных приложений (не переносить в SDK)

- Бизнес-роли и объектные права.
- Формат собственных сессий и хранилищ.
- UI/редиректы приложения.
- Политика уведомлений.
- Административные операции над SSO.

## Нестандартные возможности SSO, требующие расширений поверх OIDC

| Возможность | Что нужно SDK |
| --- | --- |
| Assurance (`amr`/`acr`) | Типизированные claim-поля и помощники «есть ли MFA», без принятия решений за RP |
| Admin-роль фильтруется по assurance | RP должен понимать, что отсутствие admin — не ошибка токена |
| `security_revision` | Непрозрачное поле для диагностики/логов (не как решение об авторизации онлайн) |
| External step-up | Отдельный подмодуль с серверным redemption и локальной проверкой proof |
| Session-read grant / `X-Reauthentication` | Внутренний механизм SSO-фронтенда; **не** часть публичного SDK |
| Регистрация с browser-binding | Поток для SSO-фронтенда, не для RP |

## Вывод

Обоснование единого SDK подтверждается: общая часть велика, различия относятся к хранению сессий и бизнес-логике. Наиболее ценные общие компоненты: проверка токенов по единым векторам, flow-примитивы, step-up, типизированные ошибки.
