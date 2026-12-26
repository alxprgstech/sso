# Доказательства проверок этапа 2/5

Все команды выполнялись локально из корня репозитория (Windows PowerShell 7.7.1, `.venv\Scripts\python.exe` — Python 3.13.0, Node 24.20.0, Playwright 1.63.0). Секреты и реальные данные не использовались. PostgreSQL — локальный одноразовый Docker-контейнер `sso-audit-backlog-pg` (`postgres:16.10-alpine`) на `127.0.0.1:5433`, пользователь `sso_test_user`, БД `alxprgs_sso_test` с guard-маркером. Код этапа 2: `a3e75b01434c0c88ca3f404c423123d06f44d46c` (SSH-подпись 1Password проверена; см. ниже). Предыдущий этап 1 сохранён в `docs/tasks/sso-audit-backlog/README.md` и `evidence.md`.

## Подготовка БД и миграция 0017

```text
docker run --name sso-audit-backlog-pg ... -p 127.0.0.1:5433:5432 postgres:16.10-alpine
alembic upgrade head
  0001_initial_schema -> ... -> 0016_session_assurance -> 0017_canonical_email_uniqueness
python -m scripts.init_fresh_ci_test_marker --local-fresh
  Fresh dedicated test database marker created
```

## Backend static checks

```text
.venv\Scripts\python.exe -m ruff check backend/ tests/ packages/python-sdk/ scripts/ examples/
All checks passed!

.venv\Scripts\python.exe -m ruff format --check backend/ tests/ packages/python-sdk/ scripts/ examples/
296 files already formatted

.venv\Scripts\python.exe -m mypy --explicit-package-bases packages/python-sdk/alxprgs_sso backend/app --ignore-missing-imports
Success: no issues found in 87 source files
```

## Backend unit/regression tests

```text
pytest tests/test_auth_cookie_clear.py tests/test_access_log_routes.py -q
8 passed

pytest tests/test_auth_cookie_clear.py tests/test_access_log_routes.py \
  tests/test_sentry.py tests/test_registration_browser_cookie.py \
  tests/test_ci_security_policy.py tests/test_security_context_redaction.py \
  tests/test_security_remediation.py tests/test_audit_crypto_regressions.py \
  tests/test_mfa_features.py tests/test_privacy.py -q -m "not postgres"
132 passed, 3 deselected

pytest tests/test_auth_cookie_clear.py tests/test_access_log_routes.py \
  tests/test_identity_and_limits.py tests/test_email_request_duplicates.py \
  tests/test_database_unavailable.py tests/test_documentation_migration_head.py \
  tests/test_registration.py tests/test_bootstrap_admin.py tests/test_admin_api.py \
  tests/test_migration_metadata.py tests/test_documented_api_contract.py \
  tests/test_diagnostic_codes.py tests/test_ci_security_policy.py \
  tests/test_mfa_features.py tests/test_security_and_negative_scenarios.py -q -m "not postgres"
92 passed, 12 deselected
```

## PostgreSQL integration tests этапа 2

```text
pytest tests/integration/test_auth_cookie_clear_pg.py \
  tests/integration/test_oidc_transaction_atomicity_pg.py \
  tests/integration/test_session_revoke_audit_pg.py \
  tests/integration/test_passkey_audit_purpose_pg.py -q
8 passed in 35.89s
```

Покрыто:

- `test_auth_cookie_clear_pg.py`: HTTPS `__Host-alx_session`/`__Host-oidc_interaction` для OIDC interaction, OIDC logout и local logout; HTTPS forced change-password; dev HTTP `alx_session` для privacy cancel deletion; проверка реальных ответов endpoint с `Secure`/`Path=/`/`HttpOnly`/`SameSite=lax`/`Max-Age=0` и без `Domain`, а также исчезновение cookie из httpx cookie jar.
- `test_oidc_transaction_atomicity_pg.py`: fault injection `AuditService.log_event → RuntimeError` до commit для refresh rotation и authorization exchange; rollback (старый refresh не отозван, новая строка не сохранена, код не погашен), успешный повтор старым токеном/кодом, replay detection и ровно одно `token_issued` на успешную операцию.
- `test_passkey_audit_purpose_pg.py`: реальная криптография WebAuthn/P-256 и реальный PostgreSQL; все `purpose` → `event_type`; neutral unknown; `deletion_factor_verified` только deletion; успех/неуспех различимы; credential-секреты отсутствуют в audit details.
- `test_session_revoke_audit_pg.py`: реальный HTTP API/reauth proofs; missing UUID и чужая сессия не создают `session_revoked`, пишется `session_revoke_miss` с `revoked_count=0` и без ID; успешный отзыв → `session_revoked`/`sessions_revoked` с количеством; `DELETE /sessions` без других сессий не создаёт success; logout-событие сохранено.

## Регрессии этапа 1 и связанных сценариев

