# AI-friendly Markdown Mode: предложение

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Дата: 2026-12-16 · Статус: предложение (не реализовано).
> Связанный Issue: #70.

## Назначение

Дать AI-ассистентам и программным агентам компактное Markdown-представление **той же публичной информации**, что доступна человеку в HTML, без дополнительных полномочий и без выполнения JavaScript.

## Ключевые факты текущей реализации

- Frontend — SPA React; nginx отдаёт `index.html` (1 360 байт) на все не-API пути, содержимое рендерится JavaScript.
- Публичные информационные страницы: `/privacy`, `/terms`, `/cookies`, `/data-consent` (`frontend/src/App.tsx:45,223`), данные берутся из `GET /api/v1/legal/documents`.
- Единственный источник юридических текстов: `backend/app/legal.py` (`DOCUMENTS`, `REQUIRED_DOCUMENTS`).
- `/llms.txt` уже существует как статический файл (`frontend/public/llms.txt`, 1 451 байт).
- `/verify-email` содержит токен и интерактивное подтверждение; `/login`, `/admin`, `/account*`, step-up, deletion и OAuth endpoints интерактивны/приватны.

## Вывод о применимости

Markdown Mode имеет смысл только для allowlist публичных информационных страниц (в v1 — четыре юридических документа). Всё остальное исключается: страницы входа, MFA, passkey, step-up, OAuth authorize/token/callback, административные и пользовательские страницы, восстановление доступа, verify-email.

## Документы

| Документ | Содержание |
| --- | --- |
| [route-classification.md](route-classification.md) | Все маршруты и решение по каждому |
| [architecture-options.md](architecture-options.md) | Варианты A–D и рекомендация |
| [http-contract.md](http-contract.md) | Точная семантика параметров и заголовков |
| [security-model.md](security-model.md) | Границы доверия и запреты |
| [performance.md](performance.md) | Методика измерений, без выдуманных чисел |
| [acceptance-plan.md](acceptance-plan.md) | План проверки |

## Рекомендуемая архитектура (кратко)

Единый источник содержимого (backend `legal.py`) → серверный рендер Markdown в backend-эндпоинте → nginx направляет allowlisted-пути с `ai_mode`/`Accept: text/markdown` в backend; HTML-путь не меняется. Без headless-браузера, без новых полномочий.
