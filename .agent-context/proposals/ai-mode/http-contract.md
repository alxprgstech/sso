# HTTP-контракт AI Mode

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Предложение, 2026-12-16.
> Применяется только к allowlist v1: `/privacy`, `/terms`, `/cookies`, `/data-consent`.

## Параметр `ai_mode`

| Значение | Результат |
| --- | --- |
| отсутствует | HTML, если `Accept` не предпочитает `text/markdown` |
| `1`, `on`, `true` | Markdown (`text/markdown; charset=utf-8`) |
| `0`, `off`, `false` | HTML |
| неизвестное (`yes`, `2`, пустое) | `400 Bad Request`, `text/plain; charset=utf-8`, без отражения значения |
| повторяющийся параметр | `400 Bad Request` (решение: отклонять, как `/oauth/*` отклоняет дубли) |

Query-параметр имеет приоритет над `Accept`.

## `Accept`

- Без `ai_mode`: разбор по quality values.
  - Если `text/markdown` присутствует и его `q` больше, чем у `text/html`/`*/*` → Markdown.
  - `Accept: text/markdown, text/html;q=0.9` → Markdown.
  - `Accept: */*` → HTML (текущее поведение).
  - `Accept: text/markdown;q=0` → HTML.
- `ai_mode=0/off` отменяет Markdown, даже если `Accept` его требует.
- `Accept` с непарсимыми значениями → игнорировать некорректные элементы (HTML fallback), не 500.

## Методы

- `GET` и `HEAD` поддерживаются для allowlist; `HEAD` возвращает те же заголовки без тела.
- Другие методы на этих путях: прежнее поведение (SPA/nginx), Markdown не включается.

## Ответы

| Свойство | Markdown | HTML |
| --- | --- | --- |
| `Content-Type` | `text/markdown; charset=utf-8` | `text/html; charset=utf-8` |
| `Vary` | `Accept` (и `ai_mode`, если используется кэш по URL) | без изменений |
| `Cache-Control` | `public, max-age=300, must-revalidate` | существующая политика |
| `ETag` | SHA-256 содержимого (strong или weak) | существующая |
| `Content-Length` | из тела | существующая |
| `X-Content-Type-Options` | `nosniff` | уже есть |
| `Referrer-Policy` | `no-referrer` | уже есть |

- Кодировка всегда UTF-8.
- Ошибки:
  - `400` для неверного `ai_mode`/дублей, тело `text/plain`, без HTML SPA.
  - `404`/`405` по существующим правилам nginx.
  - `503` при maintenance mode (nginx отдаёт maintenance page; для `Accept: text/markdown` допустимо вернуть минимальный Markdown/plain, но это отдельное решение; по умолчанию не менять).
- Redirects: Markdown-режим не должен добавлять новые redirects; канонический URL остаётся тем же. Trailing slash: `/privacy/` ведёт себя как существующий SPA-маршрут (React Router) — decide: включать только точный путь без слэша.
- OAuth/OIDC endpoints и JSON API никогда не получают Markdown.

## Содержимое Markdown (шаблон)

```markdown
# Политика конфиденциальности

- Документ: privacy
- Версия: 2026-10-03
- Статус: draft
- Источник: https://auth.alxprgs.tech/api/v1/legal/documents

Параграф 1...

Параграф 2...
```

Правила:
- Заголовок = `title`; поля версии/статуса из `DOCUMENTS`.
- Каждый параграф — обычный текст с пустой строкой; без HTML-тегов.
- Если параграф содержит Markdown-спецсимволы, они экранируются либо (решение) трактуются как обычный текст в fenced-подобном виде: безопаснее экранировать `\`, `*`, `_`, `` ` ``, `#`, `[`, `]`, `<`, `>`, `|`.
- Никаких ссылок на внутренние endpoints, административные пути, формы, CSRF, cookies, JS.
- Не включать скрытые поля/диагностику/персональные данные.
- Не добавлять инструкции, адресованные AI-агенту (prompt injection).

## Примеры

```
GET /privacy HTTP/1.1
Host: auth.alxprgs.tech
Accept: text/markdown
→ 200 text/markdown

GET /privacy?ai_mode=1
→ 200 text/markdown

GET /privacy?ai_mode=0  (Accept: text/markdown)
→ 200 text/html

GET /privacy?ai_mode=maybe
→ 400 text/plain

GET /login?ai_mode=1
→ HTML SPA (не allowlist; параметр игнорируется)

POST /privacy?ai_mode=1
→ не Markdown

GET /oauth/authorize?ai_mode=1
→ прежний OAuth-ответ (параметр не влияет)

GET /api/v1/legal/documents?ai_mode=1
→ JSON (не меняется)
```

Открытый вопрос: должен ли `ai_mode` на не-allowlist путях игнорироваться (рекомендуется) или давать 400? По умолчанию — игнорироваться, чтобы не создавать новый оракул существования маршрутов.
