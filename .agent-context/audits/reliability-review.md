# Reliability review

> Исходная ревизия: `1e2a216cfcdc44cbb232dd5ca7ca4c9de33ebd5f` · 2026-12-16 · Статический анализ.

## Подтверждённые проблемы (Issue)

| Issue | Первопричина | Влияние |
| --- | --- | --- |
| #49 | Нет обработчика SQLAlchemy connection-ошибок | Plain-text 500 вместо JSON 503 |
| #54 | Commit до аудита | Потерянный refresh при сбое аудита |
| #55 | Устаревшая ORM-коллекция ролей | Неверный ответ API |
| #61 | Аудит вне условия «удалено > 0» | Ложные success-события |
| #48 | `catch` без различения 401/5xx | Ложный выход в UI |
| #60 | 202 трактуется как успех | Ложное «письмо отправлено» |
| #47 | `delete_cookie` без Secure | Cookie не удаляется |
| #58 | Нет refresh после мутации assurance | Устаревший MFA-статус |

## Наблюдения (без отдельного Issue)

1. **`consume_rate_limit` коммитит транзакцию.** В `privacy.confirm_factor`, `elevate_session`, `verify_mfa_step_token`, `reauthentication.start/confirm` и login вызов стоит до/между блокировками. Сейчас последующие операции повторно валидируют состояние под блокировкой, поэтому эксплуатируемого последствия не найдено, но неявный commit в середине запроса хрупок: будущий код, полагающийся на незакоммиченные изменения до вызова, потеряет их. Рекомендация: вынести квоты в отдельную короткую транзакцию/сессию или документировать запрет.
2. **`get_current_session` делает commit на каждый запрос.** Дополнительная запись в БД; измерено в профиле производительности (9 SQL на `/me`).
3. **`has_current_acceptance`** выполняется многократно за запрос (в `get_current_user` и в обработчиках).
4. **`AuthService.authenticate_user`** содержит недостижимую/дублирующую проверку `REQUIRE_VERIFIED_EMAIL` после ветки MFA: первая проверка через `require_account_access` уже отбрасывает неподтверждённых. Не баг безопасности, но dead code.
5. **`EmailVerificationService.confirm_code`** выбирает последний токен по email без user_id; при двух пользователях с одинаковым целевым email один код «затенится». Availability.
6. **`_request_unverified_email`** использует `scalar_one_or_none()` по `lower(email)`; два пользователя с разным регистром → 500 (#50).
7. **`refresh_tokens`/`audit_events`/`authorization_codes`** растут до maintenance-очистки; TTL задан, но объём под нагрузкой не измерен.
7. **`maintenance_loop`** каждые 60 с на процесс; при масштабировании растёт число попыток, сериализуемых advisory lock.
8. **`AdminService.update_user`** перезаписывает роли даже при неизменном наборе (лишние DML), и `rotate_client_secret` без lock.
9. **`SystemService.get_or_create_configuration`** пишет из GET.
10. **`database_policy`** проверяет только версию и права роли; согласованность миграций с моделями — на тестах.

## Конкурентность и блокировки

Порядок `users → sessions → tokens/proofs` соблюдается в OIDC, MFA, privacy, admin, step-up. Advisory locks: admin `1129466199`, maintenance `1129466198`. Специфические риски:
- `exchange_code`/`rotate_refresh_token` сначала находят user_id без блокировки, затем блокируют user и снова читают токен: корректно при удалении между шагами (повторный select вернёт none).
- `redeem` блокирует user по proof-hash кандидату, затем строку: при replay строка остаётся (не удаляется), поэтому обнаружение работает.
- `privacy.request_deletion` удаляет текущую сессию в той же транзакции, где создаёт ограниченную: окно между commit и ответом не влияет.

## Ресурсы

- Backend: один процесс uvicorn (нет `--workers`), лимиты 512 MB/2 CPU. Argon2 ограничен 2 потоками.
- Body limit 64 KiB и таймауты 10/30 с.
- `_IN_MEMORY_REQUESTS` до 10 000 IP-ключей.
- DeniedAuditBuffer до 256 ключей.
- Потенциальная утечка: `WebAuthnChallenge`/`AuthenticationStep` и т.п. очищаются maintenance; при остановленном maintenance таблицы растут.

## Восстановление

- Backup/restore с повторным применением журнала удалений реализован; на текущем SHA не прогонялся.
- Maintenance mode отдаёт 503; UI неудовлетворителен (#45).
- При недоступности БД сервис fail-closed (кроме plain-text 500 на части путей, #49).

## Рекомендации

1. Исправить #49, #54, #61 (контракты и аудит).
2. Добавить тест на `consume_rate_limit`-границы.
3. Пересмотреть commit-политику в `get_current_session` (обновление активности пакетно/асинхронно).
4. Замерить объём таблиц под нагрузкой перед multi-replica.

## Ограничения

Runtime, load и PostgreSQL-воспроизведение не выполнялись в этой сессии.
