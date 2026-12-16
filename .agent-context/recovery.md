# Восстановление после отказов

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: backup/restore и отказоустойчивость.
> Ключевые файлы: `scripts/backup_db.py`, `scripts/restore_db.py`, `scripts/privacy_journal.py`, `scripts/export_deletion_journal.py`, `scripts/prune_backups.py`, `deploy/ec2/ssoctl.py`, `docs/operations.md`.

## Backup

- Ежедневный timer на EC2 (`ssoctl backup`), каталог `/var/lib/alxprgs-sso/backups` (0700), хранение ограничено (`prune_backups.py`, документировано до 30 дней).
- Дамп PostgreSQL; содержит хеши и PII → считается чувствительным, вне Git, шифрование/ACL — ответственность оператора.

## Restore

- `scripts/restore_db.py` восстанавливает дамп в отдельную БД и **повторно применяет журнал удалений** (`deleted_subjects` / privacy journal), чтобы удалённые субъекты не «воскресли».
- Требуется актуальный журнал удалений; восстановление без него запрещено политикой.
- Тест restore/collision есть в `tests/test_ops_backup_restore_totp.py`, `tests/test_backup_collision.py` (в этой сессии не запускались).

## Отказы

| Отказ | Поведение по коду |
| --- | --- |
| PostgreSQL недоступна | Rate limit → 503 fail-closed; readiness 503; handler-пути могут дать plain-text 500 (Issue #49) |
| Email-провайдер | Регистрация → 503 `email_delivery_failed`; уведомления retry с backoff (5 попыток) |
| Google keys | 5-секундный negative cache, действие не разрешается |
| Redis/очередей нет | Система полностью на PostgreSQL |
| Недоступность SSO у RP | SDK должен различать `invalid_token` (401) и сетевую/5xx (fail-closed, но с явной ошибкой) |
| Maintenance mode | nginx 503 на всех маршрутах кроме ACME |
| Потеря signing key | Все токены невалидны для RP; ключ хранится вне репозитория |

## Восстановление исследования (agent context)

- `audit-state.json` фиксирует этап и следующее действие; `agent-workflow.md` описывает продолжение после прерывания.
- Документы помечены исходным SHA и условиями устаревания.

## Ограничения

- Реальный restore на текущем SHA не выполнялся в этой сессии (нет PostgreSQL-стенда).
- Документация по backup/restore в `docs/operations.md` остаётся источником точных команд.
