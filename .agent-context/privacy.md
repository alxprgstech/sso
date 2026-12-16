# Privacy и жизненный цикл данных

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: согласия, удаление, хранение.
> Ключевые файлы: `backend/app/services/privacy_service.py`, `backend/app/api/privacy.py`, `backend/app/legal.py`, `backend/app/models/privacy.py`, `docs/privacy.md`.

## Согласия

- Версионированные документы (`privacy`, `terms`, `cookies`, `data-consent`), обязательные версии — `terms` и `data-consent` (`REQUIRED_DOCUMENTS`, версия 2026-10-03).
- Регистрация и вход требуют актуальных согласий (`require_access`), кроме путей управления удалением/legal-acceptance.
- Согласие сохраняется с серверной датой (`record_acceptance`), повторное принятие идемпотентно.

## Удаление аккаунта

- Запрос: reauth (пароль + настроенный фактор) → одноразовый proof → `POST /api/v1/auth/account-deletion`.
- После запроса: `deletion_scheduled_for = now + 14 дней`, `invalidate_security_state`, ограниченная сессия `deletion_management` (1 ч), cookie.
- Отмена до срока: `DELETE`, после отмены cooldown 7 дней, новое подтверждение.
- Физическое удаление: maintenance-цикл по `deletion_scheduled_for`; `erase_subject` очищает audit-записи (user_id/ip/UA/details), pending-регистрации, добавляет `deleted_subjects` и удаляет `users` (каскады PostgreSQL).
- Восстановление backup обязано повторно применить журнал удалений (`scripts/restore_db.py`, `privacy_journal.py`).

## Хранение

| Данные | Срок |
| --- | --- |
| Аккаунт и его данные | до удаления |
| Audit events | 90 дней |
| Backups | до 30 дней (документация) |
| Минимальный журнал удалений (`deleted_subjects`) | 30 дней |
| Истёкшие токены/челленджи/авторизации | maintenance-цикл |
| Refresh tokens | до 37 дней (family max 30 + refresh TTL 7) |
| Security notifications | 24 часа или 5 попыток |

## Минимизация PII

- IP хранится в сессиях/аудите; User-Agent сокращается до «ОС / браузер / устройство».
- `request_details` (IP, время, ОС, браузер, устройство) включаются в письмо и в ответ регистрации; `GET /register/preview-link` возвращает их владельцу ссылки.
- Логи stdout не содержат query, IP, Referer, UA (SafeFormatter).
- Sentry: allowlist projection, Replay только staging (см. observability).

## Замечания

- `erase_subject` ищет audit-записи по `identifier`/`username`/`email` с точным сравнением; при смешанном регистре идентификатора остаточная PII возможна (связано с Issue #50).
- Публичное подтверждение email (`/mfa/email/confirm*`) не требует браузерного proof; безопасность основана на секрете из письма.
- Юридические тексты описывают MFA как выключенные по умолчанию (расхождение, Issue #56).
