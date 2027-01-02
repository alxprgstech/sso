# ALXPRGS Single Sign-On (SSO)

Актуализация: 26.10.2026. [Полный реестр и навигация](docs/index.md), [конфигурация](docs/configuration.md), [тестовый стенд](docs/testing/README.md), [повторная проверка исправлений безопасности](docs/acceptance.md). Сверка исходников не заменяет runtime-приёмку.

Закрытая программная система единого входа (Single Sign-On) и централизованной идентификации для экосистемы `alxprgs.tech`.

- **Целевой домен**: `alxprgs.tech`
- **Идентификатор поставщика (Issuer)**: `https://auth.alxprgs.tech`
- **Версия продукта**: `0.3.0` (SemVer, единый источник истины — `VERSION`)
- **Статус**: реализация 0.3.0 доступна; общая production-приёмка не закрыта. [Текущий статус](docs/status.md), [историческая приёмка](docs/acceptance.md).

Текущий кандидат следующего цикла: закреплённый подписанный CTL 1.4.7 и изолированный Settings probe; смена временного пароля без третьего ручного ввода; репозиторный профиль Markdown для ALX-3. [Матрица проверки](docs/tasks/sso-ctl-ux-markdown-acceptance.md), [подготовка маршрутов Nginx](deploy/alx3/README.md). Установка и эксплуатационная приёмка отдельно.

---

## 1. Быстрый запуск (Быстрый старт)

Для запуска ALXPRGS SSO на рабочей станции требуются **Git**, установленный **Docker** с поддержкой **Compose** и штатная командная оболочка (PowerShell на Windows, Bash на Linux/macOS). Установка Python или Node.js на хост не требуется (SETUP-01).

### 1.1. Запуск одной командой

**Windows (PowerShell):**
```powershell
.\start.ps1
```

**Linux / macOS (Bash):**
```bash
chmod +x start.sh
./start.sh
```

### 1.2. Что выполняет мастер запуска

