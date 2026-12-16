# Python SDK `alxprgs-sso`

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Предложение, 2026-12-16.
> Связанный Issue: #67. Существующий код: `packages/python-sdk/`.

## Оценка имён

- `alxprgs-sso` (PyPI) и `alxprgs_sso` (import) уже используются существующим пакетом; менять имя не нужно.
- До публикации проверить доступность имени на PyPI и отсутствие конфликтов (в этой сессии не проверялось; публикация запрещена).

## Целевая архитектура

```
alxprgs_sso/
├── __init__.py          # стабильный реэкспорт
├── config.py            # SSOConfig (frozen dataclass/pydantic)
├── errors.py            # иерархия из common-contract
├── models.py            # TokenSet, UserClaims, IdTokenClaims, StepUp*
├── http.py              # AsyncHttpTransport: httpx.AsyncClient, таймауты, без redirects
├── discovery.py         # DiscoveryDocument + кэш
├── jwks.py              # JwksCache (TTL, stale, force-refresh, single-flight asyncio.Lock)
├── claims.py            # валидация профилей (один источник с vectors)
├── flow.py              # PKCE/state/nonce, authorization_url, exchange
├── client.py            # SSOClient (async-first)
├── sync.py              # SyncSSOClient-обёртка (опционально)
├── step_up.py           # StepUpClient
├── stores.py            # Protocol FlowStore (RP-owned), InMemoryFlowStore (dev)
└── fastapi.py           # SSOFastAPI: зависимости и модели
```

Правила:
- **Async-first**: все сетевые операции `async`; синхронная обёртка отдельная и не блокирует event loop из async-кода.
- pydantic v2 для моделей, `py.typed`, mypy strict для публичного API.
- Python ≥3.11 (как сервер), CI 3.11–3.13.
- Зависимости: `httpx`, `pyjwt[crypto]` (или `joserfc`), `pydantic`; extra `fastapi`.
- Никаких импортов `app.*` сервера.

## Публичные интерфейсы (проект)

```python
from alxprgs_sso import SSOClient, SSOConfig, UserClaims, TokenSet
from alxprgs_sso.fastapi import require_user, require_role, require_scope

config = SSOConfig(
    issuer="https://auth.alxprgs.tech",
    client_id="client_portal",
    client_secret=os.environ["CLIENT_SECRET"],   # SecretStr
    redirect_uri="https://portal.alxprgs.tech/callback",
    scopes=("openid", "profile", "email"),
)

sso = SSOClient(config)                 # создаёт и переиспользует httpx.AsyncClient

flow = await sso.start_authorization()  # AuthorizationRequest(url, code_verifier, state, nonce)
# RP сохраняет flow у себя (FlowStore), привязанно к HttpOnly cookie браузера
tokens = await sso.exchange_code(code=code, flow=saved_flow)
user: UserClaims = await sso.validate_access_token(tokens.access_token, audience=config.client_id)
id_claims = await sso.validate_id_token(tokens.id_token, nonce=saved_flow.nonce)

new_tokens = await sso.refresh(tokens.refresh_token)
await sso.revoke(tokens.refresh_token)
logout_url = sso.logout_url(id_token_hint=tokens.id_token, post_logout_redirect_uri=...)
```

FastAPI:

```python
security = SSOFastAPI(sso)

@app.get("/profile")
async def profile(user: UserClaims = Depends(security.require_user())) -> dict:
    return {"sub": user.sub, "username": user.preferred_username}

@app.get("/admin")
async def admin(user: UserClaims = Depends(security.require_role("admin"))) -> dict:
    return {"sub": user.sub}
```

- `require_user` проверяет Bearer access token и возвращает `UserClaims`.
- `require_role`/`require_scope` проверяют claims; admin в роли не расширяет scope (сохранить текущее поведение или явно задокументировать).
- 401 с `WWW-Authenticate: Bearer`, 403 при недостатке прав; различать `invalid_token` и `insufficient_scope`.
- Никакого хранения RP-сессий внутри SDK; максимально предоставить протокол `FlowStore` и пример.

## Отличия от текущего пакета

| Сейчас | Предлагается |
| --- | --- |
| issuer по умолчанию = server_url | явный issuer + discovery |
| синхронные verify внутри async | async API, sync-обёртка отдельно |
| audience опционален | обязательный параметр проверки |
| копии серверных профилей | общий источник test vectors + документированный профиль |
| нет discovery | discovery с кэшем и проверкой issuer |
| нет `py.typed`? | явный typing-контракт |
| step-up в одном client.py | отдельный модуль |

## Обратная совместимость

- Сохранить существующие имена (`SSOClient`, `SSOFastAPISecurity`, `UserClaims`, `TokenResponse`, `StepUp*`) как re-export, пометив устаревшие сигнатуры.
- Новый API добавлять рядом; удаление — только major-версия.
- `generate_authorization_url` (без nonce) пометить deprecated, но не удалять до major.

