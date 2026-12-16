# Развёртывание

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: Docker Compose и EC2.
> Ключевые файлы: `docker-compose.yml`, `deploy/ec2/*`, `backend/Dockerfile`, `frontend/Dockerfile*`, `docs/ec2-deployment.md`, `docs/operations.md`.

## Локальный стенд (Docker Compose)

- Сервисы: `db` (Postgres 16, internal network, без публикации порта), `migrate` (одноразовый Alembic job под `sso_migrator`), `backend` (`sso_runtime`, read-only, non-root), `frontend` (nginx, `127.0.0.1:3000`).
- `start.ps1`/`start.sh` генерируют `.env` с тремя паролями и секретами, поднимают compose, ждут `/health/live`, затем интерактивный bootstrap администратора.
- Сброс данных: `reset-local.ps1` (требует ввода `УДАЛИТЬ SSO`, удаляет volume и `.env`).

## Production EC2

- Ubuntu 26.04 amd64, host nginx (TLS/Let's Encrypt) → `127.0.0.1:8000` backend; PostgreSQL в internal Docker network; отдельный `ssodeploy` пользователь; `ssoctl` под sudo с узким sudoers-правилом.
- `deploy/ec2/bootstrap.sh`: Docker из официального репозитория, classic image store, создание каталогов/пользователей, установка vendored `ssoctl`, sudoers, systemd timers для backup и renew, сертификат certbot.
- `deploy/ec2/compose.yml`: pinned images, env_file `/etc/alxprgs-sso/app.env`, runtime/migrator роли, read-only, cap_drop, лимиты, логи JSON с ротацией.
- `deploy/ec2/nginx.conf`: TLS, HSTS, security headers, CSP include, точные proxy-заголовки (перезапись forwarding), maintenance flag `/var/lib/alxprgs-sso/maintenance` → 503.
- CD доставляет immutable transport bundle; `ssoctl deploy` проверяет SHA/identity и атомарно переключает release, миграции и readiness.
- Backup: systemd timer 03:00 UTC → `ssoctl backup`; restore описан в `docs/operations.md` и `scripts/restore_db.py`.

## Ключевые свойства

- Образы закреплены digest; runtime не публикует БД.
- Секреты — только env/файлы на сервере, не в Git.
- Maintenance mode: nginx отдаёт 503 (UI Issue #45).
- Healthcheck backend использует `/health/live` без импорта приложения.

## Ограничения

- Реальная EC2/DNS/TLS/IAM-инфраструктура не проверялась в этой сессии (запрещено).
- `docs/ec2-deployment.md` — источник деталей; часть head-миграций в документации устарела (Issue #57).
