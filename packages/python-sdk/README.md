# Python SDK ALXPRGS SSO

Версия продукта и пакета — 0.3.0; источник истины — корневой `VERSION`. Код закрытый, SDK не опубликован в публичном registry. SDK не импортирует серверные `app.*` модули.

Сборка и установка из проверенного локального артефакта:

```bash
python -m build --no-isolation packages/python-sdk --outdir dist/sdk
python -m pip install --require-hashes -r requirements-lock-hashed.txt
python -m pip install --no-deps --no-build-isolation dist/sdk/alxprgs_sso-0.3.0-py3-none-any.whl
```

Зависимости и их точные версии находятся в `packages/python-sdk/pyproject.toml` и `requirements-lock.txt`. Для проверки примеров устанавливайте wheel в чистую среду; `PYTHONPATH` не должен подменять установленный SDK исходниками.

`SSOClient` загружает `/.well-known/jwks.json`, кэширует публичные RSA ключи и проверяет RS256, issuer, audience, обязательные claims, их типы и времена. Некорректный или чрезмерный `kid` отвергается до загрузки JWKS. `verify_access_token` принимает только Access Token; `verify_id_token` проверяет отдельный ID-профиль и ожидаемый nonce. ID Token не используется как Bearer для API.

Рекомендуемый веб-поток:

```python
import os
from alxprgs_sso import SSOClient

client = SSOClient(
    server_url="https://auth.alxprgs.tech",
    client_id="client_portal_app",
    client_secret=os.environ["CLIENT_SECRET"],
)

authorization_url, verifier, state, nonce = client.start_authorization(
    redirect_uri="https://portal.alxprgs.tech/callback",
    scope="openid profile email",
    prompt="login",
    max_age=300,
)


# Сохраните verifier/state/nonce и redirect_uri в одноразовой серверной записи
# потока, привязанной к случайному HttpOnly cookie браузера. Перенаправьте на URL.
# На callback погасите эту запись атомарно, затем вызовите:
async def complete_callback(code, received_state, saved_flow):
    return await client.handle_web_callback(
        code=code,
        state=received_state,
        expected_state=saved_flow.state,
        code_verifier=saved_flow.verifier,
        redirect_uri="https://portal.alxprgs.tech/callback",
        expected_nonce=saved_flow.nonce,
        max_age=300,
    )
```

Возвращённый `WebSessionInfo` содержит проверенный `user` и токены. Храните его на сервере; браузеру выдавайте случайный непрозрачный ID в host-only Secure/HttpOnly cookie. Не печатайте токены, не передавайте их в URL страницы приложения и не сохраняйте в localStorage/sessionStorage. Обрабатывайте protocol error callback, не принимая его как успешный вход. Трёхэлементный `generate_authorization_url` сохранён для совместимости, но не рекомендуется: он не возвращает nonce для безопасного callback.

`refresh_token` — совместимый низкоуровневый обмен; предпочтительный `refresh(..., expected_subject=...)` проверяет новые токены и subject. Заменяйте сохранённый refresh немедленно и атомарно. Повтор старого refresh отзывает семейство. `revoke_token` относится к OAuth refresh grants, а не к OP browser cookie. `create_logout_url(id_token_hint, post_logout_redirect_uri, state)` требует ID Token текущей RP-сессии и заранее зарегистрированный точный redirect. RP также удаляет свою локальную сессию; logout OP не является back-channel уведомлением всех RP.

## Transaction step-up

