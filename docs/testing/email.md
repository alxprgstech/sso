# Реальные email integration/E2E — testmail.app

TASK-103, ADR 0009. Это тестовая инфраструктура: FastAPI → общий verification MIME → существующий SES → testmail.app → Python GraphQL polling. Production services, схема БД и зависимости runtime не изменены. Unit tests используют MockTransport/fake SES; обычный browser suite сохраняет SMTP capture.

## Предварительные условия

1. Essential account testmail.app: получите API key и назначенный namespace в [console](https://testmail.app/console). Ограничьте key этим namespace. Адрес `namespace.tag@inbox.testmail.app` создаётся без регистрации mailbox.
2. SES production access в выбранном регионе, включённая отправка и verified sender domain. Sandbox не допускает произвольных уникальных получателей. Запрос production access выполняет владелец отдельно; helper AWS не меняет.
3. Выделенная PostgreSQL с миграциями и штатным fresh-test marker. Рабочая Compose БД не подходит. Guard запрещает очистку без marker/допустимого имени; SQLite не применяется.
4. Python с requirements-lock.txt и установленным backend, Node с `npm ci`, Chromium (`npx playwright install chromium`). Для runner frontend должен собраться; порты 8000/5173 должны быть свободны.

На 02.10.2026 наблюдался SES sandbox; testmail credentials и локальный TEST_DATABASE_URL отсутствовали. Реальная доставка и live flows ещё не приняты.

## Переменные

| Переменная | Секрет | Локально | GitHub Actions | Обязательность |
|---|---|---|---|---|
| TESTMAIL_API_KEY | да | корневой игнорируемый .env | Secret | внешняя группа |
| TESTMAIL_NAMESPACE | нет | .env | Variable | внешняя группа |
| TESTMAIL_TIMEOUT_SECONDS | нет | .env/env | Variable/default 120 | optional |
| TESTMAIL_POLL_INTERVAL_SECONDS | нет | .env/env | Variable/default 2 | optional |
| AWS_ACCESS_KEY_ID | credential | .env или стандартная AWS chain | Secret | CI |
| AWS_SECRET_ACCESS_KEY | да | .env или AWS chain | Secret | CI |
| AWS_SESSION_TOKEN | да | .env или AWS chain | Secret | временные credentials |
| SES_REGION | нет | существующие Settings | Variable/default us-east-1 | optional |
| SES_FROM_EMAIL / SES_FROM_NAME | нет | существующие Settings | Variables: явно утверждённый SES_FROM_EMAIL / optional SES_FROM_NAME | sender обязателен для hosted live gate |
| TEST_DATABASE_URL | может содержать пароль | environment, отдельная test DB | service job | integration/E2E |
| PYTHON_BIN | нет | runner задаёт sys.executable | runner | прямой Playwright wrapper |

Settings наследует центральный `app.config.Settings`; тот же dotenv/environment precedence. Корневой .env читается независимо от cwd. Test-only поля не добавляются production Settings. API endpoint фиксирован: HTTPS GraphQL POST с Bearer header; ключ не попадает в URL/arguments. Не добавляйте настоящие значения в .env.example.

```dotenv
TESTMAIL_API_KEY=
TESTMAIL_NAMESPACE=
TESTMAIL_TIMEOUT_SECONDS=120
TESTMAIL_POLL_INTERVAL_SECONDS=2
```

TEST_DATABASE_URL должен быть явно экспортирован: pytest DB guard намеренно не читает его из dotenv. Используйте существующую инструкцию [тестовой БД](../../README.md) и scripts/init_fresh_ci_test_marker.py; не создавайте marker на существующей рабочей базе. Для локального marker применяются строгие ограничения скрипта `--local-fresh`.

## Запуск из корня репозитория

```text
python -m tests.helpers.testmail_cli preflight
pytest tests/integration/test_testmail_email_pg.py -m email_external --run-email-tests -x --tb=short
python scripts/run_e2e_suite.py --suite email
```

Обычный pytest всегда deselects email_external, даже с credentials. Явный запуск без key/namespace даёт UsageError до БД. `--showlocals` и xdist запрещены внешней группе: текущие PostgreSQL fixtures очищают общие таблицы. Integration teardown использует прежний DB guard и удаляет синтетические данные. Browser runner использует прежние seed/start/preflight/stop инструменты, отдельные временные pid/log файлы и finally cleanup. E2E seed содержит только вспомогательные аккаунты; проверяемый новый пользователь проходит настоящее подтверждение.

Email profile фиксирует SES, testing, REQUIRE_VERIFIED_EMAIL=true, обязательное email и три выключенных MFA-флага; DSN backend совпадает с TEST_DATABASE_URL. BASE_URL=http://localhost:8000, FRONTEND_URL=http://localhost:5173. Готовый standalone стенд можно проверить `cd frontend && npm run test:e2e:email`, задав PYTHON_BIN и правильный profile; предпочтителен runner.

## Покрытие и ожидание

Пять integration cases: регистрация code/link/resend; исходно неподтверждённый обычный пользователь code/link. Проверяются реальное письмо, отсутствие пользователя до подтверждения, неправильный OTP, preview без погашения, replay, verified login, обычная роль и отказ admin API. Browser cases независимо открывают регистрацию через admin UI с re-auth, подтверждают code/link и проверяют обычный кабинет; закрывают регистрацию в finally. Штатно 6 integration + 2 browser = 8 писем. Password reset/email login отсутствуют в бизнес-контракте и не добавлены.

From/To разбираются семантически; subject точный; проверяются text/HTML, username, 10 минут и сведения о запросе, ведущие нули шестизначного ASCII OTP, совпадение text/HTML ссылки, точные origin/port/path/mode и единственный token, отсутствие attachments. HTML parser не извлекает код из script/schema. Ссылка не открывается до проверки origin.

Каждый адрес содержит context hash + UUID128. Контекст включает workflow run/attempt/job/worker/test; повторный запуск создаёт новый адрес. Checkpoint фиксируется до send, хранит IDs и hashes содержимого уже полученных писем; последний исключает запоздалые копии SES при resend. Фильтр — namespace + exact tag + received timestamp с 5s overlap, затем recipient/ID/content. Sender Date не используется.

GraphQL polling livequery=false: monotonic deadline 120s, interval 2s+jitter, connect ≤5s/read ≤10s с ограничением оставшимся временем. Только read-запросы повторяются на network/5xx/429 (Retry-After), bounded backoff и общий deadline; auth/schema ошибки немедленны. Новая регистрация/отправка и целый test автоматически не повторяются. Browser timeout 180s, один worker, retries=0; bridge имеет собственный ограниченный timeout и завершает child. Увеличение poll timeout выше 120 требует согласовать browser timeout/bridge бюджет, иначе browser не сможет дождаться helper.

Публичная schema проверена read-only 02.10.2026: Email.to/from — String, timestamp — Float, headers — HeaderLine {key,line}; Attachment — отдельный тип. Доступ ключа к namespace и реальный доставленный ответ проверяются authenticated preflight/live acceptance, пока заблокированы. [Документация API](https://testmail.app/docs/), [attachments](https://testmail.app/blog/email-testing-in-php-with-testmail/).

## CI / release

Добавьте repository Secrets TESTMAIL_API_KEY, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY и при необходимости AWS_SESSION_TOKEN; Variables TESTMAIL_NAMESPACE, SES_FROM_EMAIL (явно утверждённый тестовый sender identity) и опциональные SES/poll параметры. Essential принят для проекта; следите за квотой писем и расходов. Значения ключей не передавайте через чат, PR, отчёты или shell history.

На push main отдельный job email-e2e-credentials без checkout, установки зависимостей и обращения к AWS проверяет полноту конфигурации (оба AWS ключа, TESTMAIL_API_KEY, TESTMAIL_NAMESPACE, SES_FROM_EMAIL). Если какого-либо обязательного значения нет, он возвращает только `available=false`, пишет notice/summary без значений и пропускает внешнюю группу. Такой результат не доказательство доставки и не закрывает TASK-103/live-приёмку.

Для явной приёмки владелец, после review точной main-ревизии и проверки выделенной IAM policy и sender, запускает CI workflow на **main** с input `run_email_tests=true`. В этом режиме неполная конфигурация считается ошибкой, а не silent skip. Ручной CI без флага не отправляет письма. Оба внешних jobs не запускаются на PR и ручных других ветках; явный mandatory request вне main завершается ошибкой без доступа к secrets. Release вне main явно отвергается первым шагом до checkout. Release явно передаёт четыре Secrets и `run_email_tests=true`, без inherit: неполная конфигурация блокирует release build. До предоставления ключей коду checkout проверяется принадлежность SHA истории origin/main; install/build не получают ключи. У SES job отдельный PostgreSQL service, миграции и fresh marker; API phase перед browser phase. Sandbox, нарушение IAM, ошибка доставки или timeout остаются failed; continue-on-error не используется. EC2 CD разрешён отдельно: [инструкция](../ec2-deployment.md); SES release-проверки этим не заменяются.

Secrets не доступны напрямую в job `if`; условие использует boolean output credentials job. Подход следует [документации GitHub Actions](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets). Offline-проверка gate: `python -m pytest tests/test_ci_email_credentials.py -q`; синтетические ключи, Bash, без AWS/testmail запросов и писем.

IAM CI credentials выделенные: ses:SendEmail для sender identity с ses:FromAddress и ses:Recipients `namespace.*@inbox.testmail.app`; read-only preflight требует ses:GetAccount, ses:GetEmailIdentity, ses:GetConfigurationSet. GetAccount обычно требует Resource=*; identity/config-set permissions ограничивайте поддерживаемыми ресурсами. Проверяйте фактическую IAM policy в выбранном аккаунте; helper её не создаёт.

## Безопасность и диагностика

Backend child получает AWS chain, но не TESTMAIL_*; frontend preview/build не получает AWS_* / TESTMAIL_*. Python helper работает вне браузера и передаёт OTP/link только через private JSON pipe. TLS verification включена, redirects запрещены. Не включайте HTTPX/httpcore/botocore debug, environment dumps, pytest --showlocals или raw HTTP traces.

Внешние pytest failures сохраняют failed outcome, но убирают assertion locals/captured logs; безопасная EmailTestError различает timeout/API/контракт. Другие errors показывают только case/stage. Playwright trace/screenshot/video выключены, reporter не сохраняет errors/stdout/URLs/steps/attachments. Private CLI stderr преобразуется wrapper в фиксированную категорию timeout/authentication/contract/otp/link/content/configuration/helper; browser reporter сохраняет только эту категорию или browser/none, не текст ошибки. Job публикует только artifacts/email/{pytest,browser,runner}-summary.json по allowlist; raw server logs и test-results не загружаются. Temporary runner logs удаляются после остановки. Не загружайте произвольные локальные отчёты внешней группы как artifacts. GitHub masking — дополнительная защита, не замена отсутствию секретов в выводе.

.env игнорируется Git; `git check-ignore .env` и secret scanner проверяйте перед commit. Новые scanner findings требуют просмотра; реальный key не добавляйте в baseline. Детектор синтетического контроля остаётся обязательным. Используйте также secret scanning платформы, если доступно для закрытого репозитория.

| Сбой | Действие |
|---|---|
| Credentials required | заполнить локальный .env / GitHub Secrets и Variable, не отправлять ключ в issue/log |
| SES sandbox | владелец получает production access в нужном регионе; не менять transport/политику |
| GraphQL contract/auth error | проверить scope key и namespace; schema drift исправлять с offline regression test |
| Timeout | проверить SES acceptance/audit category, sender identity, account quotas, доступность провайдеров; не повторять send автоматически |
| Body/OTP/link mismatch | исследовать шаблон приватно; не печатать письмо/код/token; исправить первопричину |
| DB safety error | отдельная свежая test DB с корректным marker; не обходить guard |
| Cleanup failed | проверить собственный pidfile и владельца порта; не убивать чужой listener |

Delete API отсутствует, письма удаляются автоматически по retention Essential (1–3 дня); cleanup testmail не нужен. Paid API: избегайте устойчивых >5 req/s на key и >10 req/s на IP; текущий последовательный polling остаётся значительно ниже. Параллельные runs имеют разные mailbox; xdist потребует отдельную DB/backend на worker. Получение письма не доказывает отображение Gmail AMP/OTP cards. [Retention и лимиты](https://testmail.app/docs/), [тариф](https://testmail.app/pricing/).

## Offline Resend regression

Третий provider проверяется tests/test_resend_email.py, дополнительными serialized-envelope cases в tests/test_sentry.py и tests/integration/test_resend_email_pg.py. Последний требует прежнюю guarded PostgreSQL, но provider HTTP использует MockTransport с синтетическим key: внешних писем нет. Все тесты автоматически входят в существующий обычный pytest tests/; CI/release SES/testmail сценарии не заменяются Resend и их credential gates сохраняются. Не задавайте настоящий RESEND_API_KEY для тестов. Точные команды/результаты: [приёмка Resend](https://github.com/alxprgstech/sso/blob/3603d5721938f594d7892c8c33ba33912906bcb4/docs/acceptance-resend.md).

### Редактируемое пробное письмо SES

`scripts/send_test_verification_email.py` отправляет пробное письмо в оформлении подтверждения ALXPRGS. Редактируйте `SUBJECT`, `TEXT_TEMPLATE` и `HTML_TEMPLATE` в начале файла; подстановки `{code}` и `{time}` заполняются при запуске. Text и HTML редактируются отдельно. Шестизначный случайный код не сохраняется в БД и не подтверждает аккаунт. AMP и действующей ссылки подтверждения в этом письме нет.

После установки backend-зависимостей запустите из корня репозитория, заменив пример адресом получателя:

```powershell
python scripts/send_test_verification_email.py --to recipient@example.com --dry-run
python scripts/send_test_verification_email.py --to recipient@example.com
```

Первый запуск проверяет письмо без AWS; второй отправляет через SES независимо от `EMAIL_PROVIDER`. Скрипт читает корневой `.env`; существующее окружение приоритетно. Используются `SES_REGION`, `SES_FROM_EMAIL`, `SES_FROM_NAME`, стандартная цепочка AWS credentials (включая `AWS_PROFILE`) и локальные AWS credential variables из `.env`. Успех означает принятие SES, а не подтверждённую доставку. Требования к verified identity и SES sandbox: [AWS](https://docs.aws.amazon.com/boto3/latest/guide/ses-verify.html), [эксплуатация](../operations.md).

Пробный шаблон английский: имя редактируется в DISPLAY_NAME, сайт в SITE_URL. Дополнительные подстановки: {name}, {account}, {site}. Аккаунт отображается как маскированный адрес получателя. Код остаётся тестовым и не подтверждает аккаунт.

Для сравнения Gmail OTP-карточки отправьте пять вариантов одним запуском:

```powershell
python scripts/send_test_verification_email.py --to recipient@example.com --all-variants
```

Добавьте `--dry-run` для формирования всех пяти без AWS. Обычный запуск без `--all-variants` сохраняет одиночный режим. В темах стоят номера и общий случайный буквенный идентификатор прогона; каждый код уникален внутри набора, случаен и не связан с аккаунтом.

| Номер | Отличие от контрольного варианта |
| --- | --- |
| 1 | Контроль: текущий английский шаблон, text + HTML, quoted-printable |
| 2 | Увеличенный лимит MIME-строк до 998: короткий код не разделяется soft-переносом |
| 3 | Тот же текст; код добавлен в тему |
| 4 | Код перенесён в начало text и HTML |
| 5 | То же HTML-содержимое; без text/plain и multipart-контейнера |

При первой ошибке SES отправка останавливается с количеством уже принятых писем. Повторный запуск создаёт новый набор и может повторно отправить уже принятые варианты. Успех SES не подтверждает доставку.

Сравнивайте наличие карточки отдельно у каждого письма и фиксируйте номер, идентификатор прогона, Gmail web/mobile и время просмотра. Номера в темах сами являются дополнительным различием, коды также различаются; это пробный набор, а не доказательство причинности. Для подтверждения результата нужен повторный прогон. Писем из Codex в этом эксперименте не отправлялось.

В [обсуждении r/GMail](https://www.reddit.com/r/GMail/comments/1wmpenk/how_do_otp_cards_work_how_can_i_send_otps_for_my/) автор сообщает о копировании MIME/HTML и base64 без найденного решения. Участники советуют код в начале тела и минимальный HTML; влияние репутации/внутренних эвристик — предположение, опубликованного гарантированного способа они не приводят. Советы про JSON-LD в той же ветке противоречивы: проверенное письмо Xiaomi такой разметки не содержит. [Google описывает summary cards](https://support.google.com/mail/answer/15195630?hl=en-GB) как формируемые на основании содержимого; страница не публикует алгоритм показа OTP-карточки. Предыдущая гипотеза о переносе quoted-printable не подтверждена: корректный MIME декодируется в цельный код.

Второй набор без тестовых меток в темах:

```powershell
python scripts/send_test_verification_email.py --to recipient@example.com --clean-variants
```

`--clean-variants` и `--all-variants` взаимоисключающие. `--dry-run` совместим с обоими режимами. Новый набор отправляет варианты 6–10:

| Номер в консоли | Содержимое |
| --- | --- |
| 6 | Текущий text + HTML, обычная тема ALXPRGS Account verification |
| 7 | Только две строки текста, без HTML, ссылок и адреса аккаунта; 7bit |
| 8 | Как 7, но код также в теме |
| 9 | HTML-фрагмент по структуре Xiaomi, одна HTML-часть в multipart/mixed |
| 10 | То же HTML-содержимое, без multipart-контейнера |

Редактируемые константы второго набора: CLEAN_SUBJECT, MINIMAL_TEXT и FRAGMENT_HTML. MINIMAL_TEXT для 7bit должен быть ASCII. Шаблон 9 использует только ALXPRGS и наш сайт, без трекера Xiaomi. Номера не попадают в тему или тело. В консоли показываются номер и случайный тестовый код: он не записан в БД и не подтверждает аккаунт. Сохраните соответствие для сравнения; Gmail может объединять одинаковые темы в цепочку. Откройте каждое письмо отдельно, сопоставляя код. Проверьте тот же набор на телефоне; другой собственный Gmail-аккаунт можно использовать отдельным запуском.

Фактический результат первого набора: по пяти скриншотам владельца в Gmail web ни один вариант 1–5 не показал карточку. Мобильный результат и второй набор пока не проверены. Это не устанавливает причину и не доказывает влияние репутации отправителя.

Секция сохраняет прежние инструкции и наблюдения. В DOC-REFRESH-01 письма не отправлялись; алгоритм Gmail и второй набор не проверялись заново.