```text
pytest tests/integration/test_database_unavailable_recovery_pg.py \
  tests/integration/test_bootstrap_pg.py \
  tests/integration/test_email_identity_uniqueness_pg.py -q
10 passed

pytest tests/integration/test_registration_pg.py::test_registration_success_open_mode_pg \
  tests/integration/test_registration_pg.py::test_registration_duplicate_collisions_pg \
  tests/integration/test_email_verification_pg.py::test_email_verification_negative_expired_reused_and_rate_limit \
  tests/integration/test_privacy_pg.py::test_overdue_worker_erases_cascades_and_scrubs_audit \
  tests/integration/test_email_identity_canonical_pg.py \
  tests/integration/test_canonical_email_migration_pg.py \
  tests/integration/test_migration_drift_pg.py -q
12 passed

pytest tests/integration/test_self_revoke_grants_pg.py \
  tests/integration/test_oidc_pg.py::test_refresh_token_rotation_and_replay_family_revocation_pg \
  tests/integration/test_temporary_password_pg.py \
  tests/integration/test_oidc_contract_remediation_pg.py -q
21 passed

pytest tests/integration/test_mfa_assurance_pg.py \
  tests/integration/test_passkey_pg.py \
  tests/integration/test_reauthentication_pg.py \
  tests/integration/test_external_step_up_pg.py \
  tests/integration/test_privacy_pg.py -q
34 passed in 177.94s
```

Сюда входят: свежий `alembic upgrade head` до `0017_canonical_email_uniqueness`, существующие token/session revocation сценарии, временный пароль, OIDC contract remediation, MFA assurance/Passkey/reauth/external step-up/privacy.

## Frontend checks и браузерные регрессии

```text
cd frontend
npm run lint
npm run typecheck
npm run typecheck:tests
npm run test:unit          # 20 passed
npm run test:components    # 10 files, 85 passed
$env:ALX_BUILD_SHA = git rev-parse HEAD; npm run build  # built

npm run test:telemetry:browser
9 passed (22.9s)
```

Playwright (реальный Chromium):

```text
PYTHON_BIN=<...>\.venv\Scripts\python.exe npx playwright test e2e/auth-cookie-clear.spec.ts
2 passed (28.8s)

npx playwright test e2e/session-resilience.spec.ts e2e/auth-cookie-clear.spec.ts
(with vite preview на 127.0.0.1:5173)
3 passed (6.2s)
```

`auth-cookie-clear.spec.ts` поднимает реальные локальные HTTP и HTTPS серверы с self-signed сертификатом (SAN 127.0.0.1), заголовки `Set-Cookie` генерируются реальными `set_auth_cookie`/`clear_auth_cookie` backend; Chromium подтверждает появление и исчезновение `__Host-alx_session` после logout/OIDC logout, `__Host-oidc_interaction` после завершения interaction и `alx_session` в dev HTTP. `privacy.spec.ts` и `sso.spec.ts` дополнены проверками отсутствия `alx_session` после отмены удаления/logout на реальном backend (запускаются в существующем CI job); `test_sentry.py` и `test_security_context_redaction.py` подтверждают, что privacy-фильтрация telemetry не ослаблена.

## Полный non-postgres прогон (вспомогательно)

```text
pytest tests/ -q -m "not postgres"
2 failed, 782 passed, 9 skipped, 211 deselected, 32 subtests passed
```

Оба сбоя — среда/процессы, не изменения этапа:

- `test_server_lifecycle.py::test_real_frontend_lifecycle_and_port_release`: на 5173 оставался локальный `vite preview` от предыдущего браузерного запуска; после остановки процесса тест отдельно — `1 passed`.
- `test_g8_sec_regression.py::test_multiple_client_auth_methods_rejected_400`: без доступной БД `get_db` вернул 503; с `DATABASE_URL` на локальную тестовую PostgreSQL тест отдельно — `1 passed`.

## Подписи коммитов

```text
git cat-file -p a3e75b01434c0c88ca3f404c423123d06f44d46c | tail
  ... -----BEGIN SSH SIGNATURE----- ...
git -c gpg.ssh.allowedSignersFile=<temp-allowed-signers> verify-commit a3e75b01434c0c88ca3f404c423123d06f44d46c
Good "git" signature for alxprgs@gmail.com with ED25519 key SHA256:Ngk+Uv6IDegId6+97zih/zTRPGksZxTIkUYlIbjvBJg
```

## Секрет-скан

```text
python scripts/check_secret_scan.py --self-test
Synthetic secret control: rejected
Secret scan: 148 candidates; 4 new
  .agent-context/audit-state.json (2 Secret Keyword, 1 Hex High Entropy String)
  .agent-context/manifest.json (1 Hex High Entropy String)
```

Это те же 4 pre-existing кандидата, зафиксированные в этапе 1; новые файлы этапа 2 находок не дают, `.secrets.baseline` не изменялся.

## Автоматический hosted CI

До push проверены условия `.github/workflows/ci.yml`: `push` в `main`, `pull_request` в `main`, `workflow_dispatch`, `workflow_call`; для ветки открытого Draft PR #74 push в `new/sso-audit-backlog` автоматически порождает `pull_request` run (synchronize). Workflows вручную не запускались, существующие проверки не отключались; добавление `e2e/auth-cookie-clear.spec.ts` в default-off Playwright job является расширением покрытия. Фактический автоматический run фиксируется в комментарии PR #74 и итоговом отчёте.
