# Доказательства проверок этапа 3/5

Все команды выполнялись локально из корня репозитория (Windows PowerShell 7, `.venv\Scripts\python.exe` — Python 3.13.0, Node 24.20.0, Playwright 1.63.0). Реальные секреты, адреса и рассылки не использовались: письма/провайдеры моделировались synthetic fake transport и локальными тестовыми данными. PostgreSQL — одноразовый локальный контейнер `sso-audit-backlog-pg` (`postgres:16.10-alpine`) на `127.0.0.1:5433`, пользователь `sso_test_user`, БД `alxprgs_sso_test` с guard-маркером. Код этапа 3: `c25a5c5f13d5e496097336828dbae7268a53c9cd` (SSH-подпись 1Password проверена; см. ниже). Предыдущие этапы сохранены в `docs/tasks/sso-audit-backlog/README.md`, `evidence.md`, `stage-2/README.md`, `stage-2/evidence.md`.

## Подготовка БД и миграция 0017

```text
docker run --name sso-audit-backlog-pg ... -p 127.0.0.1:5433:5432 postgres:16.10-alpine
alembic upgrade head
  0001_initial_schema -> ... -> 0017_canonical_email_uniqueness
python -m scripts.init_fresh_ci_test_marker --local-fresh
  Fresh dedicated test database marker created
```

Финальная повторная проверка на пересозданной пустой тестовой БД: `alembic upgrade head` прошёл 0001→0017, затем маркер создан успешно.

## Backend static checks

```text
.venv\Scripts\python.exe -m ruff check backend/ tests/ scripts/ packages/python-sdk/ examples/
All checks passed!

.venv\Scripts\python.exe -m ruff format --check backend/ tests/ scripts/ packages/python-sdk/ examples/
299 files already formatted

.venv\Scripts\python.exe -m mypy --explicit-package-bases packages/python-sdk/alxprgs_sso backend/app --ignore-missing-imports
Success: no issues found in 87 source files
```

## Новые и изменённые PostgreSQL/API тесты этапа 3

```text
pytest tests/integration/test_admin_users_roles_pg.py \
  tests/integration/test_password_change_assurance_pg.py \
  tests/integration/test_email_verification_delivery_pg.py \
  tests/integration/test_registration_uniform_path_pg.py \
  tests/integration/test_email_verification_pg.py \
  tests/integration/test_features_pg.py::test_enabled_profile_email_verification_and_enforcement_pg -q
15 passed in 80.06s
```

Покрыто:

- `test_admin_users_roles_pg.py`: реальный admin MFA/reauth PATCH ролей, ответ `PATCH`, последующий `GET` и `user_roles` в PostgreSQL; PATCH без `roles` и с тем же набором ролей не ломает ответ.
- `test_password_change_assurance_pg.py`: admin с реальным Passkey MFA меняет пароль; текущая сессия остаётся единственной и `GET /me` возвращает `mfa_verified=false`, `admin_mfa_required=true`, `session_purpose=full`; следующий admin API отклоняется `admin_mfa_required`.
- `test_email_verification_delivery_pg.py`: 4 теста — аутентифицированный `503 email_delivery_failed` без `email_verification_requested` и без нового токена; успешная доставка → токен и `email_verification_requested`, failed resend → `503`, прежний токен остаётся единственным и подтверждается; публичный сбой доставки для существующего неподтверждённого адреса равен ответу для неизвестного адреса (тот же статус/JSON, без токена и success-аудита); публичный успех использует то же нейтральное сообщение, что и неизвестный адрес.
- `test_registration_uniform_path_pg.py`: новый тест нейтрального resend при исчерпанном `MAX_SENDS` сравнивает статус, набор полей, `status`, `message`, `request_details` и окно `expires_at` с неизвестным challenge; писем не добавляется.
- `test_email_verification_pg.py`, `test_features_pg.py`, `test_mfa_features.py`: обновлены synthetic delivery fixtures; проверено отсутствие ложного success/аудита при отказе реального недоступного локального SMTP-порта и сохранён успешный путь через реальный локальный SMTP-сервер.

## Регрессии этапа 1/2 и связанных сценариев

```text
pytest tests/integration/test_passkey_audit_purpose_pg.py \
  tests/integration/test_canonical_email_migration_pg.py \
  tests/integration/test_oidc_transaction_atomicity_pg.py \
  tests/integration/test_session_revoke_audit_pg.py \
  tests/integration/test_auth_cookie_clear_pg.py -q
9 passed in 34.80s

pytest tests/integration/test_email_identity_canonical_pg.py \
  tests/integration/test_email_identity_uniqueness_pg.py \
  tests/integration/test_resend_email_pg.py -q
12 passed in 10.19s
```

