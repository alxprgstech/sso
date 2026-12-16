# План приёмки AI Mode

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Предложение, 2026-12-16.
> Реализация не входит в текущую сессию.

## 1. Обычный HTML не изменился

- [ ] `/privacy`, `/terms`, `/cookies`, `/data-consent` без параметров и с `Accept: text/html` идентичны текущему SPA-поведению.
- [ ] `/login`, `/admin`, `/account/*`, `/verify-email`, `/step-up/*` без изменений.
- [ ] OAuth/OIDC endpoints не меняют формат.

## 2. Markdown на allowlist

- [ ] `?ai_mode=1`, `?ai_mode=on`, `?ai_mode=true` → `200`, `Content-Type: text/markdown; charset=utf-8`.
- [ ] `?ai_mode=0/off/false` → HTML.
- [ ] `Accept: text/markdown` (без параметра и с `q`-приоритетом) → Markdown.
- [ ] `Accept: text/markdown;q=0` → HTML (или 406, если HTML тоже запрещён).
- [ ] `Accept: text/markdown, text/html;q=0.9` → Markdown; `text/html, */*;q=0.1` → HTML.
- [ ] `Accept: */*` и `Accept: text/*` → HTML (tie-break).
- [ ] `Accept: application/json` → 406 c `Vary: Accept`.
- [ ] Некорректный `q` не приводит к 500.
- [ ] `ai_mode` имеет приоритет над `Accept`; конфликт `ai_mode=1` + `Accept: text/markdown;q=0` → 406.
- [ ] `HEAD` возвращает те же заголовки без тела.
- [ ] Неизвестный `ai_mode` → 400 без отражения значения, `no-store`.
- [ ] Повторяющийся `ai_mode` → 400.
- [ ] `If-None-Match` с ETag Markdown → 304 без тела, с `Vary`/`ETag`; ETag HTML не совпадает.
- [ ] `ai_mode` входит в ключ кэша: два URL кэшируются независимо.
- [ ] UTF-8, кириллица, Markdown-спецсимволы экранированы.

## 3. Неподдерживаемые маршруты

- [ ] `/login?ai_mode=1`, `/admin?ai_mode=1`, `/account?ai_mode=1`, `/step-up/x?ai_mode=1` → прежний HTML/поведение.
- [ ] `/oauth/authorize?ai_mode=1`, `/oauth/token?ai_mode=1`, `/oauth/userinfo?ai_mode=1` → прежние протокольные ответы.
- [ ] `/api/v1/legal/documents?ai_mode=1` → JSON без изменений.
- [ ] `/verify-email?ai_mode=1` → без Markdown.

## 4. Аутентификация и приватность

- [ ] Markdown не содержит CSRF, cookies, токенов, скрытых полей, `/admin`, внутренних путей, IP, персональных данных.
- [ ] Markdown не требует и не использует SSO-сессию.
- [ ] Отправка `Cookie: __Host-alx_session=...` не меняет содержимое.
- [ ] Нет новых сетевых вызовов (статический анализ).

## 5. Кеш и заголовки

- [ ] `Vary: Accept` присутствует и на HTML, и на Markdown allowlist-ответах.
- [ ] `Cache-Control` Markdown = `public, max-age=300, must-revalidate`; HTML сохраняет текущую политику; 400/406 — `no-store`.
- [ ] ETag Markdown и HTML различаются; меняется при изменении документа/версии.
- [ ] `304` работает для каждого представления отдельно и не содержит тела.
- [ ] `X-Content-Type-Options: nosniff`.
- [ ] `Content-Type` соответствует телу (никакой подмены).
- [ ] Maintenance mode: allowlist-путь при наличии маркера отдаёт 503 (HTML maintenance), не Markdown.
- [ ] `/privacy/` (со слэшем) остаётся SPA HTML и не ломается.

## 6. Содержательная согласованность

- [ ] Markdown и HTML содержат одинаковый набор параграфов, версию и статус (сравнение по источникам `legal.py`).
- [ ] Порядок разделов сохранён.
- [ ] Таблицы/списки/ссылки/изображения: в v1 тексты не содержат таблиц; если появятся, план обновить.

## 7. Производительность

- [ ] Размер Markdown < HTML+JS+CSS, необходимых для той же страницы (измерено по методике `performance.md`).
- [ ] Время генерации измерено и не является узким местом.
- [ ] Нет роста памяти/утечек при повторных запросах.

## 8. Инструменты

- [ ] `nginx -t` в контейнере.
- [ ] pytest: unit для рендера (тексты, экранирование, allowlist), HTTP-контракт через TestClient.
- [ ] Playwright: HTML-страницы не изменились.
- [ ] Проверка секретов и линтеры.

## 9. Критерии готовности Issue

- Allowlist явно задан и покрыт тестами.
- Все пункты 1–8 выполнены или явно отмечены как ограничение.
- Документация (`docs/api.md`, README) обновлена.
- Ничего не развёрнуто.