## Упаковка

- `pyproject.toml` (hatchling или setuptools), wheel + sdist, `requires-python = ">=3.11"`.
- Публикация: PyPI Trusted Publishing через GitHub OIDC (без долгоживущего токена), только из защищённого environment и тега.
- Зависимости зафиксированы lock-файлом; в библиотеке — широкие диапазоны, в приложении потребителя — lock.
- Лицензия: закрытый проект; не добавлять открытую лицензию без решения владельца.

## Тестирование

- Unit: flow generation, JWKS rotation, validation матрица, redaction.
- Contract: общие vectors (см. compatibility-testing).
- FastAPI: TestClient с фиктивным OP, различие 401/403/503.
- Интеграция: реальный SSO в Docker (отдельный job), не в unit.
- Без сети: httpx MockTransport.

## Совместимость с существующим API 0.3.0

Публичная поверхность 0.3.0 (сохраняется полностью в 0.x):

- `alxprgs_sso`: `SSOClient`, `UserClaims`, `TokenResponse`, `WebSessionInfo`, `StepUpPlan`, `StepUpRequest`, `StepUpProof`, `StepUpProofClaims`, исключения `SSOError`, `ConfigurationError`, `InvalidTokenError`, `TokenExpiredError`, `InsufficientPermissionsError`, `StepUp*`, `__version__`.
- `SSOClient`: конструктор (`server_url`, `client_id`, `client_secret`, `jwks_cache_ttl_seconds`, `verify_ssl`, `expected_issuer`, `expected_audience`, `max_stale_seconds`, `transport_profile`) и методы `get_jwks`, `get_jwks_async`, `verify_access_token`, `start_authorization`, `generate_authorization_url`, `verify_id_token`, `handle_web_callback`, `create_logout_url`, `exchange_code_for_tokens`, `refresh_token`, `revoke_token`, `create_step_up_request`, `build_step_up_url`, `consume_step_up_proof`.
- `alxprgs_sso.fastapi`: `http_bearer`, `SSOFastAPISecurity.get_current_user`, `require_role`, `require_scope`.

Добавлять можно: `SSOConfig`, async-варианты, discovery, `FlowStore`, `aclose`, новые модели. Нельзя менять сигнатуры и семантику существующих без следующего major.

## Изменения, требующие major-версии

1. Удаление/переименование любого экспортируемого символа.
2. Несовместимое изменение сигнатуры (включая обязательный новый параметр без default).
3. Превращение `verify_access_token` в обязательный `audience`-параметр без default (рекомендуется сделать в 1.0; до этого — default `client_id` с предупреждением в документации).
4. Изменение иерархии исключений или имён классов.
5. Изменение семантики `transport_profile`/`verify_ssl`/`server_url`.
6. Изменение полей моделей (`UserClaims`, `TokenResponse`, `StepUp*`) несовместимым образом.
7. Смена sync-API на async без сохранения sync-обёртки.
8. Удаление поддержки Python 3.11.
9. Переименование FastAPI-зависимостей.

Изменения поведения, закрывающие уязвимость (например, отказ от небезопасного fallback issuer), могут выйти в patch/minor с advisories и явной миграционной заметкой; сохранение небезопасного поведения ради совместимости запрещено.

## Политика deprecation

- В 0.x: `DeprecationWarning` + docstring `.. deprecated::` + запись в CHANGELOG.
- Минимум один minor-релиз до удаления; удаление — только в 1.0.0 или следующем major.
- Никогда не deprecated проверку безопасности: она исправляется сразу (с advisories).
- Для Rust: `#[deprecated(since = "...", note = "...")]`.
- Документация: таблица «символ → замена → версия удаления».
- Запрещено «deprecated», но оставленное небезопасным поведением по умолчанию.

## HTTP-клиент

- `SSOClient` не создаёт новый `httpx.AsyncClient` на каждый вызов.
- `aclose()`/`async with` обязательны; sync-фасад закрывает свой `httpx.Client`.
- В `handle_web_callback` запрещены блокирующие сетевые вызовы: только async (`verify_*_async`).

## Обязательные проверки безопасности

Не отключаются конфигурацией: RS256 allowlist, issuer, audience, exp/nbf/iat с ограниченным skew, `token_use`, nonce для ID token, state в callback, PKCE S256, TLS verify, bounded JWKS/токены. Настраиваются только таймауты, TTL кэша, proxy (явно), skew в допустимых границах.

## Открытые вопросы

1. Нужен ли sync-фасад в первой версии?
2. Поддерживать ли Starlette без FastAPI?
3. Оставить ли в SDK управление cookie-сессией RP как опциональный helper?
4. Минимальная версия Python (3.11 или 3.12)?
