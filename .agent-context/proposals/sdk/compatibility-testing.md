# Совместимость и общие тесты

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Предложение, 2026-12-16.
> Связанный Issue: #69.

## Цель

Не допустить расхождения Python и Rust SDK (и обоих с сервером) в проверке токенов, кодах ошибок и step-up.

## 1. Общие test vectors (единый источник)

Каталог `vectors/v1/` в общем репозитории/каталоге спецификации:

```
vectors/v1/
├── keys/                     # только синтетические ключи, явно помеченные TEST ONLY
├── access_token/
│   ├── valid.json            # токен + ожидаемый результат
│   ├── expired.json
│   ├── wrong_aud.json
│   ├── wrong_iss.json
│   ├── id_token_as_access.json
│   ├── bad_alg.json
│   ├── unknown_kid.json
│   ├── bad_scope.json
│   └── bad_amr.json
├── id_token/...
├── step_up_proof/...
└── errors/                   # HTTP-ответы сервера → ожидаемый класс ошибки
```

Каждый vector:

```json
{
  "name": "access_token.wrong_audience",
  "issuer": "https://auth.alxprgs.tech",
  "jwks": {"keys": [...]},
  "token": "<synthetic>",
  "now": 1790000000,
  "expect": {"ok": false, "error": "InvalidTokenError", "reason": "audience_mismatch"}
}
```

Правила:
- Только синтетические ключи/токены с фиксированным временем; реальные секреты запрещены.
- Одинаковый JSON читают оба SDK (Rust serde, Python pydantic/json).
- Векторы версионируются; изменение поведения = новый файл/версия, не редактирование старого.
- Генератор векторов документирован (например, скрипт на Python, использующий только публичный профиль сервера).

## 2. Contract tests против реального SSO

- Docker-стенд SSO (backend + PostgreSQL) в CI отдельного SDK-репозитория или в SSO CI как downstream.
- Сценарии:
  1. authorization code + PKCE → token → UserInfo;
  2. refresh rotation → старый токен отозван;
  3. replay refresh → отзыв семейства;
  4. revoke;
  5. logout (сессия удалена, grants отозваны);
  6. key rotation: два ключа в JWKS, старый токен валиден до deadline;
  7. истёкший access token;
  8. wrong audience/issuer;
  9. step-up: create → hosted факторы → redeem → proof → replay отклонён;
  10. step-up policy denied/expired.
- Оба SDK прогоняют один и тот же набор сценариев и сравнивают результат по нормализованному коду ошибки.

## 3. Mock OIDC provider

- Лёгкий mock (в тестах SDK, не production) отдаёт discovery, JWKS, token, userinfo, revoke, step-up endpoints.
- Позволяет моделировать: смену ключей, задержки, 5xx, невалидные JSON, огромные ответы, неверные claims.
- Реальный SSO остаётся источником истины для контракта; mock не заменяет contract tests.

## 4. Матрица

| Ось | Варианты |
| --- | --- |
| SDK | Python 3.11/3.12/3.13; Rust MSRV и stable |
| SSO | текущая версия; предыдущий minor (обратная совместимость) |
| Профили | confidential, public (PKCE), step-up enabled/disabled |
| Транспорт | HTTPS (staging), loopback HTTP (local) |
| Кэш | холодный/тёплый/stale/force-refresh |
| Время | skew -60/0/+60 с |

## 5. Как избежать расхождения

1. Единая спецификация контракта + vectors как артефакт (версионируются).
2. Оба SDK проходят один CI-набор; падение вектора блокирует релиз.
3. Генерируемые модели/константы ошибок из одного источника (например, JSON-схема кодов ошибок).
4. Сервер также прогоняет векторы на своей стороне (для профилей claims), чтобы три реализации не расходились.
5. Запрещено копировать серверный `token_profiles.py` в SDK без проверки соответствия; лучше общий набор векторов.
6. Дифференциальный тест: один и тот же список векторов, сравнение нормализованного `Result` обоих SDK.

## 6. Обратная совместимость с SSO

- SDK версии N поддерживает SSO N и N-1 (по документации SSO).
- Изменения протокола → сначала SSO с обратной совместимостью (старые claims сохраняются), затем SDK.
- При удалении поддержки — major SDK и явная таблица.

## 7. Что не проверяется автоматически

- Реальная production-инфраструктура (DNS/TLS/SES/Sentry).
- Кросс-браузерная приёмка RP.
- Поведение под нагрузкой.

## 8. Критерии приёмки

- Все vectors проходят в обоих SDK.
- Contract-сценарии 1–10 зелёные в обоих SDK.
- Нормализованные коды ошибок совпадают.
- Отчёт CI сохраняет версию vectors и SHA SSO.
