# HTTP-контракт AI Mode

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Предложение, обновлено 2026-12-16.
> Применяется только к allowlist v1: `/privacy`, `/terms`, `/cookies`, `/data-consent`.

## Представления и ключ кэша

- Два представления одного ресурса: **HTML** (текущее SPA-поведение) и **Markdown**.
- `ai_mode` — **query-параметр**, поэтому он входит в URL и является частью ключа кэша: `/privacy` и `/privacy?ai_mode=1` — разные ключи.
- `Accept` не входит в URL, поэтому при content negotiation обязателен `Vary: Accept` **на обоих представлениях** (включая HTML), иначе общий кэш может отдать Markdown HTML-клиенту.
- Публичное кэширование допустимо только для гарантированно неперсонализированного содержимого. Четыре правовые страницы удовлетворяют этому (серверный статический текст, без cookie/PII). Если позже появится персонализация, ответ должен стать `private, no-store`.
- `ETag` считается от конкретного представления: `md-<sha256>` и `html-<sha256>` (включая версию документа). Один ETag на оба представления недопустим.

## Параметр `ai_mode`

| Значение | Результат |
| --- | --- |
| отсутствует | Content negotiation по `Accept` |
| `1`, `on`, `true` | Markdown (если `Accept` явно не запрещает `text/markdown`; иначе 406) |
| `0`, `off`, `false` | HTML (если `Accept` явно не запрещает `text/html`/`text/*`/`*/*`; иначе 406) |
| неизвестное (`yes`, `2`, пустое) | `400 Bad Request`, `text/plain; charset=utf-8`, без отражения значения, `Cache-Control: no-store` |
| повторяющийся | `400 Bad Request` (как `/oauth/*` отклоняет дубли) |

Query-параметр имеет приоритет над `Accept`, но не делает «недопустимый Accept» допустимым: при явном `q=0` для выбранного представления возвращается `406`.

## Разбор `Accept`

1. Разобрать media range (`type/subtype`, параметры, `q`), `*/*` и `text/*`; `q` по умолчанию 1.
2. `q=0` означает «не приемлемо»; некорректный `q` трактуется как 0 для этого диапазона.
3. Для каждого представления взять максимальный q по подходящим диапазонам; специфичный диапазон приоритетнее wildcard при равном q.
4. Если Markdown q > HTML q → Markdown; если HTML q ≥ Markdown q → HTML (сохраняем текущее поведение).
5. `*/*` и `text/*` одинаково подходят обоим представлениям → HTML по умолчанию.
6. Если ни одно представление не допустимо (все q=0) → `406 Not Acceptable` с `Vary: Accept` и `text/plain`.
7. Отсутствие `Accept` или пустое значение = `*/*` → HTML.
8. Ограничить длину заголовка (nginx уже ограничивает заголовки) и не логировать его.

Примеры:

```
Accept: text/markdown                    -> Markdown
Accept: text/markdown, text/html;q=0.9    -> Markdown
Accept: text/html, */*;q=0.1              -> HTML
Accept: */*                              -> HTML
Accept: text/markdown;q=0                 -> HTML
Accept: text/html;q=0, text/markdown;q=0  -> 406
Accept: application/json                 -> 406
```

## Методы

- `GET` и `HEAD` поддерживаются для allowlist; `HEAD` возвращает те же заголовки (включая `Content-Type`, `Vary`, `ETag`, `Content-Length`), без тела.
- Другие методы на этих путях: прежнее поведение (nginx/SPA); Markdown не включается.

## Условные запросы

- `If-None-Match` сравнивается с ETag выбранного представления (после negotiation). Совпадение → `304 Not Modified` с `ETag`, `Vary`, `Cache-Control`; без тела и без `Content-Type`.
- Слабые ETag (`W/"..."`) сравниваются по weak-правилам.
- `If-Modified-Since` поддерживается только если сервер отдаёт `Last-Modified`; в v1 не отдаём и игнорируем.
- `If-Match`/`If-Unmodified-Since` не нужны для GET/HEAD.

## Заголовки ответов

| Свойство | Markdown | HTML (allowlist) |
| --- | --- | --- |
| `Content-Type` | `text/markdown; charset=utf-8` | `text/html; charset=utf-8` |
| `Vary` | `Accept` | `Accept` |
| `Cache-Control` | `public, max-age=300, must-revalidate` | существующая политика (`expires -1`) |
| `ETag` | `"md-<sha256>"` | `"html-<sha256>"` (если вводится) |
| `X-Content-Type-Options` | `nosniff` | уже есть |
| `Referrer-Policy` | `no-referrer` | уже есть |
| `Content-Length` | из тела | из тела |

- Кодировка всегда UTF-8.
- 400/406: `Cache-Control: no-store`, без `ETag`.
- 304: без тела, с `ETag`, `Vary`, `Cache-Control`.

## Прямые редиректы и ошибки

- Markdown-режим не добавляет новых redirects; канонический URL не меняется.
- Точный путь без завершающего слэша — allowlist. `/privacy/` остаётся текущим SPA-маршрутом (HTML).
- `OPTIONS`/прочие методы не переводятся в Markdown.
- OAuth/OIDC endpoints и JSON API никогда не получают Markdown.

## Согласованность с nginx, SPA и maintenance

- Nginx обслуживает SPA через `try_files $uri $uri/ /index.html`; allowlist-маршруты должны быть exact `location = /privacy` и т.п., иначе `index.html` перехватит запрос.
- Maintenance: `if (-f /var/lib/alxprgs-sso/maintenance) { return 503; }` стоит до proxy/static в текущей конфигурации. Markdown не должен обходить maintenance: в v1 при maintenance возвращается существующая 503-страница (HTML) независимо от `Accept`; Markdown-maintenance не входит в v1.
- `error_page 503 /maintenance.html` с `internal` location сохраняется.
- Если negotiation выполняется в nginx через `map $http_accept`, повторить его тестами против backend-варианта; предпочтительнее делать negotiation в backend (вариант C), чтобы не дублировать логику в nginx.
- `ai_mode` в nginx (`$arg_ai_mode`) при дублях видит только первое значение; поэтому отклонение дублей должно выполняться в backend, либо семантика «первое значение» должна быть явно задокументирована. Рекомендуется backend.

## Содержимое Markdown (шаблон)

```markdown
# Политика конфиденциальности

- Документ: privacy
- Версия: 2026-10-03
- Статус: draft
- Источник: https://auth.alxprgs.tech/api/v1/legal/documents

Параграф 1...
```

Правила:
- Заголовок = `title`; версия/статус из `DOCUMENTS`.
- Каждый параграф экранируется как обычный текст (`\`, `*`, `_`, `` ` ``, `#`, `[`, `]`, `<`, `>`, `|`).
- Никаких внутренних endpoints, форм, CSRF, cookies, JS, диагностики, PII.
- Не добавлять инструкции, адресованные AI-агенту.

## Открытые вопросы

1. Возвращать ли 406 или HTML при `Accept: application/json`? (Предложено 406.)
2. Нужен ли Markdown для maintenance-страницы? (В v1 нет.)
3. Кто выполняет negotiation: nginx или backend? (Рекомендуется backend.)
