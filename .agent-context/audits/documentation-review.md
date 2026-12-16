# Documentation review

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · 2026-12-16.
> Метод: сверка утверждений документов с кодом/конфигурацией на SHA. Исторические документы не переписываются.

## Подтверждённые расхождения

| # | Документ | Утверждение | Факт | Issue |
| --- | --- | --- | --- | --- |
| D1 | `backend/app/legal.py:42` (Terms, публичный текст) | «TOTP, Passkey и Recovery codes … выключены по умолчанию» | Default-on (`config.py:153-160`, compose/env) | #56 |
| D2 | `docs/architecture.md:18` | MFA «отключённых по умолчанию» | §5 того же документа описывает default-on | #56 |
| D3 | `docs/01-technical-specification.md:37` | «доступны при включении» | Default-on | #56 |
| D4 | `docs/acceptance.md:45` | «MFA default-off API» | Default-on | #56 |
| D5 | `docs/testing/README.md:3` | «Продукт 0.2.0» | VERSION 0.3.0 | #56 |
| D6 | `README.md:234` | миграции до `0010_registration_session` | Head `0016_session_assurance` | #57 |
| D7 | `README.md:255` | «Требуется миграция `0015_external_step_up`» для step-up | Head 0016; для step-up 0015 действительно достаточно, но без контекста устаревает | #57 |
| D8 | `README.md:261` | миграции до `0015_external_step_up` | Head 0016 | #57 |
| D9 | `docs/operations.md:273` | head `0010_registration_session` | Head 0016 | #57 |
| D10 | `docs/02-program-description.md:94` | Head `0010_registration_session` | Head 0016 | #57 |
| D11 | `docs/data-model.md:284` | head `0015_external_step_up` | Head 0016 | #57 |
| D12 | `docs/releases.md:128` | диапазон 0004…0010 | Head 0016 | #57 |
| D13 | `docs/testing/manual-checklist.md:3`, `docs/acceptance.md:34` | «Продукт 0.2.0» | 0.3.0 (исторические разделы, но маркер без даты может вводить в заблуждение) | Рекомендация: тот же docs-check, что в #56 |
| D14 | `docs/architecture.md:18` и юридические тексты | обещание default-off | см. выше | #56 |

## Документы, которые точны

- `docs/security.md`, `docs/privacy.md`, `docs/operations.md` (кроме D9), `docs/migration.md` (описывает 0016), `docs/ec2-deployment.md` (упоминает 0016), `docs/adr/0032`, `CHANGELOG.md`.
- `docs/status.md` корректно описывает незавершённые задачи и ограничения.

## Наблюдения без Issue

1. `README.md` и часть `docs/` ссылаются на точные SHA старых отчётов GitHub — это соответствует политике «удалённые отчёты доступны по точным ссылкам».
2. `docs/acceptance.md` содержит исторические PASS для других ревизий; введение явно это оговаривает.
3. `llms.txt` перечисляет публичные страницы, но не упоминает, что MFA default-on; для AI-читателей он остаётся навигацией, не источником истины.
4. Многие документы используют формулировки без пробелов («продукт0.3.0») — косметика, не влияет на смысл.

## Рекомендации

1. Ввести docs-check: head миграций только из `database_policy.SCHEMA_REVISION`; версия только из `VERSION`; запрещённые фразы про default-off.
2. Обновить юридические тексты вместе с версией документов (меняет `REQUIRED_DOCUMENTS` → повторное согласие пользователей).
3. Разделять исторические и текущие разделы явными маркерами.

## Ограничения

Не проверялись внешние ссылки (сеть), а также документы, не относящиеся к изменяемой области.
