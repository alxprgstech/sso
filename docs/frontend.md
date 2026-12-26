# Frontend ALXPRGS SSO

Сверка документации: 26.10.2026, продукт 0.3.0. [Реестр и границы](index.md), [статус](status.md). Прежние измерения/PASS относятся к указанным датам и ревизиям.

Статус миграции: done в локальном scope FRONTEND-REDESIGN-01. Нормативный дизайн — [ALXPRGS Design Language v1](../ALXPRGS%20Design%20Language.md), решения — [ADR0021](adr/0021-frontend-design-platform.md), фактическая приёмка — [implementation report](https://github.com/alxprgstech/sso/blob/3603d5721938f594d7892c8c33ba33912906bcb4/FRONTEND_REDESIGN_IMPLEMENTATION_REPORT.md). Официальный artwork локально включён из ALXPRGS assets; provenance/роли — [brand README](../frontend/public/brand/README.md). Итоговые браузерные проверки46default/10enabled прошли; прежний scoped brand2 сохранён в отчёте.

## Архитектура и маршруты

React18 + TypeScript/Vite8; React Router7 BrowserRouter/Routes/NavLink. AppShell предоставляет единственный main, skip-link, theme control, scroll area и cookie banner. Public legal/verify-email доступны до session gate. Для остальных маршрутов loading → password_change → force_login → anonymous → deletion_management/pending → legal acceptance → application. URL не выдаёт права. Backend продолжает independently проверять session purpose, grants и RBAC.

Общий футер находится у нижнего края коротких страниц; на длинных следует за содержимым внутри `.app-scroll`. Эта область — flex column с растущим main, а верхняя панель и футер сохраняют свою высоту. AuthSurface заполняет доступное место без фиксированного вычета из высоты окна. Баннер cookies занимает отдельное место снизу в AppShell; его раскрытие автоматически уменьшает прокручиваемую область, без перекрытия формы или футера. Правило одинаково для публичных страниц, кабинета, администратора и session gates.

| Адрес | Экран |
| --- | --- |
| `/login`, `/register`, `/verify-email` | Вход, регистрация с обязательным подтверждением email, явное подтверждение ссылки |
| `/step-up/{token}` | Hosted подтверждение конкретного действия: trusted client/action/assurance/TTL, password/TOTP/Passkey, отмена без proof и возврат в RP |
| `/privacy`, `/terms`, `/cookies`, `/data-consent` | Публичные документы |
| `/` | Профиль |
| `/account/security` | Пароль, доступные TOTP/passkey/recovery/email операции |
| `/account/sessions` | Собственные сессии и отзыв |
| `/account/privacy`, `/account-deletion` | Диагностика и управление удалением |
| `/admin` | Реальные counts, режим регистрации, features, последние события, build identity |
| `/admin/users`, `/admin/applications` | Пользователи и OIDC-клиенты |
| `/admin/sessions` | Поиск пользователя/отзыв всех сессий; глобальный список устройств API не предоставляет |
| `/admin/audit`, `/admin/system` | Фильтр/экспорт/детали аудита, состояние/режим регистрации |
| Неизвестный адрес | Явный экран «Страница не найдена» после обязательных gates |

Смена password/legal/deletion gate не обходится deep link. safe return_to остаётся exact-origin sanitization; /oauth/authorize выполняется сервером. GET /oauth/client-context показывает проверенные сервером name/origin, произвольный query branding не принимается. Администраторские mutation подтверждения UX не заменяют server-bound reauthentication.

`/step-up/{token}` не является public документом: без SSO session маршрут перенаправляет в `/login` с sanitized return_to. Экран показывает `client_name` из регистрации, server-fixed action/description, assurance, список разрешённых планов и TTL; UI рендерит только следующий допустимый фактор (для password+TOTP/Passkey сначала пароль, затем второй фактор) и показывает оставшиеся шаги подсказкой, при этом серверная проверка порядка остаётся обязательной. Успех показывает «Личность подтверждена» и переходит на exact redirect RP; отмена вызывает server deny и не создаёт proof. Ошибки subject/session/expiry/policy переводятся в понятные сообщения без traces; peer-account mismatch предлагает явный logout, а не silent switching. UI не хранит пароль/код/proof и не передаёт proof в URL собственного приложения.

`AuthProvider` различает явный `401` (сессия недействительна → пользователь сбрасывается) и временные `5xx`/network/`403` ошибки `GET /api/v1/auth/me`: известный пользователь сохраняется, показывается `SessionNotice` с кнопкой «Повторить», повторный запрос восстанавливает интерфейс без перезагрузки страницы. После успешной смены пароля `useAccountController` очищает session-read grant, вызывает `refreshUser()` и показывает сообщение о сбросе assurance; для администратора `admin_mfa_required=true` сразу меняет UI, а переход в `/admin` ведёт на подтверждение фактора без reload. RegisterPage показывает единое условное сообщение для реального/нейтрального resend; ошибка доставки email verification отображается как ошибка без success. Логин по идентификатору принимает до 255 символов; passkey name ограничен 128, Redirect URI 512 символами, согласованно с backend-лимитами. Проверки: `AuthContext.component.test.tsx`, `App.component.test.tsx`, `features/account/useAccountController.component.test.tsx`, `pages/RegisterPage.component.test.tsx`, `pages/StepUpPage.component.test.tsx`, Playwright `e2e/session-resilience.spec.ts` и `e2e/audit-stage3-visual.spec.ts` (скриншоты — `docs/tasks/sso-audit-backlog/screenshots/` и `stage-3/screenshots/`).

## Компоненты и tokens

`public/theme/design-tokens.css` загружается до React; theme.js синхронно выбирает Dark/Light/System с прежним разрешённым local preference и cross-tab handling. Dark default SSO, demos System default. Цвета, fonts, radii, control heights, layout widths, layers и duration/easing — семантические tokens. Tailwind4 Vite plugin генерирует utilities через @theme inline в index.css. Handmade utility stylesheet удалён; legacy palette.css остаётся только для двух demos, SPA его не импортирует.

`components/ui` — Button/IconButton/Input/PasswordInput/OTPInput/Field/native Select/Textarea/Checkbox/Radio, Alert/Badge/Skeleton/EmptyState/CopyButton, Feedback toast/confirmation, Dialog, ActionMenu/Tooltip, DataTable/Pagination. Native label/section-panel являются простыми семантическими эквивалентами Label/surface. Route NavLinks заменяют вкладки: добавление tab role к навигации было бы неверной семантикой. Отдельный Popover не введён без продуктового сценария. Командная палитра cmdk использует общий Dialog. Порталы сохраняют sso-sensitive/data-sentry-block.

Account/admin controllers владеют сценариями/API/loading/error/busy, views — представлением. Для поиска серверная пагинация50; sorting только текущей загруженной страницы и обозначен интерфейсом. Устаревшие ответы поиска игнорируются по request-id. Row action menus доступны клавиатурой. Compact admin controls36px только при desktop fine pointer, touch минимум44px. Mobile table rows становятся подписанными карточками; sidebar становится drawer.

Dialog сохраняет Radix FocusScope, aria isolation и keyboard mechanics. Custom static overlay/scroll-lock/stacked inert устраняет запрещённый CSP inline style из Radix Overlay без расширения style-src. Вложенный proof dialog делает parent inert; Escape/return-focus проверяются. Busy mutations блокируют dismiss. Не подключайте Radix Overlay/react-remove-scroll без новой реальной CSP проверки.

Geist/Geist Mono WOFF2 идут из pinned npm пакета в Vite assets, OFL notice — `/licenses/Geist-OFL.txt`; runtime Google Fonts/CDN отсутствуют. Mono применяется к техническим значениям и OTP. Функциональные иконки — named Lucide imports. Канонический логотип не воссоздаётся произвольной буквой.

## Вход, секреты и motion

При серверном `passkey_enabled` заметная кнопка «Войти с ключом доступа» доступна до пароля. Без username используется discoverable ceremony; с username — credential allow-list сервера. Сериализация и точный RP/origin/UV verifier не менялись. Conditional mediation исследовано, решение о сохранении explicit ceremony и lifecycle требования записаны в ADR0021. Disabled capability не запускает соответствующую ceremony; explicit-disabled профиль остаётся закрыт.

## MFA и защищённый admin onboarding

`/account/security` показывает реальное состояние: подключён ли TOTP/Passkey, подтверждена ли текущая сессия вторым фактором, рекомендует Passkey обычному пользователю, но не вводит обязательную MFA. Recovery codes отображаются один раз; UI объясняет, что они доступны после TOTP **или** Passkey.

Если администратор без MFA открывает `/admin`, вместо панели рендерится `AdminMfaPage`: сообщение «Для доступа к панели администратора необходимо настроить двухфакторную аутентификацию», выбор Passkey/TOTP, серверный QR/секрет, подтверждение кода и отдельный шаг fresh verification. После успешного `POST /api/v1/auth/session/elevate` вызывается `refreshUser`, и панель открывается только при `admin_mfa_required=false`. Enrollment без серверного подтверждения не считается завершённым; одинаковая сессия не наследует assurance другой сессии. Скрытие `/admin` во frontend не является security control: сервер проверяет RBAC и assurance на каждом admin-запросе.

OTP — один доступный логический input numeric/autocomplete/paste, шесть цифр для TOTP/email; recovery ввод остаётся буквенно-цифровым. Setup QR + ручной secret + copy, recovery one-time visibility/copy и client secret one-time modal очищаются при завершении/закрытии/смене раздела. Bearer/refresh/proof/password/secrets не сохраняются в браузерное storage, telemetry или logs.

Motion: auth-step/layout, modal entry, selected navigation. CSS state/copy/success/skeleton feedback; continuous topology сигналы останавливаются при hidden/reduced motion. Pointer glow: один layout read на entry, максимум один rAF style write, без React render loop. Reduced motion убирает travel/layout/decorative repeats; authentication работает без visual layer. Тема не анимирует первый render, explicit switching имеет короткий CSS переход.

Карточки Infrastructure и SVG-линии используют один набор процентных anchors. Карточки центрируются на этих координатах; SVG без квадратного viewBox сохраняет их положение при любом соотношении сторон панели. Линии проходят под непрозрачными карточками, поэтому видимый конец касается границы карточки. Измерения DOM и ResizeObserver для соединений не нужны.

Декоративный lazy-модуль имеет локальный ErrorBoundary внутри aside: при ошибке загрузки или render визуализация скрывается, форма остаётся доступной, layout становится одноколоночным. Общий boundary критических ошибок приложения сохраняется. Browser regression намеренно обрывает запрос модуля и проверяет сохранение полей и отправку входа; API-ответ в этом case — явно обозначенный UI fixture.

Чтение списка Passkey имеет собственные idle/loading/ready/error состояния, отдельно от регистрации/удаления. Skeleton объявляет загрузку; ошибка предлагает повторить GET; пустой список показывается только после успешного ответа сервера. Disabled capability не запускает GET.

## Проверки

`DashboardPage` сохраняет единственный account controller и выбирает конечную секцию маршрута. Используемые profile/security/sessions/privacy формы находятся в `src/features/account/AccountSections.tsx`; их view model типизирован, capability gates и lifetime секретов остаются прежними. Общий lifecycle admin-запроса сохраняет request-ID guards для success/error/loading и отмену устаревших ответов. Dialog отдельно управляет stack/inert и focus handoff; DataTable отдельно вычисляет сортировку и доступные заголовки. [Причина декомпозиции и альтернативы](adr/0021-frontend-design-platform.md), [регрессии и CI](https://github.com/alxprgstech/sso/blob/3603d5721938f594d7892c8c33ba33912906bcb4/docs/acceptance-project-pr.md).

Из `frontend/` после `npm ci`:

UI-THEME-FOOTER-01: основной выбор «Тема оформления» находится в общем LegalFooter рядом с контактом на всех публичных/account/admin страницах. На широком экране группа выровнена справа; ниже640px занимает отдельную строку после юридических ссылок. Верхняя appearance-bar удалена; footer остаётся в обычном потоке, cookie banner не перекрывает управление. System/Light/Dark, storage/cross-tab и ранний theme bootstrap не изменены; palette сохраняет дополнительный выбор темы. Соответствует разделу53 ALXPRGS Design Language.

В статических `location /` локального и production Nginx задан `charset utf-8`: `.txt` возвращаются с `Content-Type: text/plain; charset=utf-8`, чтобы браузер корректно отображал русский текст `llms.txt`. После изменения конфигурации локальный frontend контейнер нужно пересобрать и пересоздать; исходные файлы сохраняются в UTF-8.

`frontend/public/robots.txt` разрешает обход публичных страниц и исключает служебные пути кабинета, администрации, API, OAuth, health и обязательных действий с учётной записью. По решению владельца в WEB-SEO-01 общий запрет `Disallow: /` отменён. Это рекомендация роботам и не замена аутентификации или контроля доступа; запрет обхода сам по себе не гарантирует исключения URL из поискового индекса.

`frontend/public/llms.txt` содержит Markdown H1, краткое описание и ссылки на существующие публичные страницы для AI-агентов. Формат сверён с [llms.txt](https://llmstxt.org/) и [аудитом Lighthouse](https://developer.chrome.com/docs/lighthouse/agentic-browsing/llms-txt). Vite копирует оба `.txt` в корень production build; существующая конфигурация Nginx раздаёт их по `/robots.txt` и `/llms.txt`. В `index.html` добавлены meta description и ссылка `rel="describedby"` на llms.txt. Эти изменения не добавляют WebMCP-интеграцию; Lighthouse на реальном развёртывании проверяется отдельно.

```text
npm run lint
npm run typecheck
npm run typecheck:tests
npm run test:unit
npm run test:components
npm run build
```

Обязательные реальные E2E запускаются существующим `python scripts/run_e2e_suite.py` из подготовленной Python среды с guarded PostgreSQL/mandatory fresh marker; профили explicitly-disabled (`default-off`) и default-on (`enabled`, admin MFA) имеют preflight на backend и frontend proxy. Точные environment prerequisites — [подготовка тестирования](testing/README.md). Appearance fixtures проверяют геометрию/theme/history/palette/Axe и явно отделены от настоящего PG/browser/WebAuthn. `appearance.spec.ts` содержит Axe WCAG2A/AA/2.1AA/best-practice без disableRules. `csp.spec.ts` запускается за Nginx enforcing CSP; vite-preview не подтверждает CSP. Негативные OIDC/UV/RP/CSRF/replay/proof tests обязательны. Не считайте build/Axe заменой ручной visual inspection или real authentication.

WEB-PERF-01: CSS tokens включены в entry CSS, основной Geist получает preload; синхронный внешний theme bootstrap сохранён для темы до первого кадра без inline CSP. Capabilities и сессия читаются параллельно, gate ждёт обе операции. Feedback/reauth используют DeferredDialog, handler повторной аутентификации остаётся синхронным; обычный AccessibleDialog сохраняет Radix contract. Sentry runtime загружается после enabled-конфигурации и согласия, проверяемых повторно после import. [Решение](adr/0022-frontend-critical-loading.md), [измерения и ограничения](https://github.com/alxprgstech/sso/blob/3603d5721938f594d7892c8c33ba33912906bcb4/docs/acceptance-web-perf.md).

Nginx возвращает `Cache-Control: max-age=31536000` для существующих hashed JS/CSS/WOFF2 `/assets/`, `max-age=3600` для mutable `/brand/` и `/theme/`, `no-cache` для HTML/прочей статической раздачи. Security headers наследуются, `.map` и неизвестные asset paths возвращают 404. API/OAuth policy не изменяется. При обновлении HTML revalidation получает новые asset hashes; mutable public files могут обновиться в клиентском кэше в течение часа.

DEP-SOURCEMAP-01: транзитивный source-map-js закреплён в package-lock.json на исправленной версии1.2.2 ([GHSA-68fv-2mgg-jv7q](https://github.com/advisories/GHSA-68fv-2mgg-jv7q)). Установка выполняется через npm ci; обязательный npm audit --audit-level=high в CI сохранён. Прямые зависимости и их диапазоны не изменены.

## Текущая интерпретация проверок

Appearance/brand/CSP/production UI counts выше — исторические прогоны. DOC-REFRESH-01 сверил routes, package scripts, footer/theme и capability contracts; браузер/HTTP/Lighthouse не запускался. Commands и профиль из testing/README актуальны, прежние testing plans по Git используются только как история.

UI-BRAND-TRANSPARENT-01: у брендового artwork убрана белая подложка. Полная версия на desktop auth использует локальный `logo-adaptive.svg` через SVG use; только цвет надписи наследует `--text-primary`, исходные пути и цветные градиенты сохранены. На mobile auth, в навигации и infrastructure используется прозрачный `logo-mark.svg`. Переключение Light/Dark работает без перезагрузки; QR сохраняет собственную белую поверхность.
