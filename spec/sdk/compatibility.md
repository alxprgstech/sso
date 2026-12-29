# Проверка совместимости SDK: три уровня, разные доказательства

1. **Форма и профиль.** `vectors/v1/cases.json` — канонические шаблоны, `cases.schema.json` описывает язык вариантов. `generate.py` подписывает тестовые утверждения через PyJWT и cryptography (только эфемерные ключи), материализует `bundle.schema.json`. Изменения дат — секунды относительно времени генерации. Для документированного wall-clock нужен свежий bundle; `--now EPOCH` предназначен для воспроизводимой формы payload/проверок с соответствующими часами. Приватный ключ не сериализуется. Никогда не загружайте bundle/токены в отчёт.
2. **Одинаковые входы и HTTP-ошибки.** Серверная reference проверяет подпись, issuer, audience и даты библиотекой JOSE, вызывает реальный backend `validate_claims`, проверяет binding RP. Python и Rust самостоятельно получают JWKS по loopback HTTP и вызывают публичные SDK. `check.py` требует точного совпадения множества имён и всех нормализованных verdict. `http.json` задаёт одинаковые ошибки HTTP/JSON для обоих клиентов. Ошибка сети, неизвестный key ID и отказ политикой проверяются как разные исходы. Mock также поддерживает подмену набора ключей, смену ответов, задержку/5xx и невалидный JSON — без внешнего upstream. Не считается реальным SSO.
3. **Реальный SSO.** `tests/sdk_contract_live.py` запускает фактический FastAPI через Uvicorn на эксклюзивном 127.0.0.1 порту. Сетевые запросы двух SDK обрабатывает тот же серверный код, выдающий и проверяющий токены, с PostgreSQL с обязательным маркером владения. Только тестовые обычные пользователи/клиенты и временные ключи. Для обоих языков проверяются public/confidential PKCE, UserInfo, refresh rotation и отказ семье после replay, revoke, logout с прекращением браузерной сессии, opt-in step-up через настоящий пароль пользователя/CSRF, одноразовый redeem, отказ по политике и replay; с реальным JWKS — rollover, старый+новый kid в overlap, retire, истекший токен и несовпадение aud/iss. Тестовые секреты передаются адаптерам через stdin; в receipt сохраняются только версии и итог. Реальный SMTP/SSO production не нужны.

## Запуск

В корне checkout, с установленными locked Python test dependencies, Rust, и **двумя SDK этой ревизии**:

```sh
python -m pip install --require-hashes -r requirements-lock-hashed.txt
python -m pip install --only-binary=:all: --require-hashes -r scripts/sdk_contract/schema-requirements.txt
PYTHONPATH=backend python scripts/sdk_contract/test_fixture.py
PYTHONPATH=backend python scripts/sdk_contract/check.py --report sdk-report.json
```

Это synthetic gate. Для реального запуска нужен **отдельный** локальный тестовый PostgreSQL по правилам [G4-DB](../../docs/testing/README.md), применённые миграции и маркер на пустой БД. Не используйте рабочую БД и не создавайте маркер для неизвестной БД. После безопасной подготовки:

```sh
PYTHONPATH=.:backend:packages/python-sdk python -m pytest -q tests/sdk_contract_live.py --tb=short
```

Файл явно выбирается отдельным gate, чтобы отсутствие Rust в обычном Python unit-контуре не маскировалось под пройденную совместимость. Нет ни skip, ни автоматического переключения на mock. `--adapter reference|python|rust` помогает локализовать регрессии, но только `--adapter all` подтверждает дифференциальный gate.

## Матрица и отчёты

- В [workflow](../../.github/workflows/sdk-contract.yml) компактный PR gate: текущий сервер, Python 3.12, Rust stable. Расширенный ручной gate: CPython 3.11/3.12/3.13 × Rust MSRV 1.100.0/stable × текущий/предыдущий SSO. Это 12 комбинаций, не обещание, что все они были запущены локально. Не требует production keys, реального email или privileged Docker socket внутри backend. CI запускает PostgreSQL в pinned Docker service и собирает штатный backend/Dockerfile из выбранной серверной ревизии для реальных public/confidential flow. В контейнер OP не монтируется Docker socket. Ротация тестового ключа проверяется с отдельным Uvicorn на loopback, без административного HTTP endpoint для ротации. Без Docker в локальном режиме используются тот же Uvicorn и PostgreSQL. Конфигурация Docker job не означает, что именно этот job уже был исполнен. Production Compose/TLS/прокси — отдельная приёмка.
- Предыдущая minor: зафиксирована конкретная ревизия 0.2.0 `8c38d78c01fb5fd2763b7c3c29d4fa3d18e64292` с external step-up, а не произвольный ранний 0.2.x. Checkout её server и миграций не заменяется новой веткой; подставляются лишь проверяемые SDK и общий сценарий. Синтетическая reference использует текущий признанный профиль, live gate проверяет обе серверные ревизии.
- Холодный кэш покрывается fresh driver, warm/refresh/stale и backoff — в нативных тестах кэшей каждого SDK; rollover и retirement подтверждаются свежими клиентами через фактический JWKS. После удаления ключа существующее окно кэша RP действует до заданной политики; retirement не означает глобального мгновенного отзыва JWT. Таймауты на неидемпотентных запросах не дают права на автоматический повтор.
- Изоляция: TLS/DNS на внешних сервисах, production deploy, load и способ хранения реальных секретов RP не проверяются. Раздельно фиксируйте версию vectors, SHA сервера, реально запущенные интерпретаторы и результаты (не логируйте недоверенные тела HTTP).

## Локальная приёмка накопительного Draft #74

| Python | Rust MSRV 1.100.0 | Rust stable 1.101.0 |
|---|---|---|
| 3.11.18 | 28 signed + 12 HTTP PASS | 28 signed + 12 HTTP PASS |
| 3.12.16 | 28 signed + 12 HTTP PASS | 28 signed + 12 HTTP PASS |
| 3.13.5 | 28 signed + 12 HTTP PASS | 28 signed + 12 HTTP PASS |

Во всех шести сочетаниях 28 подписанных вариантов прошли серверный reference, Python и Rust; 12 HTTP ошибок совпали у обоих SDK. Независимое ревью выявило и устранило три расхождения HTTP (malformed step-up, step-up 503, refresh 429), повторены все шесть сочетаний. Пять проверок схем/корпуса/mock также PASS. Локальные receipts явно фиксируют dirty checkout; настоящий SHA в отчёте CI получается только из чистого checkout.

На фактическом loopback OP (Uvicorn/FastAPI и свежий PostgreSQL 17 со штатной меткой) текущая и предыдущая 0.2.0 ревизии отдельно прошли по 6 сквозных сценариев двух SDK, включая public/confidential PKCE, refresh family replay, revoke/logout, proof expiry/replay и rotation/retirement. Дополнительно выполнены реальные runtime lanes Python 3.11/3.12/3.13 и Rust MSRV/stable на обоих OP. Тест rotation выполняет отдельные SDK-процессы до/после смены ключа; поведение тёплого кэша покрывают unit-тесты. Реальная Docker CI-матрица, DNS/TLS production, публикация SDK и почтовая доставка здесь не выполнялись.
