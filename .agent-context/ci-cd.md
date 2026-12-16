# CI/CD

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: GitHub Actions.
> Ключевые файлы: `.github/workflows/ci.yml`, `cd.yml`, `release.yml`, `deploy/github-actions/cd.yml.example`.

## CI (`ci.yml`)

Триггеры: push/PR в `main`, `workflow_dispatch`, `workflow_call` (с `target_sha`). `permissions: contents: read`, concurrency по SHA, все `uses:` закреплены полным SHA.

| Job | Содержание |
| --- | --- |
| `windows-safety` | PowerShell 5.1/7, UTF-8/Cyrillic пути, reset/start/db-guard/migration/production keys |
| `email-e2e-credentials` | Решает, есть ли AWS credentials; skip только внешнего SES job, при `run_email_tests` пропуск запрещён |
| `email-e2e` | Реальная SES → testmail доставка и browser E2E; только main push/dispatch, проверяет, что HEAD в истории main |
| `telemetry-container-check` | Сборка backend/frontend образов, runtime-policy, fail-closed БД, Trivy (checksum-pinned) HIGH/CRITICAL |
| `verify-cd-template` | Политика CD, bash -n скриптов, тесты EC2/ssoctl/deploy, nginx TLS в контейнере, проверка transport bundle |
| `security-and-deps-scan` | `scan_secrets_and_deps.py`, `pip-audit --strict`, secret scan self-test |
| `version-consistency` | `scripts/bump_version.py check` |
| `backend-lint-and-test` | Ruff, lock-проверки, mypy, миграции, PostgreSQL-тесты (default-on), explicit-disabled, MFA-профиль |
| `sdk-build-and-test` | wheel/sdist, чистая venv, тесты SDK |
| `frontend-build` | npm audit high, lint, typecheck, unit/component, build, source-map проверка, browser privacy harness |
| `playwright-e2e` | PostgreSQL, backend default-off и enabled профили, Playwright suites |

## CD (`cd.yml`)

- Триггер: `workflow_run` завершённого CI на main (или ручной dispatch из main). Deploy только при CI success, push-event и совпадении SHA; свежесть main перепроверяется.
- Jobs: `preflight` (решение deploy/already_deployed/superseded) → `build` (private transport bundle) → `verify` (проверка bundle и SHA) → `deploy` (environment `production`, SSH на EC2 через `ssodeploy`) → `public-check` (HTTPS readiness и установленный SHA) → `report`.
- Режим `ALXPRGS_DELIVERY_MODE=pull` публикует transport для ALX-3 без прямого деплоя.
- Артефакты immutable, `persist-credentials: false`, секреты только в deploy-шагах.

## Release (`release.yml`)

Ручной запуск по тегу: проверка тега/SHA, сборка и публикация backend/SDK/frontend артефактов, manifest и сумм; не выполняет deploy.

## Замечания

- Ветка `main` должна проходить все обязательные jobs; CodeScene gate упоминается в истории.
- Секреты CI (AWS, testmail) используются только при доверенном main-профиле; PR-код с write-токеном не запускается.
- Внешняя проверка «реальный GitHub CI текущего SHA» в этой сессии не выполнялась.
