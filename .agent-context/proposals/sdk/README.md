# SDK ALXPRGS SSO: архитектурное предложение

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Дата: 2026-12-16 · Статус: предложение (не реализовано).
> Связанные Issues: #66 (общий контракт), #67 (Python), #68 (Rust), #69 (совместимость).

## Задача

Единое семейство клиентских библиотек для интеграции проектов с ALXPRGS SSO без повторной реализации OAuth 2.0/OIDC, проверки токенов, step-up и типизации ошибок. Обязательные языки: **Python** и **Rust**. .NET вне области.

## Существующее состояние (кратко)

- Уже существует Python-пакет `alxprgs-sso` 0.3.0 (`packages/python-sdk`): `SSOClient`, FastAPI-помощники, step-up, JWKS-кэш, тесты.
- Rust SDK не существует.
- Валидаторы claims в SDK скопированы из backend (`token_profiles/claims/audience/dates`) и уже разошлись с сервером.
- Примеры RP (`examples/client1`, `client2`, `step_up_rp.py`) демонстрируют дублирование flow-хранения и обработки callback.

## Предлагаемая структура

```
SDK family
├── Спецификация контракта: модели claims, коды ошибок, test vectors (JSON)
├── Python: alxprgs-sso (async core + FastAPI/Starlette adapter)
└── Rust:   alxprgs-sso (async core + Axum/Tower adapter)
```

- **Core** (протокол, без фреймворка): discovery, JWKS, PKCE/state/nonce flow, обмен code, проверка access/ID token, refresh/revoke/logout, step-up, типизированные ошибки.
- **Adapters**: FastAPI/Starlette (Python), Axum/Tower (Rust).
- **RP-ответственность**: хранение flow и сессий, CSRF своих мутаций, бизнес-авторизация, HTTPS-политики своего приложения.

## Документы

| Документ | Содержание |
| --- | --- |
| [current-integrations.md](current-integrations.md) | Как подключаются потребители сейчас, что дублируется |
| [common-contract.md](common-contract.md) | Языконезависимый контракт и модель ошибок |
| [python-sdk.md](python-sdk.md) | Архитектура Python-пакета и интерфейсы |
| [rust-sdk.md](rust-sdk.md) | Архитектура Rust-crate и интерфейсы |
| [security-model.md](security-model.md) | Безопасные настройки по умолчанию и угрозы |
| [compatibility-testing.md](compatibility-testing.md) | Общие test vectors, mock OP, матрица |
| [distribution.md](distribution.md) | Где жить SDK и как публиковать |
| [migration-plan.md](migration-plan.md) | Постепенный переход потребителей |

## Границы

- SDK не администрирует SSO, не содержит client secret в браузере и не даёт административных полномочий.
- SSO остаётся совместимым со стандартными OIDC-клиентами: SDK не обязателен.
- В текущей сессии ничего не реализуется и не публикуется.
