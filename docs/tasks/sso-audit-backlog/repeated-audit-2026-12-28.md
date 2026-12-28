# Повторная локальная приёмка SSO, 28.12.2026

Область: исходники Draft #74 f81248514a9512b6e6c83777c791a6e33a2b6465 плюс согласованная интеграция #73 и исправления SDK/0017. Это не production-приёмка. Статус GitHub проверен для каждого номера: все 25 Issues **open**. Проверки ниже различают настоящие зависимости и синтетические данные. Для backend-строк, где ниже указан тест без результата, использовать результат общего финального PostgreSQL-прогона, не результаты старого SHA.

| Issue | Проверяемый результат, тест или граница |
|---|---|
| #45 | С выключенным backend: настоящий nginx 1.26.3 + локальный TLS вернул 503/no-store на 6 маршрутах, после снятия marker 200. Chromium: 4/4 light/dark × 390/1280, виден SVG, применён стиль, нет overflow, запросов subresource и нарушений CSP. Без production/ACME. |
| #47 | Chromium: реальные Set-Cookie/очистка __Host- session и interaction через локальный HTTPS, а также alx_session через dev HTTP. |
| #48 | Chromium: 503 сохранил текущий профиль; retry без перезагрузки. React и компонентные проверки дополнительно покрывают устаревшие ответы. |
| #49 | Блокер pool/disconnect и восстановление: tests/integration/test_database_unavailable_recovery_pg.py; не production outage. |
| #50 | Исправлена разница btrim и Python strip в 0017: общий набор Unicode/ASCII whitespace и writer fence. Реальные PostgreSQL кейсы столкновения users/pending с табами, переносом строки, NBSP, U+3000 до любых изменений; после явного устранения синтетической коллизии данные нормализуются, индекс присутствует. Сверка schema/identity/migration/docs: 11/11. Legacy-коллизии разрешает оператор; никакого слияния, удаления или чтения персональных адресов. |
| #51 | Поля и лимиты: tests/test_identity_and_limits.py с границами БД/422; production данные не использованы. |
| #52 | Purpose событий/отсутствие дублей: tests/integration/test_passkey_audit_purpose_pg.py; подлинный аппаратный ключ не использовался. |
| #53 | Зарегистрированные route templates при отключённой Sentry, без raw path в логе: tests/test_access_log_routes.py. Production observability не проверялась. |
| #54 | Выпуск/ротация и аудит в одной транзакции: tests/integration/test_oidc_transaction_atomicity_pg.py, сбой записи аудита синтетический. |
| #55 | Ответ PATCH показывает фактические изменённые роли: tests/integration/test_admin_users_roles_pg.py. |
| #56 | Согласованы default-on TOTP/Passkey/Recovery/admin MFA, ограничения explicit-disable; Terms 2026-12-27 в статусе draft. Не утверждались за владельца. |
| #57 | Фактический fresh 0001→0017 и документационный guard. Повторно проверен актуальный validator схемы; см. #50. |
| #58 | Chromium: после смены пароля старый MFA не показывается, следующая административная операция запрашивает фактор. |
| #59 | Chromium: сначала пароль, затем Passkey/TOTP, mobile/desktop/error recovery. Component suite: поздние ответы предыдущей операции и закрытие запроса проверяются изолированно. |
| #60 | Chromium: нейтральное условное сообщение resend, без обещания отправки; настоящая почта не использовалась. |
| #61 | Успех отзыва только для изменённой собственной сессии, отдельный miss: tests/integration/test_session_revoke_audit_pg.py. |
| #62 | Ограниченная admin enrollment session не выпускает code: tests/integration/test_oidc_contract_remediation_pg.py. |
| #63 | Канонический scope при code/refresh, порядок и совместимость UserInfo: tests/integration/test_oidc_contract_remediation_pg.py. |
| #64 | Query-only response mode, фактически поддержанная политика ACR: tests/integration/test_oidc_contract_remediation_pg.py. Сторонние RP и решение владельца отдельно. |
| #65 | Chromium: почтовая ошибка не представляется успехом, затем повтор восстановления; tests/integration/test_email_verification_delivery_pg.py. Без SES/Testmail. |
| #66 | Расширен существующий v1 на 4 HTTP-case: отсутствие/неканонический UserInfo в discovery, UserInfo 401/403. Совместимость с предыдущими 12 cases сохранена. 5/5 тестов версии/схемы. |
| #67 | Python проверяет полный discovery, различает invalid_token и authorization от UserInfo. wheel + sdist; чистая установка wheel с py.typed, 55/55 тестов, зависимости совместимы; strict mypy 11 файлов. Без публикации PyPI. |
| #68 | Rust требует одинаковый BASE_URL для шести endpoint одного discovery, отклоняет смешанный документ. Rust 1.100.0/MSRV: 12 unit + 1 doctest; fmt, Clippy all-targets/all-features -D warnings, minimal/no default PASS. |
| #69 | На актуальном коде полная синтетическая 3×2-матрица: Python 3.11.18/3.12.16/3.13.5 × Rust 1.100.0/1.101.0, по 28 подписанных утверждений и 16 HTTP сценариев для каждого сочетания. Это НЕ замена live контрактам на серверном OP, не запуск hosted Docker matrix. |
| #70 | 24/24 запросов к настоящему nginx + локальный TLS + реальный ASGI handler legal: для 4 путей HTML/Markdown, HEAD/ETag, conditional 304, invalid query 400, unacceptable 406 и заголовки кэша. Без production, частных данных или внешней отправки. |