Сюда входят Passkey-аудит (#52), миграция 0017 (#50), атомарность токенов/аудита (#54), аудит отзыва сессий (#61), cookie clearing (#47) и email identity/уникальность/resend. AuthContext проверен component-тестами фронтенда (ниже).

## Backend unit / non-PostgreSQL

```text
pytest tests/ -q -m "not postgres"
783 passed, 9 skipped, 218 deselected, 1 warning, 32 subtests passed
```

Единственный локальный сбой `test_server_lifecycle.py::test_real_frontend_lifecycle_and_port_release` был вызван оставшимся запущенным `vite preview` на 5173 (не изменением кода); после остановки preview тест отдельно прошёл:

```text
pytest tests/test_server_lifecycle.py::test_real_frontend_lifecycle_and_port_release -q
1 passed
```

## Frontend checks, unit/component и build

```text
cd frontend
npm run lint          # PASS
npm run typecheck     # PASS
npm run typecheck:tests  # PASS
npm run test:unit     # 20 tests, 0 fail
npm run test:components  # 11 files, 95 passed
ALX_BUILD_SHA=c0c83bebbfb263b73de1a80ebcf240e2c8856fe4 npm run build  # built
npm run test:telemetry:browser  # 9 passed
```

Новые/расширенные component-тесты: `App.component.test.tsx` (assurance refresh после смены пароля и переход к `AdminMfaPage`), `features/account/useAccountController.component.test.tsx` (refresh/grant/сообщение; ошибка и успех email verification), `pages/RegisterPage.component.test.tsx` (neutral 202 и real resend), `pages/StepUpPage.component.test.tsx` (password+passkey, password+totp, passkey-only, redirect/success). Полный набор компонентов проходит 95 тестов.

## Playwright и визуальные evidence

```text
npx playwright test e2e/audit-stage3-visual.spec.ts e2e/step_up.spec.ts e2e/session-resilience.spec.ts
7 passed (14.7s)
```

- `audit-stage3-visual.spec.ts` — 5 тестов, реальный Chromium против production build (`vite preview`), mocked API fixtures; скриншоты сохранены в `docs/tasks/sso-audit-backlog/stage-3/screenshots/` и каждый проверен визуально:
  - 01 password+passkey desktop light (только пароль, шаг 1/2);
  - 02 после пароля desktop dark (только Passkey, шаг 2/2);
  - 03 password+totp mobile dark, ошибка неверного пароля;
  - 04 восстановление и TOTP-шаг mobile dark;
  - 05 modal смены пароля desktop light;
  - 06 после смены пароля: assurance сброшен, сообщение и admin alert desktop dark;
  - 07 следующий admin-переход предлагает MFA mobile light;
  - 08 resend регистрации neutral/conditional сообщение mobile light;
  - 09 ошибка доставки email verification desktop dark;
  - 10 успешное восстановление после повтора mobile light.
- `step_up.spec.ts` — существующий hosted step-up сценарий PASS; `session-resilience.spec.ts` — сохранённый сценарий #48 PASS. Старые скриншоты этапа 1 сохранены/восстановлены к HEAD и не перезаписывались.
- `audit-stage3-visual.spec.ts` добавлен в default-off Playwright job `.github/workflows/ci.yml` и `scripts/run_e2e_suite.py`; workflows не отключались.

## Секрет-скан и подписи

```text
python scripts/check_secret_scan.py --self-test
Synthetic secret control: rejected
Secret scan: 148 candidates; 4 new
  .agent-context/audit-state.json (1 Hex High Entropy String, 2 Secret Keyword)
  .agent-context/manifest.json (1 Hex High Entropy String)
```

Это те же 4 pre-existing кандидата в `.agent-context`, относящиеся к открытому PR #72; новые файлы этапа очищены allowlist-комментариями, `.secrets.baseline` не изменялся.

```text
git cat-file -p c25a5c5f13d5e496097336828dbae7268a53c9cd | tail
  ... -----BEGIN SSH SIGNATURE----- ...
git -c gpg.ssh.allowedSignersFile=<temp-allowed-signers> verify-commit c25a5c5f13d5e496097336828dbae7268a53c9cd
Good "git" signature for alxprgs@gmail.com with ED25519 key SHA256:Ngk+Uv6IDegId6+97zih/zTRPGksZxTIkUYlIbjvBJg
```

## Автоматический hosted CI

До push проверены условия `.github/workflows/ci.yml`: `push` в `main`, `pull_request` в `main`, `workflow_dispatch`, `workflow_call`; push в ветку открытого Draft PR #74 автоматически порождает `pull_request` run. Workflows вручную не запускались и существующие проверки не отключались; фактический автоматический run и точный HEAD фиксируются в комментариях/итоговом отчёте после push.