0.3.0 добавляет `create_step_up_request`, `build_step_up_url` и `consume_step_up_proof` для hosted подтверждения конкретной операции. Требуется confidential client и серверная политика `step_up_enabled`/actions/assurance; recovery code не участвует. SDK хранит state/nonce/PKCE в `StepUpRequest`, обязательно погашает code на сервере и проверяет JWT `external_step_up_proof` (issuer, audience, subject, action, payload hash, acr/amr, nonce, TTL). Подпись сама по себе не даёт одноразовости. Подробный пример и ограничения — [docs/sdk.md](../../docs/sdk.md#cross-application-transaction-step-up-030).

FastAPI API-защита:

```python
from fastapi import Depends, FastAPI
from alxprgs_sso import SSOClient, UserClaims
from alxprgs_sso.fastapi import SSOFastAPISecurity

app = FastAPI()
security = SSOFastAPISecurity(
    SSOClient(
        server_url="https://auth.alxprgs.tech",
        client_id="client_my_service",
    )
)


@app.get("/profile")
def profile(user: UserClaims = Depends(security.require_scope("profile"))):
    return {"subject": user.sub, "username": user.preferred_username}


@app.get("/admin")
def admin(user: UserClaims = Depends(security.require_role("admin"))):
    return {"subject": user.sub}
```

`UserClaims.scope`/`scopes` содержат проверенные scopes; username/email могут отсутствовать без `profile`/`email`. `require_scope` не предоставляет admin обхода. Роли и scopes проверяются независимо; при необходимости endpoint применяет обе зависимости. В текущем `require_role` admin удовлетворяет проверке роли, что не расширяет scopes.

Автономная проверка JWT на RP не проверяет каждое изменение account state в БД OP. Уже выданный Access Token может оставаться приемлемым на автономном RP до короткого TTL; OP UserInfo и новые grants проверяют текущую security revision. Примеры `examples/client1`, `examples/client2` используют реальные state/nonce/PKCE и серверное хранение, но их память процесса — демонстрационный single-worker store, не production persistence.


При max_age SDK требует auth_time integer и проверяет его возраст. Для max_age=0 предусмотрено строго ограниченное окно доставки callback5s с целочисленной точностью NumericDate; auth_time старше5s отвергается. Это локальное решение о доставке, не разрешение OP переиспользовать прежний login: сервер связывает fresh request и новую аутентификацию, nonce остаётся обязательным. Для ненулевого max_age дополнительных5s нет. JWKS загружается потоково до64KiB, набор1–16 уникальных public RSA≥2048 проверяется до кэширования. Некорректный ответ не заменяет последний проверенный набор; после max_stale_seconds сеть должна восстановиться, иначе отказ.
Основание auth_time/max_age — [OpenID Connect Core, раздел3.1.3.7](https://openid.net/specs/openid-connect-core-1_0.html#IDTokenValidation); NumericDate и ограничение окна доставки учитываются явно.

## Сборка и границы проверки

Версия — корневой VERSION, публичная публикация пакета не подтверждается README. Полный поток start_authorization/handle_web_callback, настройка expected_issuer и сборка wheel описаны в [SDK](../../docs/sdk.md). Интеграция требует установленного пакета, без импорта backend. [Чистая среда и проверки](../../docs/testing/README.md). Прежние результаты читаются с датой/SHA.

## Unreleased: transport policy

SSOClient по умолчанию принимает только HTTPS, certificate verification обязательна. `verify_ssl=False` запрещён в любом профиле. Для локального HTTP явно передайте `transport_profile="local"`; допустимы только localhost и loopback IP, включая IPv6. Это несовместимое изменение, VERSION 0.3.0. Не выводите server URL с userinfo; userinfo/query/fragment в URL сервера отвергаются. Demo uses `SSO_TRANSPORT_PROFILE=local` только для локального стенда.

## Асинхронный API и договор SDK v1 (#67)

Экземпляр `SSOClient` создаётся один раз на event loop; `async with client` или
`await client.aclose()` в shutdown приложения освобождает пул. По умолчанию:
TLS с проверкой сертификата, 5 с на соединение и общий async дедлайн 15 с, без
HTTP redirects, неявного proxy и переноса cookies между пользователями.
Sync compatibility использует ограничение размера/deadline на чтение тела и timeout ожидания заголовков, не запускайте sync API в event loop. Проверенные метаданные discovery кэшируются; JWKS ограничен 64 КиБ и 16 ключами.
При временной недоступности сети/5xx допустим только ограниченный stale cache.
Некорректный набор ключей и HTTP 4xx не являются основанием для stale.
Подмена issuer или endpoint блокируется. ALXPRGS SDK поддерживает канонические
пути под явно настроенным transport или issuer. Установите `expected_issuer`
явно, если транспорт (в том числе loopback) отличается от идентичности OP.

```python
async with SSOClient(transport_url, client_id, expected_issuer=issuer) as client:
    metadata = await client.discovery()
    user = await client.validate_access_token(access_token, audience=resource_id)
    identity = await client.validate_id_token(id_token, nonce=saved_nonce)
```

Проверенный `user.amr`, `acr`, `auth_time`, `security_revision` информируют RP;
объектные права и политику приложения SDK не выбирает. Для FastAPI есть
асинхронные `Depends(security.require_user())`, `require_role`, `require_scope`.
Неверный Bearer даёт 401, недостаточные права дают 403, недоступные ключи
и другие временные отказы проверяющего сервиса дают 503 (не ложный logout).
Существующие синхронные `verify_*` и `get_current_user` остаются для совместимости;
не вызывайте их в event loop. Вместо устаревшего `generate_authorization_url`
используйте `begin_flow` либо `start_authorization` с сохранением nonce.
Хранение RP-сессии не входит в SDK.

[Полный async callback с одноразовым состоянием и HttpOnly cookie](examples/async_callback.py)
работает на HTTPS в одном процессе. Задайте `SSO_URL`, `SSO_ISSUER`,
`SSO_CLIENT_ID`, `SSO_REDIRECT_URI` (фиксированный адрес этого callback),
при необходимости `SSO_CLIENT_SECRET`. Не включайте access-логи с query строки:
authorization code и state находятся в URL callback. Для production реализуйте
`FlowStore.put/take` с TTL, привязкой к браузеру и атомарным однократным извлечением.
После обмена храните токены только на сервере RP; результат `refresh(..., expected_subject=...)`
заменяет прежний набор после проверки, `revoke_token` отзывает заданный токен. Logout URL
содержит конфиденциальный hint: не логируйте URL и не помещайте его в HTML.

Для транзакции используйте `create_step_up_request` → `consume_step_up_proof`;
только успешный server-side redeem обеспечивает одноразовость. Отдельная
`verify_step_up_proof` проверяет уже полученный proof, но сама по себе **не**
подтверждает одноразовое погашение. Если frontend OP и его issuer находятся
на разных origins, задайте явно `step_up_frontend_url`; URL шага принимается
только под ожидаемым origin и с точным request token. Не выводите `model_dump()`
секретных типов: redaction распространяется на repr, а не на явную сериализацию.
