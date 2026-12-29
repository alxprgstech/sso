# Frontend

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: React SPA.
> Ключевые файлы: `frontend/src/App.tsx`, `api/client.ts`, `context/AuthContext.tsx`, `routing/gates.ts`, `pages/*`, `utils/security.ts`, `utils/webauthn.ts`.

## Стек и сборка

- React 18, TypeScript, Vite, Tailwind 4, React Router 7, Motion; локальные шрифты Geist; Radix для dialog/menu/tooltip.
- Docker: builder `node:24-alpine`, runtime `nginx:1.30.8-alpine`, пользователь 101, read-only; статика отдаётся nginx, `/api`, `/oauth`, `/.well-known`, `/health` проксируются на backend.
- CSP и security headers задаются nginx-сниппетами (`frontend/csp.conf`, `security-headers.conf`); `.map` файлы отдаются 404.

## Маршрутизация и gating

`App.tsx`:
- Публичные страницы вне AuthProvider: `/privacy`, `/terms`, `/cookies`, `/data-consent` (`LegalPage`), `/verify-email`.
- Остальные маршруты под `AuthProvider`.
- `sessionGate` (`routing/gates.ts`) задаёт строгий приоритет: `loading` → `password` (purpose) → `login` (включая `force_login=1`) → `deletion` → `legal` → `application`.
- Админ-раздел: проверка `is_superuser || roles.includes("admin")`; при `admin_mfa_required` показывается `AdminMfaPage` вместо `AdminPage`.

## API-клиент (`api/client.ts`)

- CSRF-токен хранится в памяти; после reload берётся из `X-CSRF-Token` ответа `/me`.
- При `401 reauthentication_required` автоматически запрашивает proof через диалог и повторяет запрос один раз (`allowReauthentication=false` при повторе).
- Session-read grant для `GET /api/v1/auth/sessions` хранится в tab-scoped `sessionStorage` (`alxprgs.sso.sessions-read-grant.v1`), только для чтения; очищается при смене CSRF/сессии/ошибке.
- Ошибки типизированы (`ApiError` со `status`, `code`, `route`, `retryAfter`); route канонизируется для телеметрии.
- `AuthContext.refreshUser` сбрасывает `user` только на `401`; для `5xx`/network/`403` сохраняет текущего пользователя, выставляет `sessionError` и показывает `SessionNotice` с кнопкой «Повторить» (восстановление без reload). `LoginPage` принимает identifier до 255 символов; статусы `403` не маскируются.
- Ошибки парсинга JSON → `invalid_response` (contract failure в телеметрию).

## Ключевые страницы

| Страница | Сценарий |
| --- | --- |
| `LoginPage` | Пароль, MFA-шаг (TOTP/recovery/passkey), passkey-вход; `return_to` санитизируется `sanitizeReturnTo` |
| `RegisterPage` | Регистрация с согласиями, код из письма, resend |
| `VerifyEmailPage` | Токен удаляется из URL (`navigate replace`), затем явное подтверждение |
| `LegalPage` | Публичные документы из API и принятие актуальных версий |
| `AccountDeletionPage` | Reauth + фактор, запрос/отмена удаления |
| `ForcedPasswordPage` | Смена временного пароля |
| `StepUpPage` | Hosted подтверждение операции для внешнего RP |
| `DashboardPage` + `features/account` | Профиль, безопасность, сессии, privacy |
| `AdminPage` + `features/admin` | Пользователи, клиенты, аудит, режим регистрации |
| `AdminMfaPage` | Onboarding администратора: Passkey/TOTP, затем elevate |

## Безопасность фронтенда

- Нет `dangerouslySetInnerHTML`/`innerHTML`/`eval` в production-коде (проверено grep).
- `sanitizeReturnTo` запрещает внешние origin, protocol-relative, backslash, `javascript:`/`data:`/`vbscript:`.
- Токены SSO (bearer/refresh) не сохраняются в localStorage/sessionStorage; там только тема, выбор телеметрии и 5-минутный read grant.
- `AuthContext.refreshUser` при любой ошибке выставляет `user=null` (Issue #48) — сетевой сбой выглядит как выход.
- После смены пароля assurance на клиенте не обновляется (Issue #58).

## Тесты

- Vitest unit/component: `frontend/src/**/*.test.tsx?`.
- Playwright E2E: `frontend/e2e/*.spec.ts` (вход/выход, два клиента, протокол, passkey, TOTP, step-up, privacy, телеметрия, внешний вид, CSP).

## Связанные документы

[backend.md](backend.md) · [api.md](api.md) · [security.md](security.md) · [testing.md](testing.md)
