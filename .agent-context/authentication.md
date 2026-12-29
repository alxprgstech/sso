# Аутентификация пользователя

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · Проверено: 2026-12-16 · Область: пароль, регистрация, восстановление, email.
> Ключевые файлы: `backend/app/services/auth_service.py`, `registration_service.py`, `mfa_service.py` (EmailVerificationService), `backend/app/core/security.py`, `backend/app/api/auth.py`, `api/mfa.py`.

## Пароли

- Argon2id: memory 65536 KiB, time 3, parallelism 4, salt 16, hash 32; dummy-hash для неизвестного пользователя.
- Политика: 15–128 Unicode-символов; отклоняются common-password blocklist (офлайн-список SECLIST), повторяющиеся строки, полностью одинаковые символы; нет требований к составу.
- Admissible-параллелизм: thread pool 2, admission 16, ≤2 на источник; при насыщении 429 `authentication_busy` + `Retry-After: 1`.
- Rehash при смене параметров после успешной проверки.

## Login

- Email во всех путях канонизируется `strip().lower()`; вход по email регистронезависим и принимает identifier до 255 символов, username остаётся регистрозависимым (сначала точное совпадение username, затем email). Schema-лимиты и общие правила — `core/identity.py` и `core/limits.py`; bootstrap/admin проверяют ту же политику.
- Лимиты PostgreSQL: 30/60 с на IP; 5/60 с на identifier+source; 5/60 с на account+source (username и email одного аккаунта делят бюджет).
- Одинаковый ответ «Неверный логин или пароль» для неизвестного, неактивного и неверного пароля.
- Временный пароль: если `requires_change` и он уже использован/истёк → отказ; иначе сессия `password_change` ≤10 мин.
- При наличии подтверждённого фактора выдаётся `mfa_token` (JWT `mfa_step` + строка `authentication_steps`), сессия создаётся только после подтверждения.
- Если у аккаунта есть фактор, но соответствующий feature выключен → fail-closed (`login_blocked_mfa_disabled`).
- `REQUIRE_VERIFIED_EMAIL=true` блокирует вход неподтверждённых (кроме путей восстановления email).

## Регистрация (self-service)

1. `POST /register` (только режим `open`): rate limit IP + email-request; одинаковый путь для всех identities; пароль хешируется сразу; `pending_registrations` upsert по email под advisory lock; код (HMAC), ссылка и action (SHA-256), browser-secret (SHA-256), согласия; commit; затем отправка письма.
2. Письмо: 6-значный код и ссылка (10 мин), `MAX_SENDS=3`/час.
3. Confirm по коду/ссылке/Gmail action: требует тот же browser cookie, проверяет TTL, failed_attempts (<5), код/link/action; только затем проверяет коллизию User и создаёт пользователя с `email_verified=true`, ролью `user`, согласиями и Argon2-хешем.
4. Коллизия на confirm → 409 `user_already_exists` (после владения почтой).

## Email-change / верификация существующего пользователя

- `POST /mfa/email/request`: для аутентифицированного — смена адреса требует reauth; письмо на новый адрес.
- `POST /mfa/email/confirm[-code]`: одноразовый токен/код, ≤5 попыток, сверка `security_revision`, при смене адреса — уведомление, инвалидация состояния безопасности.
- Токен хранится как SHA-256, код как HMAC-HKDF(SESSION_SECRET_KEY).

## Восстановление доступа

- Публичный путь «забыли пароль» отсутствует. Есть email-верификация для неподтверждённых и admin-recovery CLI (`app/cli/admin_recovery.py`), а также временные пароли администратора (15 мин, одноразовые, принудительная смена).
- Администратор без фактора получает onboarding-сессию: только настройка MFA, elevate и базовые действия.

## Наблюдения

- Терминология/поведение «восстановление пароля» отсутствует — это продуктовое решение, не дефект; но документация должна явно описывать путь восстановления.
- `AdminService.create_user` uniqueness-check регистрозависим (см. Issue #50).
- Юридические тексты (Terms) утверждают, что MFA «выключены по умолчанию» (Issue #56 + доп. файл `backend/app/legal.py`).