Объединённый frontend: ESLint, TypeScript (production/test), build PASS; Node 20 tests + Vitest 101 component PASS; 8/8 Chromium (в сравнении с четырьмя отдельными визуальными профилями maintenance). Компонентные проверки и Chromium на fixtures не подтверждают внешнее письмо, физический Passkey или production SSO. В исходниках проверены filelock 4.7.0 / Vite 8.4.4 / ESLint 10.17.0 / typescript-eslint 8.76.0 / parse5 8.1.1. Поздний operator delivery из CTL и его provenance проверяются отдельно.

## Дополнительный CI/Unicode audit

Hosted CI первого интеграционного checkpoint выявил ошибки Ruff format в двух новых файлах и два сигнала secret scan на одном публичном wheel SHA-256. Исправлено форматирование, с проверкой AST-эквивалентности MP producer; единый проверенный публичный fingerprint хранится в одном helper, добавлена только его точная запись в baseline. Ruff check/format (325 файлов), secret self-test (контрольный секрет отвергнут, 154 reviewed fingerprints, 0 новых) проходят.

Реальное PostgreSQL 16 C.UTF-8 и Python различают lower для dotted I и contextual final sigma. 0017 теперь использует исторически зафиксированный Python strip/lower, keyset batch 500, максимум 100000 distinct canonical email на users/pending, default deterministic collation и равенство SQL lower(canonical) до UPDATE, все три таблицы под единым writer fence. Ошибки содержат только имя таблицы/числа; транзакция не фиксирует частичные записи. Реальные тесты отказа при коллизии, неподдерживаемой collation, пределе и restricted migration role. **38/38** targeted PG и 1/1 реальный двухбазовый MP/SSO consumer; подписанный CTL pin и production migration ещё не выполнены.

Read-only ALX-3: SSO healthy 1/1, runtime 0.3.0, schema 0016_session_assurance, exact verified-CI provenance 1e2a216, установлен CTL 1.3.14; свежий backup delivery marker, pending/failed=0. DNS/TCP/TLS доступны (HEAD probe HTTP 405); архив не расшифровывался и production строки не читались. Для 0017 требуется только отдельная согласованная операция, проверенная копия и возможность штатного восстановления. Никакого production DDL до разрешения.

## Дополнительный CodeScene code-health цикл

На `c0df2758b8aebf8be20d2e890bf7eaedf2ad3830` все три штатных Actions прошли (CI, SDK contract, Rust SDK), но отдельный CodeScene Code Health Review check 161413792118 сообщил два hotspot declines, 34 новых файла ниже 10.00 и 9 файлов с critical code-health rules. Это независимый структурный gate, не список подтверждённых уязвимостей. Не отключали правила/не нажимали Suppress. Сфокусировали рефакторинг на семантическом разделении ответственности admin/MFA, HTTP client/legal/cookies, SDK verifier и lifecycle, canonical migration + evidence, content negotiation, контрактном и тестовом orchestration. Сохранены подписи, scope/issuer/expiry/Audience/ACR/AMR, привязка CSRF/grant, ограничения migrations, отсутствие раскрытия credentials и все сценарии. Дополнительно исправлен реальный двойной конфликт username+email между двумя аккаунтами (bounded existence check, не HTTP 500), а также отсутствие зарегистрированного reauth handler во время digest (исходный ApiError вместо stale handler). Peer review и адресная реальная PostgreSQL, Chromium, SDK/contract/differential проверка проведены в независимых копиях. Новый внешний CodeScene score нельзя считать успешным до результата его check; полная интеграционная проверка повторяется.

Внешняя оценка следующего checkpoint c395dcf5e80e35a362889a8726f2da982a523b00: CodeScene улучшил AdminService 6.86→9.69, client.ts 7.31→8.13, check_ec2_nginx.py 9.21→10.00. Critical files снизились 9→2, hotspot declines 2→1, new files below 10 34→23. В ответ выполнен второй адресный рефакторинг без suppression: типизированный PreparedRequest, сохранение validation/issue order admin client, literal-edge и HTTP negotiation decomposition, Rust JWKS/URL/step-up/cache/bearer/contract flow, typed Python contract context, cookie policy и semantic test helpers. Не менять production поведение ради численной оценки. Все прежние сценарии/crypto bindings retained, реальные адресные PG, API, 3×2 SDK matrix, frontend unit/component/Chromium и differential tests пройдены. Фактический новый CodeScene результат должен быть отдельно подтверждён на опубликованной ревизии.
