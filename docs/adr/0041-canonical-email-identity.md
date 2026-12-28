# ADR-0041: Канонический email и регистронезависимая уникальность

Статус: принято 26.12.2026. Закрывает Issue #50 и учитывает пересечение с #51; не меняет регистрозависимость username для входа.

## Контекст

Разные пути записи/поиска обрабатывали email по-разному: саморегистрация хранила lower-case, bootstrap и admin-проверки — как введено; логин искал точное совпадение; вход по email был ограничен 64 символами вместо 255; анонимное подтверждение использовало `scalar_one_or_none()` и падало `500` при legacy-дубликатах. PostgreSQL допускал `Case@example.test` и `case@example.test` одновременно. Автоматическое слияние или удаление аккаунтов при миграции недопустимо.

## Решение

- Единый helper `app/core/identity.py`: `canonical_email = value.strip().lower()`, `validate_email`, `validate_username`; константы длины вынесены в `app/core/limits.py` и используются моделями и Pydantic-схемами.
- Email канонизируется при записи и поиске во всех путях: bootstrap, admin create/update, регистрация и pending, вход, email verification, privacy-erasure и MFA email request. Username обрезается по краям, валидируется по общей политике (3–64 `[A-Za-z0-9_-]+`), но остаётся **регистрозависимым** для точного входа; bootstrap/admin согласованно проверяют коллизии username без учёта регистра, чтобы не создавать неоднозначные claims.
- Вход по email регистронезависим (`lower(email)`) и принимает identifier до 255 символов; сначала проверяется точный username, затем канонический email. `LoginRequest` и frontend `maxLength` увеличены до 255.
- PostgreSQL-миграция `0017_canonical_email_uniqueness` проверяет коллизии `lower(btrim(email, :trim_chars))` (включая табуляцию и Unicode-пробелы, как у Python `str.strip()`) отдельно в `users` и `pending_registrations` до изменения строк. Проверка и нормализация выполняются под одной блокировкой записи; диагностике достаточно числа групп/строк, без адресов и идентификаторов. При наличии дублей завершается `RuntimeError` без изменения/удаления/слияния аккаунтов. Только после успешной проверки нормализует существующие email и создаёт `UNIQUE INDEX uq_users_email_lower ON users (lower(email))`.
- Анонимный `/api/v1/mfa/email/request` при нескольких legacy-совпадениях возвращает нейтральный `200` без отправки письма; при одном неподтверждённом — обычный путь.
- Privacy-erasure очищает audit identifier/username без учёта регистра и pending-заявки по каноническому email.

## Альтернативы

1. **Сделать username регистронезависимым (`lower(username)` unique).** Отклонено: ломает существующий вход и регистрозависимую семантику username; отдельно фиксируем только политику email.
2. **Автоматически объединять/удалять дубликаты email при миграции.** Отклонено: риск потери аккаунтов и credentials; требуется ручное решение владельца.
3. **Проверять уникальность только в приложении.** Отклонено: гонки и обходные пути (bootstrap/CLI/будущие сервисы) допускают дубликаты; нужен индекс PostgreSQL.
4. **Нормализовать только новые записи, не трогая существующие.** Отклонено: поиск и privacy-erasure должны быть согласованы для legacy-данных; миграция нормализует их после безопасной проверки.

## Последствия

- Дубликаты email с разным регистром невозможны на уровне БД; вход по email работает при любом регистре и длине до 255.
- Миграция может потребовать ручного разрешения legacy-коллизий; это осознанный fail-closed шаг, а не автоматическое слияние.
- Username остаётся регистрозависимым; существующие аккаунты сохраняются.
- Downgrade снимает индекс, но не восстанавливает исходный регистр нормализованных адресов.

## Проверки

`tests/test_identity_and_limits.py`, `tests/test_email_request_duplicates.py`, `tests/integration/test_email_identity_canonical_pg.py`, `tests/integration/test_canonical_email_migration_pg.py`, `tests/integration/test_migration_drift_pg.py`, `tests/test_bootstrap_admin.py`, `tests/test_documentation_migration_head.py`; frontend LoginPage/types и полный component suite.
