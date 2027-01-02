# SSO-CTL-UX-MARKDOWN-01 — матрица приёмки

Исходный main: `2547331aa3d5c3c9e7689fe1397cdc5decff0e41`.
Предшествующий HEAD ветки Settings: `200387970aae235076bda17c32cc39893e8c81fb`. Изменения накапливаются в этой же ветке, без переписывания истории.

## Границы

- Только исходники, тестовые данные и изолированные локальные стенды.
- Юридическое содержимое и Issue #76 отдельно. Рабочий ALX-3, DNS, production, реальные письма, релиз и merge не входят в задачу.
- PASS фиксируется по фактическому запуску на указанном дереве. Source/fixture, native sandbox, browser, Docker, hosted CI и production — разные уровни доказательств.
- Существующие обязательные security gates сохраняются; открытые внешние критерии не считаются пройденными по mock/exit code.

## Доверенный вход CTL

| Параметр | Значение |
| --- | --- |
| Релиз | `v1.4.7` |
| Release commit | `b573a36c836e461b0efb59d301cf5a03d43fe12d` |
| Build source | `eef6aab93d9c44ad9dcc1b159d8917a9961b065c` |
| Manifest SHA-256 | `9013889b4db12eaee90462a007f2c2aef7fdb0de68bae810a208c0b687024b4b` |
| Detached signature SHA-256 | `a204503a612d4b221ca143f4c82ba3cddf9d97374addbf837726287ef27fc84a` |
| Owner public DER SHA-256 | `143ee63919d28cb6f3e7983f157522f7283e8867dcf91136aaf11120a0dd7418` |
| Signing input SHA-256 | `b2a628e8b5fb5c3758fe8f30cd9cefcdf5de0f5b408a4a31f7df13132c8731d4` |
| ssoctl | 467538 bytes; SHA-256 `56fe7944b93ee45f3573f605b80748242c678d6cd54cc16da22d4553aa8a6114`; Git blob `df1118453d0b9daf9f09c735e41eecd14dddb504` |

OpenSSL Ed25519 verification: PASS на точном signing input и независимо закреплённом public DER. `python -I -B ssoctl --version`: 1.4.7, target/project=sso, source_commit и content hash совпали. Закрытый ключ не использован.

## Программа приёмки

| Критерий | Требуемое доказательство |
| --- | --- |
| CTL #27 | Точные подписанные bytes, provenance, воспроизводимая сборка, producer runtime Settings, отказ на несовместимой конфигурации, реальные Docker/CTL qualification отдельно |
| SSO #77 | Один ручной ввод текущего пароля в операции; обязательные server reauth и MFA, отмена/ошибки/session expiry, replay и отзыв сессии, отсутствие хранения секретов; component + real browser desktop/mobile |
| SSO #70 | Только allowlisted публичные пути; no change legal content; GET/HEAD, query/Accept, HTTP content/cache/ETag, ошибки, HTML/OIDC/API/maintenance parity, Nginx syntax and loopback native; действующая конфигурация отдельно |
| Качество | Ревью всех изменённых файлов и их зависимостей, регрессии PostgreSQL + frontend/SDK, lint/typecheck/build, secret/dependency scans, CI/CD policy; real Docker/browser gates если доступны |
| Production | Отдельное согласование owner; не выполнялось |

## Реализация и циклы проверки

- CTL: прежняя ветка Settings сохранена, закреплены точные байты подписанного 1.4.7 и связывающий provenance. Все четыре артефакта и манифест воспроизведены побайтно официальной сборкой из 41 входа, каждый вход сопоставлен с Git blob/size доверенного исходного дерева. Проверен consumer-протокол реальным поставленным оператором, изолированная wheel-проверка Settings и negative receipts. Native Docker smoke добавлен к существующему обязательному CI job с неизменяемым image ID и проверкой effective isolation до запуска. Review исправил устаревшие version fixtures, недетерминированную синтетическую конфигурацию и проверки изоляции/cleanup. Secret baseline изменил только две существующие записи подписанного generated artifact/provenance; правила и остальные записи не изменены.
- #77: обычная и обязательная смена пароля используют пароль из формы для серверного reauth точного payload; MFA при наличии фактора сохраняется. При потере ответа не происходит автоматического повторного submit. Текущий пароль вручную вводится один раз внутри операции (вход — отдельная операция). Review исправил сохранение challenge при повторно использованном TOTP, отмену начального запроса, безопасный 422, возврат клавиатурного фокуса и read-only восстановление состояния в обоих сценариях после неопределённого результата. Добавлен охраняемый синтетический E2E с настоящим MFA и сценариями cancel/retry/replay/login, а также PG regression. Пароли не сохраняются в storage. Security gates backend не ослаблены.
- #70: Nginx-фрагменты для ALX-3 + точечный общий parser routing для остальных трёх шаблонов и Vite. Review исправил точное соответствие регистра, независимую проверку query и Accept, верхний предел fast-path, заголовки/кеш ошибок, отключение наследуемого proxy-cache в публичных маршрутах, достоверность теста и условия отката. Отдельный профиль не применялся к действующему ALX-3; [инструкция владельцу](../../../deploy/alx3/README.md) требует сверки фактической конфигурации и отдельного допуска.
- Зависимости: минимальный lock-only update трёх dev-only узлов, runtime closure побайтно неизменна как JSON. 14 → 2 moderate в npm full audit, 0 high/critical, runtime audit 0. Оставшиеся moderate относятся к dev-only glob/Sentry tooling; исправленный glob требует другой major, совместимое обновление отсутствует. Python strict audit: 99 зависимостей, 0 findings, 0 skips. Не скрывали отчёты и не меняли billing.