1. **Проверка окружения**: проверяет наличие `docker` в PATH, доступность демона Docker и доступность порта `127.0.0.1:3000` (TEST-SETUP-04).
2. **Безопасная конфигурация**: автоматически генерирует локальный файл `.env` с уникальными криптостойкими ключами (`SESSION_SECRET_KEY`, `TOTP_ENCRYPTION_KEY`, пароль БД) без перезаписи уже существующего файла (SETUP-04).
   Windows-скрипт явно передаёт Compose пути к `.env` и `docker-compose.yml` рядом со скриптом через `--env-file`/`-f`; автоматический поиск конфигурации не используется.
   Windows-скрипт записывает файл в UTF-8 без BOM. Три независимых пароля: `POSTGRES_PASSWORD` для bootstrap-владельца БД, `SSO_MIGRATOR_PASSWORD` для одноразового migration job и `SSO_RUNTIME_PASSWORD` для ограниченной роли приложения. `DATABASE_URL`/`DATABASE_URL_SYNC` приложения используют `sso_runtime`; Compose задаёт мигратору отдельный DSN. Обновление существующей БД требует [передачи владения схемой](docs/operations.md#раздельные-роли-бд-и-обновление-существующего-volume), без сброса данных.
3. **Запуск сервисов**: поднимает изолированный контур Docker Compose (база данных PostgreSQL 16, бэкенд FastAPI, фронтенд Nginx + React).
4. **Проверка готовности**: ожидает успешного прохождения liveness healthcheck (`/health/live`) с контролем таймаута (до 60 секунд).
5. **Интерактивный мастер первого администратора (SETUP-03..SETUP-07)** запускается только после успешного старта контейнеров и проверки готовности. Если Compose сообщает, что backend `unhealthy`, скрипт остановится до запросов логина, email и пароля:
   - Запрашивает логин администратора (по умолчанию: `admin`);
   - Запрашивает контактный email (по умолчанию: `admin@alxprgs.tech`);
   - Запрашивает пароль администратора со **скрытым вводом в терминале** (`getpass`) и обязательным подтверждением (15–128 символов, локальный blocklist);
   - Предлагает выбрать режим самостоятельной регистрации обычных пользователей:
     - `[1] closed` (закрытый режим, рекомендуется по умолчанию);
     - `[2] open` (открытый режим со свободной регистрацией).
6. **Готовность**: выводит ссылки на интерфейс и открывает браузер.

Адреса сервисов:
- Пользовательский интерфейс и шлюз: `http://localhost:3000` (привязка строго к `127.0.0.1:3000`, SETUP-08);
- Панель администратора: `http://localhost:3000/admin`;
- База данных PostgreSQL: порт 5432 **не публикуется наружу** для защиты корпоративных данных (SETUP-08).

Если прежний запуск создал некорректный `.env` и остановился **до первого запуска контейнеров**, удалите только этот файл и повторите мастер: он создаст новые секреты. Если PostgreSQL уже запускался с этим файлом, сначала сохраните данные и согласуйте пароль БД и ключи; простая замена `.env` может лишить доступа к существующей базе и сессиям. Содержимое `.env` не отправляйте в чат и не коммитьте.

Если в логах БД есть `Database directory appears to contain a database; Skipping initialization` и `password authentication failed for user "sso_user"`, сохранённый том PostgreSQL использует другой пароль, чем текущий `.env`. До исправления подключения мастер администратора не запустится. Если данные нужны, восстановите прежние реквизиты БД вместо сброса. Для **полного удаления локальных данных приложения** на Windows выполните из PowerShell:

```powershell
.\reset-local.ps1
.\start.ps1
```

Если старый `.env` не содержит `SSO_RUNTIME_PASSWORD`/`SSO_MIGRATOR_PASSWORD`, мастер остановится с инструкцией обновления: простого добавления паролей недостаточно для существующей БД. Для сохранения данных выполните [передачу владения и создание ролей](docs/operations.md#раздельные-роли-бд-и-обновление-существующего-volume). Если нужна чистая установка, используйте сброс ниже. Сброс работает и со старым `.env`: временные значения используются только для разбора Compose при проверке и остановке, не записываются в `.env`, не запускают сервисы и не меняют пароли БД.

`reset-local.ps1` требует вручную ввести `УДАЛИТЬ SSO`. Он остановит контейнеры проекта `sso`, удалит его том `sso_sso_db_data` вместе со всеми пользователями, сессиями и настройками в БД, затем удалит локальный `.env`. Образы Docker и резервные копии вне проекта остаются. Скрипт работает с текущим Docker context, имя которого показывает перед подтверждением. После сброса `start.ps1` создаст новую БД и новые секреты; только при успешном запуске он запросит данные первого администратора. Не запускайте сброс, если данные требуется сохранить.

### 1.3. Повторный запуск и идемпотентность (SETUP-05, SETUP-06)

Повторное выполнение `.\start.ps1` или `./start.sh`:
- Не перезаписывает существующий `.env` и секреты;
- Не сбрасывает базу данных и созданных пользователей;
- Не запрашивает повторный ввод пароля администратора и завершается со статусом 0;
- При наличии существующего обычного пользователя мастер отказывает в автоматическом повышении прав (SETUP-06).

Резервная команда ручного запуска мастера внутри контейнера:
```bash
docker compose exec -it backend python -m app.cli.bootstrap_admin
```

---

## 2. Архитектура и функциональные возможности

### 2.1. Регистрация и управление режимом (REG-01..REG-09)
- **Открытый режим (`open`)**: на странице входа отображается ссылка на форму регистрации (`RegisterPage.tsx`). После ввода данных создаётся заявка, письмо содержит шестизначный код и одноразовую ссылку. Учётная запись с ролью `user` появляется только после подтверждения email.
- **Закрытый режим (`closed`)**: по умолчанию при первой установке и обновлении существующих инстансов. API блокирует самостоятельную регистрацию (HTTP 403), интерфейс скрывает ссылку на регистрацию.
- **Управление из панели администратора**: администратор может переключать режим в реальном времени в разделе «Конфигурация» (`/admin/system`) с обязательным одноразовым подтверждением текущего пароля и второго фактора (action-bound re-auth proof, REG-02; пароль вводится один раз). Изменение немедленно вступает в силу для всех процессов без перезапуска.
- **Безопасность регистрации**: защита от перечисления при коллизиях (нейтральный HTTP 202), строгая запрещающая схема (`extra="forbid"`), межпроцессные квоты в PostgreSQL privacy_rate_windows; cookie-auth mutations дополнительно требуют Origin/CSRF.

### 2.2. Сервер аутентификации и OIDC Provider (`backend/`)
- FastAPI + PostgreSQL 16 + SQLAlchemy 2.0 (драйвер `psycopg`);
- Хеширование паролей Argon2id (RFC 9106);
- OpenID Connect Core 1.0 Provider:
  - Discovery (`/.well-known/openid-configuration`), JWKS (`/.well-known/jwks.json`);
  - Authorization Code Grant с обязательным PKCE S256 (RFC 7636);
  - Выпуск RS256 JWT Access Token (5 мин) и ID Token;
  - Ротация Refresh Token с детектированием Replay (Token Family Replay Detection, SSO-05);
  - Эндпоинт UserInfo (принимает только Bearer Access Token);
  - Отзыв токенов (RFC 7009) и RP-initiated Logout;
- Защита от перечисления пользователей при входе;
- Серверный RBAC с разграничением прав суперпользователя и защитой последнего администратора (USR-08).

### 2.3. Пользовательский веб-интерфейс (`frontend/`)
- React 18, TypeScript, Vite, Tailwind CSS;
- Страница входа с адаптивной поддержкой OIDC-параметра `return_to`;
- Страница самостоятельной регистрации (`RegisterPage.tsx`);
- Личный кабинет: профиль, смена пароля, мониторинг и мгновенный отзыв активных сессий;
- Панель администратора: управление пользователями, регистрация OIDC-клиентов с однократным показом секрета (USR-09), журнал аудита в реальном времени, управление режимом регистрации.

### 2.4. SDK `alxprgs-sso` для Python и Rust
- Полная изоляция от внутренних модулей сервера ([правила архитектуры и SDK](docs/agent-policies.md#1-архитектура-и-качество-кода));
- Async-first Python SDK (`packages/python-sdk/`) и Rust SDK (`packages/rust-sdk/`, MSRV 1.100.0); строгий RS256/JWKS, конечный кэш, discovery, PKCE/state/nonce, step-up; общий [контракт](spec/sdk/README.md) и [проверки совместимости](spec/sdk/compatibility.md);
- Интеграция с FastAPI (`SSOFastAPISecurity`, зависимости `get_current_user`, `require_role`);
- Два демонстрационных клиента в `examples/client1` и `examples/client2`, демонстрирующих бесшовный SSO.

---

## 3. MFA по умолчанию, обязательная MFA администратора и флаги

По решению владельца TOTP, Passkey и Recovery codes **доступны по умолчанию** при обычной установке и production-развёртывании. Переменные окружения для этого не обязательны: отсутствие ключей сохраняет `true`. Подтверждение email при самостоятельной регистрации обязательно и флагом не отключается:

```env
FEATURE_TOTP_ENABLED=true
FEATURE_PASSKEY_ENABLED=true
FEATURE_RECOVERY_CODES_ENABLED=true
REQUIRE_ADMIN_MFA=true
FEATURE_EMAIL_VERIFICATION_ENABLED=true
FEATURE_EXTERNAL_STEP_UP_ENABLED=false
REQUIRE_VERIFIED_EMAIL=false
```

- Доступность MFA не означает её обязательность для обычного пользователя: без подключённого фактора разрешён обычный парольный вход. После подключения TOTP или Passkey штатный вход требует подтверждённый фактор.
- Администратор (`is_superuser` или роль `admin`) без подтверждённого второго фактора получает только ограниченную onboarding-сессию: парольный вход, настройка TOTP/Passkey, выход и восстановление. Административные API и OIDC-роль `admin` недоступны, пока сервер не зафиксирует MFA-подтверждение именно этой сессии.
- Подтверждение MFA хранится сервером в `Session.mfa_verified`/`mfa_method`/`amr`. `auth_time`, cookie или поле клиента не являются доказательством MFA.
- Recovery codes выпускаются после подключения TOTP **или** Passkey, требуют fresh reauthentication, показываются один раз, хранятся только как необратимые хеши и погашаются атомарно. Recovery code не удовлетворяет политику, требующую phishing-resistant Passkey.
- Явный `false` — аварийное отключение для диагностики, а не способ обойти защиту. Аккаунт с уже настроенным фактором не понижается до пароля. Если отключены и TOTP, и Passkey, `REQUIRE_ADMIN_MFA=false` нужно задать явно и задокументировать.
- При выключенных MFA-флагах соответствующие эндпоинты возвращают HTTP 404 (`feature_disabled`); explicit-disabled профиль сохраняется для проверки fail-closed.
- Обязательное подтверждение email при самостоятельной регистрации работает независимо от MFA-флагов.
- `REQUIRE_VERIFIED_EMAIL=true` дополнительно блокирует вход ранее созданных или созданных администратором пользователей с неподтверждённым адресом.
- `FEATURE_EXTERNAL_STEP_UP_ENABLED=false` оставляет cross-application step-up выключенным. Включение MFA не включает step-up и не разрешает его новым клиентам: каждый доверенный confidential-клиент требует отдельной per-client policy (assurance levels/actions/TTL). Recovery code в step-up не участвует. Подробности — [API](docs/api.md), [ADR0032](docs/adr/0032-default-on-mfa-and-admin-policy.md), [ADR0031](docs/adr/0031-external-transaction-step-up.md).

### Отправка писем подтверждения

При открытой регистрации нужен работающий почтовый транспорт: `EMAIL_PROVIDER=smtp` по умолчанию с параметрами `SMTP_*`. Для SES API v2 задайте в локальной конфигурации `EMAIL_PROVIDER=ses`, `SES_REGION=us-east-1`, `SES_FROM_EMAIL=sso@alxprgs.tech` и `SES_FROM_NAME=ALXPRGS`; при необходимости измените последние три значения. Пароль и AWS credentials не сохраняйте в репозитории. SES использует стандартную цепочку AWS credentials и IAM role. SMTP и SES отправляют `text/plain`, `text/x-amp-html`, `text/html`; обычные текст и HTML работают независимо от поддержки AMP. Код и ссылка действуют 10 минут. Ссылка погашается только по нажатию пользователя.

`POST /api/v1/auth/register` теперь отвечает HTTP 202 с `challenge_id`, `expires_at`, `request_details` вместо HTTP 201 с `user_id`. Завершите заявку вызовом `/api/v1/auth/register/confirm-code` (`challenge_id`, `code`) либо `/api/v1/auth/register/confirm-link` (`token`). `/api/v1/auth/register/resend` принимает `challenge_id` и выпускает новые код и ссылку; прежние перестают действовать. Клиентам API нужно обновить обработку ответа регистрации. После подтверждения пользователь входит обычным способом.

AWS credentials не записываются в репозиторий или настройки приложения: локально boto3 использует стандартные AWS profile/environment providers, в AWS — IAM role. Для локального Compose стандартные AWS credential variables можно задать в игнорируемом Git файле `.env`; после этого пересоздайте backend-контейнер. Роли требуется `ses:SendEmail` для проверенной identity `alxprgs.tech` в `us-east-1`; custom MAIL FROM `bounce.alxprgs.tech` выбирается настройкой identity в SES. Пока аккаунт в SES sandbox, произвольные получатели недоступны. Успех API означает принятие письма SES, но не подтверждённую доставку. Порядок настройки и диагностики: [эксплуатация](docs/operations.md).

Для локальной проверки MFA ничего дополнительно включать не нужно: `.env.example`, `start.sh`/`start.ps1` и Compose поставляют `true`. Скрипты первого запуска создают `WEBAUTHN_RP_ID=localhost` и `WEBAUTHN_ORIGIN=http://localhost:3000`; в ранее созданном `.env` с явными `false` измените значения вручную или используйте `deploy/ec2/ssoctl.py enable-mfa` на EC2. Открывайте интерфейс именно по `http://localhost:3000` (не через `127.0.0.1` или другой порт). После изменения конфигурации пересоздайте backend командой `docker compose up -d --force-recreate backend` и обновите страницу браузера; фактические флаги проверяйте через `/api/v1/auth/capabilities`. Резервные коды доступны после подключения TOTP **или** Passkey. Production требует отдельного HTTPS origin и RP ID.

При первом входе администратора без MFA интерфейс `/admin` показывает защищённый onboarding: Passkey или TOTP, затем подтверждение фактора в новой сессии. Обычный пользователь может подключить фактор добровольно в `/account/security`; принудительная MFA для него не включается.

При подключении TOTP кабинет показывает QR-код из серверного `otpauth_url` с названием ALXPRGS SSO и адресом учётной записи. Секрет можно ввести вручную или скопировать кнопкой. QR и секрет показываются только на шаге подключения до подтверждения одноразовым кодом.

---

## 4. Тестирование и верификация

### 4.1. Автоматизированные тесты pytest

Реальная доставка SES → testmail.app запускается отдельно: [настройка и email integration/E2E](docs/testing/email.md). Обычный pytest не отправляет внешние письма. Main/manual-main CI пропускает внешний job, если отсутствует `AWS_ACCESS_KEY_ID` или `AWS_SECRET_ACCESS_KEY`; причина видна в summary. При наличии ключей ошибки preflight/SES/тестов остаются failed. Release с `run_email_tests=true` требует credentials и SES production access. Пропуск не подтверждает реальную доставку.

```bash
# Только на выделенном PostgreSQL после установки зафиксированных зависимостей,
# миграций, явной настройки TEST_DATABASE_URL и отдельного создания маркера
# по docs/operations.md; fixture не создаёт маркер за вас:
python -m pytest tests/ -v
```

Тестовый комплект покрывает:
- OIDC Protocol: PKCE S256, Authorization Code, Token, UserInfo, Refresh Token Replay Detection;
- Регистрация и управление режимом (`tests/test_registration.py`): открытый/закрытый режим, коллизии, запрет повышения прав, rate limiting, изоляция email;
- Мастер первого запуска (`tests/test_bootstrap_admin.py`): первичная инициализация, идемпотентность, отказ в повышении прав обычного пользователя, валидация TTY;
- MFA-профили (`tests/test_mfa_features.py`, `tests/integration/test_features_pg.py`): default-on, explicit-disabled, admin-enforced и recovery;
- Административный API и RBAC (`tests/test_admin_api.py`);
- Python SDK unit (`tests/test_python_sdk.py`, `tests/test_sso_cross_clients.py`); реальный двухклиентский SSO проверяется отдельно в Playwright;
- Cross-application step-up (`tests/integration/test_external_step_up_pg.py`, `tests/test_step_up_policy.py`, `packages/python-sdk/tests/test_step_up_sdk.py`): password/TOTP/Passkey, strict, replay, cross-client, session/revision/expiry и concurrent redemption;
- Негативные сценарии безопасности и гонки (`tests/test_security_and_negative_scenarios.py`).

### 4.2. Проверка фронтенда

```bash
cd frontend
npm ci
npm run lint
npm run typecheck
npm run typecheck:tests
npm test
npm run test:components
npm run build
npm audit --audit-level=high
```

---

## 5. Документация и стандарты ЕСПД

Полный комплект проектной и эксплуатационной документации по стандартам ГОСТ серии 19 (ЕСПД) представлен в каталоге `docs/`:

- `docs/01-technical-specification.md`: Техническое задание (ГОСТ 19.201-78);
- `docs/02-program-description.md`: Описание программы (ГОСТ 19.402-78);
- `docs/03-test-procedure.md`: Программа и методика испытаний (ГОСТ 19.301-79);
- `docs/04-operator-guide.md`: Руководство оператора (ГОСТ 19.505-79);
- `docs/05-system-programmer-guide.md`: Руководство системного программиста (ГОСТ 19.503-79);
- `docs/06-programmer-guide.md`: Руководство программиста (ГОСТ 19.504-79);
- `docs/api.md`: Спецификация API (OIDC, Auth, Registration, Admin);
- `docs/sdk.md`: Документация SDK `alxprgs-sso` для Python и Rust;
- `docs/operations.md`: Руководство по эксплуатации (backup, restore, key rotation);
- `docs/acceptance.md`: Сводный реестр актов приёмки продукта.

Пробное письмо SES и экспериментальные варианты: [email-тестирование](docs/testing/email.md#редактируемое-пробное-письмо-ses).

## Наблюдаемость Sentry

Backend/frontend errors и static tracing реализованы с default-off flags и нулевыми rates. Конфигурация браузера приходит из публичного database-free `/api/v1/auth/telemetry-config` с bootstrap timeout 300 ms. Production Replay выключен кодом; staging использует отдельный локальный worker после privacy-приёмки. Release identity общая VERSION/full SHA; private source maps не входят в deploy artifacts. Настройка, отключение, проверки, live-блокеры: [docs/observability.md](docs/observability.md), [ADR-0010](docs/adr/0010-sentry-observability.md).

Для ручной source-сборки Compose сначала задайте `ALX_BUILD_SHA` полным проверенным SHA (`$env:ALX_BUILD_SHA = git rev-parse HEAD` в PowerShell, `export ALX_BUILD_SHA=$(git rev-parse HEAD)` в Bash). Start scripts выполняют это сами; требуется Git. Для frontend release artifact используйте `frontend/Dockerfile.release`, без повторной компиляции. Это не запускает deployment.

Локальные source-сборки используют BuildKit: зависимости устанавливаются до передачи
commit SHA, поэтому новый коммит не сбрасывает кэш pip/npm. Builder backend использует
только `requirements-build-lock.txt`; runtime — `requirements-runtime-lock.txt`.
После установки полного `requirements-lock.txt` обновляйте build lock командой
`python scripts/build_lock.py`, проверяйте `python scripts/build_lock.py --check`.
Кэши загрузок pip/npm хранятся в BuildKit cache mounts вне итоговых образов;
они ускоряют повторную установку при изменении lock-файлов. Для обычного запуска
сохраняйте build cache: `--no-cache` и очистка builder отменяют часть ускорения.
Первая сборка всё ещё зависит от сети. Методика и фактические результаты:
[проверка ускорения сборки](https://github.com/alxprgstech/sso/blob/3603d5721938f594d7892c8c33ba33912906bcb4/docs/acceptance-build-perf.md).

## Конфиденциальность и удаление

Публичные проектные документы доступны на `/privacy`, `/terms`, `/cookies`, `/data-consent`. Регистрация требует отдельных условий и согласия; существующие пользователи принимают актуальные версии после входа. Браузерная диагностика выключена до opt-in, Replay требует отдельного staging-разрешения. Отказ не мешает входу.

Удаление — через 14 дней, с отменой до назначенного срока и новой обычной заявкой через 7 дней после отмены. На время ожидания доступ ограничен управлением удалением. Audit 90 дней, backup/журнал 30 дней; восстановление требует свежего журнала удалений. Перед запуском выполните `alembic upgrade head` (текущий head — `0017_canonical_email_uniqueness`, источник истины — `database_policy.SCHEMA_REVISION`) выделенной миграционной ролью. [Правила и ограничения](docs/privacy.md), [API](docs/api.md), [эксплуатация](docs/operations.md). Реквизиты оператора и production-инфраструктура требуют подтверждения; проектные тексты не заявляют юридическое соответствие.


## Оформление web-интерфейса

Frontend использует React Router7, Tailwind4 и семантические ALXPRGS tokens, локальные Geist/Geist Mono, Lucide и Motion. Source-owned компоненты используют Radix для dialog/menu/tooltip; reduced motion отключает повторяющуюся визуализацию и перемещения. Dark — исходная тема SSO; явно выбранная системная тема остаётся доступной.

На всех страницах SSO, включая вход, регистрацию, документы, удаление, личный кабинет и администрирование, доступен выбор «Как в системе / Светлая / Тёмная». Оба demo поддерживают тот же выбор. Настройка сохраняется только в браузере без идентификатора пользователя; между разными адресами сайтов она независима. Cookies закреплены у нижней границы, содержимое прокручивается в свободной области над баннером. [Решение](docs/adr/0012-web-theme-and-cookie-layout.md), [проверки](docs/acceptance.md).

Личный кабинет: `/` (профиль), `/account/security`, `/account/sessions`, `/account/privacy`; управление удалением — `/account-deletion`. Администратор: `/admin`, `/admin/users`, `/admin/applications`, `/admin/sessions`, `/admin/audit`, `/admin/system`. Ctrl/Cmd+K открывает команды навигации/темы в авторизованном приложении. Доступ и приоритет password-change/legal/deletion определяет серверное состояние. [Архитектура и проверки frontend](docs/frontend.md), [отчёт миграции](https://github.com/alxprgstech/sso/blob/3603d5721938f594d7892c8c33ba33912906bcb4/FRONTEND_REDESIGN_IMPLEMENTATION_REPORT.md). Официальный artwork локально включён из ALXPRGS assets; исторические brand/browser проверки сохранены для прежней ревизии; подробности — в отчёте миграции.

### Отправка через native Resend

Доступны три транспорта: SMTP (default), Amazon SES и Resend. Выберите `EMAIL_PROVIDER=resend`, задайте `RESEND_API_KEY` в защищённом окружении процесса и `SMTP_FROM_EMAIL` на проверенном в Resend домене. Имя отправителя — `ALXPRGS`. `SMTP_HOST`, SMTP credentials и AWS credentials Resend не использует; прежние настройки обоих транспортов сохраняются. Единственная новая настройка — `RESEND_API_KEY=` в `.env.example`; реальный ключ не помещайте в Git, VITE-переменные, сообщения или diagnostics. Compose передаёт его backend runtime; после изменения окружения пересоздайте backend. Вывод Compose config/inspect может содержать секреты.

Клиент обращается к native HTTPS API через уже установленный async HTTPX: проверка сертификатов, network timeout 5 секунд, без redirects, автоматического retry и fallback. При выбранном Resend пустой/некорректный ключ или sender отвергается при загрузке Settings. Отправляются исходные text и HTML общего шаблона, включая код, ссылку и Schema.org; опубликованный Resend API не имеет AMP/raw MIME поля, поэтому AMP доступен по прежним SES/SMTP путям. Provider ID означает принятие запроса, не доставку. Текущий проект не обрабатывает bounce/complaint/webhooks.

Локальная разработка по умолчанию остаётся SMTP; обычные Resend tests работают с fake HTTP и синтетическими ключами, без внешних писем. Перед реальным использованием владелец проверяет домен/его DNS и права sending key в Resend, HTTPS-доступ к `api.resend.com`, а также оставляет open/click tracking выключенным для authentication писем. Реальная отправка и DNS не выполнялись в этой задаче. [Официальная настройка доменов](https://resend.com/docs/dashboard/domains/introduction), [ADR](docs/adr/0020-resend-email-provider.md), [результаты проверок](https://github.com/alxprgstech/sso/blob/3603d5721938f594d7892c8c33ba33912906bcb4/docs/acceptance-resend.md).

## Cross-application step-up (0.3.0)

*Историческое описание релиза 0.3.0; актуальная установка всегда выполняет `alembic upgrade head`.*

Доверенное внешнее приложение может запросить hosted подтверждение одной конкретной операции. RP backend создаёт challenge через confidential client authentication, браузер проходит password/TOTP/Passkey на стороне SSO, после чего backend погашает одноразовый code с PKCE и получает короткоживущий `external_step_up_proof` JWT. Proof привязан к client/subject/action/payload/redirect/session/security revision и не является Access/ID Token. Существующий OIDC login и внутренний `X-Reauthentication` не изменены; feature и per-client policy выключены по умолчанию. Историческая миграция 0.3.0 — `0015_external_step_up` (текущий head — `0017_canonical_email_uniqueness`). SDK 0.3.0 добавляет `create_step_up_request`, `build_step_up_url`, `consume_step_up_proof`; пример RP — [examples/step_up_rp.py](examples/step_up_rp.py). Порядок активации — [migration](docs/migration.md#0015_external_step_up--external-stepup-01).

## Исправления безопасности в Unreleased

Gmail action требует секрет письма и Google bearer; Passkey lookup использует canonical ID. Просмотр сессий требует password/MFA подтверждение на пять минут; read grant сохраняется в tab-scoped `sessionStorage` и переживает reload, mutation-proof всегда одноразовый и не кэшируется. Отзыв — отдельный одноразовый proof; обычный logout доступен как прежде.

Аудит 26.10.2026: повторно использованный TOTP-шаг возвращает `401 totp_code_reused` с `Retry-After` и не расходует failed-attempt budget (код по-прежнему нельзя принять дважды); reauth-диалог ставит конкурентные операции в очередь; смена режима регистрации подтверждается один раз (пароль + второй фактор), без повторного ввода пароля в форме; admin RBAC проверяется до reauth-челленджа. Зависимости и frontend image обновлены (pip-audit/npm audit/Trivy чисты). Историческое примечание аудита: на дату 26.10.2026 требовались миграции до `0015_external_step_up`; в текущей схеме основной командой остаётся `alembic upgrade head`, head — `0017_canonical_email_uniqueness`. Отчёты — [docs/audit](docs/audit/2026-10-26-full-audit-summary.md), решение — [ADR-0034](docs/adr/0034-reauthentication-ux-and-session-read-grant.md).

Установка выбранных Python dependencies: `python -m pip install --require-hashes -r requirements-lock-hashed.txt`; затем локальный backend/SDK отдельно с `--no-deps --no-build-isolation`. Docker использует соответствующие build/runtime hashed companions. Проверка согласованности: `python scripts/hashed_locks.py`.

SDK по умолчанию требует HTTPS и certificate verification. Для demo HTTP loopback явно выберите `SSO_TRANSPORT_PROFILE=local`, для server callback policy — `REDIRECT_TRANSPORT_PROFILE=local`; production HTTP запрещён. TOTP/Passkey/Recovery доступны по умолчанию; подтверждение самостоятельной регистрации обязательно. Детали: [API](docs/api.md), [миграция](docs/migration.md), [SDK](docs/sdk.md), [эксплуатация](docs/operations.md), [релизы](docs/releases.md).

Подтверждение самостоятельной регистрации (SSO-SEC-0005) требует исходный browser: HttpOnly cookie связывает email proof с заявкой. При потере cookie/legacy pending начните заново. Gmail shortcut открывает verification page (ViewAction), затем требуется явное подтверждение в исходном browser. [Миграция0014](docs/migration.md), [ADR0026](docs/adr/0026-registration-browser-binding.md).

## Развёртывание на EC2

[Установка Ubuntu 26.04, nginx/Let’s Encrypt и автоматическое обновление main после CI](docs/ec2-deployment.md). Конфигурация подготовлена для выделенного EC2; публичная приёмка выполняется владельцем. Release publication для обновления не требуется.

Публичные правовые документы доступны также как UTF-8 Markdown, например `/privacy?ai_mode=1`. Только четыре публичных страницы поддерживают этот режим; вход, OAuth/OIDC, API и личный кабинет не меняются. См. [HTTP-контракт](docs/api.md#публичные-документы-html-и-markdown).
