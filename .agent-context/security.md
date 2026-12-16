# Безопасность: сводка и инварианты

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: defensive security posture.
> Источник подробностей: `docs/security.md`, `docs/audit/*`, `docs/adr/0023`, `docs/adr/0031..0034`. Этот документ не содержит эксплуатационных деталей новых находок.

## Подтверждённые сильные стороны (по коду)

- Authorization Code + обязательный PKCE S256, точный redirect URI, одноразовые коды под блокировкой строки.
- Refresh rotation с replay detection и абсолютным лимитом семейства.
- RS256-only, `kid`-bound проверка, отдельные profiles для access/ID/MFA/step-up, `token_use` проверяется.
- ID Token отклоняется как access token.
- Session assurance хранится только на сервере; admin API требует RBAC + assurance; admin-роль фильтруется в токенах без MFA.
- Recovery codes: одноразовые, хешированные, только после подтверждённого фактора и fresh reauth.
- WebAuthn: обязательный UV, точные RP ID/origin, challenge lifecycle, sign_count.
- Step-up: policy на сервере, привязка к действию/payload/сессии/ревизии, одноразовое погашение, replay-аудит.
- Пароли Argon2id с dummy-hash и admission-лимитами; rate limits в PostgreSQL, fail-closed при недоступности БД.
- Cookie host-only `__Host-`, HttpOnly, SameSite=Lax; CSRF HMAC + exact Origin.
- Секреты в логах и аудите scrubbed; JWT/refresh/code хранятся как хеши; TOTP секрет зашифрован.
- Docker: non-root, read-only FS, cap_drop ALL, no-new-privileges, БД не публикуется.
- CI: Actions закреплены SHA, минимальные permissions, секреты только на доверенном main-профиле, Trivy с проверкой контрольной суммы.

## Проверенные остаточные риски (документированы)

- Access JWT автономен: отзыв не мгновенный до 300 с.
- Recovery code не даёт phishing-resistant assurance; строгие уровни его не принимают.
- Общий NAT делит source-квоты; защита от распределённого флуда требует edge admission.
- XSS в origin SSO может прочитать session-read grant в пределах 5 минут (не mutation proof).
- Внешняя инфраструктура (DNS/TLS/IAM/SES/Sentry/custody ключей) не подтверждается кодом и unit-тестами.
- Production-роль БД проверяется при старте, но IAM/сетевые правила — вне репозитория.

## Открытые области (проверять при изменении)

| Область | Что проверять |
| --- | --- |
| OIDC | aud/iss/типы/время, коды и refresh под блокировкой, redirect exact |
| MFA | assurance пишется сервером, одноразовость шага, UV/origin/RP/challenge |
| Admin | RBAC до reauth, assurance, last-admin, инвалидация после смены прав |
| Транзакции | порядок блокировок users→sessions→tokens, commit/audit порядок |
| Ввод | Pydantic-лимиты ≤ размеров колонок, нормализация email/username |
| Логи | отсутствие PII/секретов, семантика событий |

## Известные подтверждённые дефекты

Реестр: [issues/README.md](issues/README.md). Существующие Issue #45, #47–#61 зарегистрированы по предыдущему аудиту (2026-12-04) и перепроверены в этой сессии; новые подтверждённые Findings перечислены в [audits/security-review.md](audits/security-review.md).

## Не является гарантией

Наличие кода защиты не доказывает отсутствие других sinks. ASVS L2/L3 требование-за-требованием не проводилось. Старые PASS относятся только к указанным SHA.