## Фактическая проверка интегрированного кода

Кодовый снимок до итогового отчёта: `55c175554e50f1b2220632e0ecfffce39090bc6a` (локальный test commit `54f4af8cdbfaac86fdc938bee57f91b2f7cb82bd`). Независимое комплексное source review по всей разнице с main: после исправления normal-account uncertainty и повторной проверки последней несемантической правки scanner **PASS**, подтверждённых открытых программных замечаний в проверенном diff нет. Ни одна проверка не подавлена.

| Проверка | Результат / ограничение |
| --- | --- |
| CTL signed consumer и deployment suite | 261 PASS + 14 subtests, без skip/fail; 16 native installed-wheel Settings cases, 14 unit image isolation, 6 consumer cases. Это адресные проверки, пересекаются с полным pytest; не суммировать. |
| PostgreSQL 16.16 | Полный прогон на интегрированном backend-снимке указан ниже. Отдельная guarded PG-проверка #77: 13/13 PASS; профиль enabled 20/20, explicitly-disabled 4/4. |
| Frontend | Node 24.24.0, npm exact updated lock, lint, TS app/tests, 21 unit, 141 component, production build PASS. Playwright discovery: 69 сценариев / 13 файлов. |
| Markdown | Nginx 1.26.3 Debian signed package, CPython 3.12.16, hash-locked ASGI. 4 × 172 actual loopback HTTPS checks (688 total): один ALX-профиль и три map-only шаблона через тот же synthetic harness; не полные production vhosts. 38 public representation + 20 CI policy pytest PASS. Vite middleware test PASS. 5286 decoded bytes; медиана ALX loopback TLS 4.669 ms (30 запросов с новым TLS), не production benchmark. |
| Статические gates | Ruff check/format 335 файлов, mypy 94, hashed/runtime/build locks, version, pip check, policy scan и полный secret scan (3830 candidates, 0 new; контрольный синтетический секрет отвергнут) PASS. |
| Browser/visual | BLOCKED: signed Debian Chromium 156.0.8078.159 с sandbox включённым завершился до открытия страницы, socket EPERM. Полное E2E, реальный desktop/mobile в обеих темах не объявлены PASS. |
| Docker/native CTL | BLOCKED: Docker CLI и daemon socket отсутствуют; source tests не заменяют фактическую сборку/запуск. CI добавлены обязательные Settings image и Markdown checks без изменений runner/permissions, existing gates сохранены. |
| Hosted CI/CodeScene | На момент локального отчёта не выполнены на новом remote HEAD. Учтены предыдущие замечания CodeScene к сложным условным выражениям, структурные изменения и независимый аудит; текущий внешний gate отдельно. |
| Live ALX-3/production | NOT PERFORMED; DNS, SSO runtime, Nginx live, данные, ключи, реальная рассылка, merge/release не менялись. #76 и legal содержимое не изменены. |

## Полный native PostgreSQL gate

Чистый изолированный PostgreSQL 16.16 из подписанного PGDG; migration head `0017_canonical_email_uniqueness`, официальный fresh-only marker и синтетические данные. Exact backend snapshot: `12631ee6377759afb72f3ed8c50ce4cf61d08a33`. Первый полный запуск дал 16 fail (все RuntimeSettingsValidationTest), 1136 PASS: `-I` закономерно игнорировал PYTHONPATH, а стенд содержал установленный baseline вместо candidate package. Создана новая среда с полным hash-lock и установленными backend/SDK точной candidate ревизии, как в CI; `pip check` PASS. Повтор всех 16 адресных cases: 16/16 PASS без изменения кода/тестов. Повтор полной программы: **1152 PASS, 16 platform skips, 5 external-email deselected, 28 subtests PASS, 0 fail, exit 0, 240.88 s**. Дополнительно в этой же установленной среде enabled 20/20, explicitly-disabled 4/4, обе exit 0. 4 существующих deprecation warnings не скрыты.

От snapshot полного PostgreSQL до финального проверенного кода изменены только frontend (включая tests) и additive CI step с одним static CI-policy test. Backend, migrations, PG tests и Python package locks идентичны. Поэтому отдельно повторены полная frontend программа, static policy и Nginx harness, а не выданы за повторное выполнение PG на другой ревизии. Итоговый ledger меняет только документацию после финального source-аудита.

**Вывод:** локальный программный кандидат и независимое ревью PASS; issue closures не утверждаются. Открытые runtime-гейты: Docker image/Compose + actual CTL Settings qualification, browser E2E/visual, CI/CodeScene нового HEAD и separately approved operational ALX-3/SSO acceptance.
