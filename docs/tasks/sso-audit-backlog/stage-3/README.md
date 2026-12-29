# SSO Audit Backlog — этап 3/5 (Issues #55, #58, #59, #60, #65)

Ветка `new/sso-audit-backlog` от актуального `origin/main` `ad327dfb4fb1519a1e41c4e9dd23bde0b038550e`; предыдущий этап — HEAD `c0c83bebbfb263b73de1a80ebcf240e2c8856fe4`; реализация этапа 3 — commit `c25a5c5f13d5e496097336828dbae7268a53c9cd` (SSH-подпись 1Password проверена); накопительный Draft PR — https://github.com/alxprgstech/sso/pull/74.
Этап 3 закрывает пять Issues аудита; накопительный прогресс Draft PR — 15/25. Доказательства этапов 1–2 сохранены без изменений: `../README.md`, `../evidence.md`, `../screenshots/`, `../stage-2/`.

## Матрица приёмки этапа 3

| Issue | Критерий | Статус | Доказательства |
| --- | --- | --- | --- |
| #55 | `PATCH /admin/users/{id}` с новым набором ролей возвращает ровно этот набор | выполнено | `backend/app/services/admin_service.py` (`get_user_by_id(refresh=True)`/`populate_existing` после commit); `tests/integration/test_admin_users_roles_pg.py::test_admin_patch_roles_returns_committed_roles_pg` (PATCH `["admin","support"]` → ответ и `user_roles` PostgreSQL совпадают) |
| #55 | `PATCH` без изменения ролей не ломает ответ | выполнено | тот же PG-тест: PATCH `is_active=True` без `roles` и PATCH с тем же набором ролей возвращают фактический набор `{"admin","support"}` |
| #55 | Тест на PostgreSQL сравнивает ответ с `user_roles` в БД | выполнено | тот же тест сравнивает ответ PATCH, последующий `GET` и `SELECT roles JOIN user_roles` |
| #58 | После обычной смены пароля `mfa_verified=false`, `admin_mfa_required=true` для администратора без reload | выполнено | `tests/integration/test_password_change_assurance_pg.py` (реальный PostgreSQL + MFA admin, `/me` после смены пароля); `frontend/src/App.component.test.tsx` новый тест (два `getMe`, alert, badge «пароль», без reload); `frontend/src/features/account/useAccountController.component.test.tsx` |
| #58 | Текущая сессия пользователя остаётся текущей, как обещает сервер | выполнено | PG-тест: `change-password` → `/me` 200, та же `session_purpose="full"`, в БД ровно одна сессия пользователя; `useAccountController` очищает session-read grant (`frontend/src/api/client.ts`) |
| #58 | Следующая admin-операция предлагает подтверждение, а не молча падает | выполнено | PG-тест: следующий `GET /api/v1/admin/users` отклоняется `admin_mfa_required`; `App.component.test.tsx` переходит по ссылке на `AdminMfaPage` и видит форму подтверждения; визуально `screenshots/06-password-change-assurance-reset-desktop-dark.png`, `07-admin-mfa-prompt-mobile-light.png` |
| #58 | Добавлен component test | выполнено | `App.component.test.tsx` и `useAccountController.component.test.tsx` (refresh assurance/message; компоненты проходят в полном наборе 95 component tests) |
| #59 | Для `password+passkey` сначала доступен только пароль; после успеха — Passkey | выполнено | `frontend/src/pages/StepUpPage.tsx` рендерит только `activeMethod`; `StepUpPage.component.test.tsx` (только password → verify → Passkey → verify); визуально `01-stepup-password-only-desktop-light.png`, `02-stepup-passkey-step-desktop-dark.png` |
| #59 | Для `password+totp` аналогично | выполнено | `StepUpPage.component.test.tsx` (password → TOTP code input → verify code); визуально `03-stepup-error-mobile-dark.png`, `04-stepup-totp-step-mobile-dark.png` |
| #59 | Прямой вызов второго фактора по-прежнему отклоняется сервером | выполнено | серверная проверка не менялась: `backend/app/services/step_up_service.py`; `tests/integration/test_external_step_up_pg.py::test_password_and_passkey_strict_flow` подтверждает `409 step_up_factor_order` для раннего Passkey (регрессия выполняется в CI) |
| #59 | Добавлен component test | выполнено | `StepUpPage.component.test.tsx`: password+passkey, password+totp, passkey-only без password, плюс сохранены existing cancel/deny и completion redirect |
| #60 | Для нейтрального 202 UI не заявляет об отправке | выполнено | `frontend/src/pages/RegisterPage.tsx` использует условную формулировку; `RegisterPage.component.test.tsx` (neutral 202, без `Новый код отправлен...`); визуально `08-register-resend-neutral-mobile-light.png` |
| #60 | Для реального resend сообщение остаётся явным | выполнено | та же условная формулировка «Если заявка ещё действительна, на почту отправлен новый код…»; `RegisterPage.component.test.tsx` проверяет явное упоминание нового кода для real response |
| #60 | Тело/статус ответа сервера не позволяют отличить существующую заявку от несуществующей | выполнено | серверный ответ не менялся; добавлен `tests/integration/test_registration_uniform_path_pg.py::test_neutral_resend_response_does_not_distinguish_existing_and_unknown` (сравнение статуса, набора полей, `status`, `message`, `request_details`, окна `expires_at`; без отправки письма) |
| #60 | Есть component test на оба случая | выполнено | `frontend/src/pages/RegisterPage.component.test.tsx` — neutral 202 и real resend |
| #65 | Нет сообщения об отправке при ошибке доставки | выполнено | `backend/app/services/mfa_service.py` пробрасывает `SESEmailDeliveryError` после `email_delivery_failed`; `backend/app/api/mfa.py`: аутентифицированный путь → `503 email_delivery_failed` с безопасным сообщением, публичный путь → нейтральный ответ без claim об отправке; `tests/test_ses_email.py`, `tests/integration/test_email_verification_delivery_pg.py`, `tests/integration/test_email_verification_pg.py`; frontend `useAccountController.component.test.tsx`; визуально `09-email-verification-error-desktop-dark.png`, `10-email-verification-recovered-mobile-light.png` |
| #65 | Аудит согласован | выполнено | `email_verification_requested` пишется только после успешной доставки и в той же транзакции с токеном; при ошибке — только `email_delivery_failed`; новый токен не сохраняется, прежний действующий токен не ротируется; PG-тесты проверяют счётчики событий, отсутствие success-события и валидность прежнего токена после failed resend |
| #65 | Есть regression-тест | выполнено | 4 PostgreSQL/API теста в `test_email_verification_delivery_pg.py` (authenticated 503, failed resend + retry, public failure indistinguishability, public success neutrality); unit `test_ses_email.py`; обновлённые PG-тесты `test_email_verification_pg.py`/`test_features_pg.py`/`test_mfa_features.py`; component-тест `useAccountController.component.test.tsx` |
| #65 | Публичный сценарий не раскрывает существование аккаунта на сбое доставки | выполнено | `_request_unverified_email` возвращает тот же нейтральный 200 для существующего адреса при отказе провайдера, существующего успешного и неизвестного адреса; PG-тесты сравнивают ответы и проверяют, что токен/успешный аудит не создаются при ошибке |

## Изменённые области

- Backend: `app/services/admin_service.py` (refresh committed roles), `app/services/mfa_service.py` (delivery before token commit; failure audit/raise; no false requested event), `app/api/mfa.py` (authenticated 503, public neutral, safe message).
- Tests: `tests/integration/test_admin_users_roles_pg.py`, `test_password_change_assurance_pg.py`, `test_email_verification_delivery_pg.py`, обновлённые `test_registration_uniform_path_pg.py`, `test_email_verification_pg.py`, `test_features_pg.py`, `test_mfa_features.py`, `test_ses_email.py`.
- Frontend: `src/api/client.ts` (публичная очистка session-read grant), `src/features/account/useAccountController.ts` (refresh assurance после смены пароля), `src/pages/StepUpPage.tsx` (последовательный фактор), `src/pages/RegisterPage.tsx` (условное сообщение resend), `src/pages/AdminMfaPage.tsx` (безопасные отступы prompt-страницы), новые/расширенные component tests, `e2e/audit-stage3-visual.spec.ts`; spec добавлен в default-off Playwright job и `scripts/run_e2e_suite.py`.
- Документация: `docs/api.md`, `docs/frontend.md`, `docs/security.md`, `CHANGELOG.md`, `docs/plan.md`, `docs/status.md`, `docs/worklog.md`, `docs/acceptance.md`, этот каталог и `evidence.md`.

## Визуальные доказательства (Chromium, production build, mocked API fixtures)

Все скриншоты получены `frontend/e2e/audit-stage3-visual.spec.ts` (запуск против `vite preview` production build) и визуально проверены по одному; реальные секреты/PII/токены не использовались.

- `screenshots/01-stepup-password-only-desktop-light.png` — Step-up `password+passkey`, desktop 1280×1100, light: виден только парольный шаг и подсказка «Шаг 1 из 2 … далее: Passkey».
- `screenshots/02-stepup-passkey-step-desktop-dark.png` — после подтверждения пароля, desktop dark: доступен только Passkey.
- `screenshots/03-stepup-error-mobile-dark.png` — `password+totp`, mobile 390×1200, dark: ошибка неверного пароля и сохранённая форма для повтора.
- `screenshots/04-stepup-totp-step-mobile-dark.png` — восстановление после верного пароля: шаг 2 из 2, только TOTP-код.
- `screenshots/05-password-change-modal-desktop-light.png` — модальная смена пароля, desktop light.
- `screenshots/06-password-change-assurance-reset-desktop-dark.png` — после смены пароля без reload: `mfa_verified` сброшен, показано предупреждение для администратора и сообщение о сохранении текущей сессии.
- `screenshots/07-admin-mfa-prompt-mobile-light.png` — переход к следующей admin-операции: `AdminMfaPage` предлагает подтвердить второй фактор, mobile light.
- `screenshots/08-register-resend-neutral-mobile-light.png` — resend регистрации на mobile light: условное сообщение «Если заявка ещё действительна…», без ложного безусловного success.
- `screenshots/09-email-verification-error-desktop-dark.png` — ошибка доставки email verification: показана ошибка, success отсутствует.
- `screenshots/10-email-verification-recovered-mobile-light.png` — повтор после ошибки: success только после успешного ответа, mobile light.

## Ограничения и следующий шаг

- Hosted CI вручную не запускался; push в открытый Draft PR автоматически запускает `pull_request` workflow (workflows не отключались; новый spec добавлен в существующий default-off job). Merge, release, deploy и production не выполнялись; Issues не закрывались, Draft не снимался, новый PR не создавался.
- Реальная отправка SES/Resend/SMTP не выполнялась и не требуется для этапа; отказ доставки проверен только синтетическим fake transport/локальными тестовыми данными, реальные адреса/ключи не использовались.
- Пересечения с PR #73: в `StepUpPage.tsx` сохранены строки cancel/redirect, которые меняет PR #73 (наш диф ограничен последовательным факторным рендером); в `admin_service.py` изменения #55 находятся в `get_user_by_id`/`update_user`, не затрагивая новые методы redirect URI из PR #73. Чужие PR #44/#72/#73 и `.secrets.baseline` не изменялись.
- Secret scan: `scripts/check_secret_scan.py --self-test` — синтетический контроль отвергнут; 148 candidates, 4 pre-existing кандидата в `.agent-context/audit-state.json` и `.agent-context/manifest.json`, новых файлов этапа нет.
- `docs/tasks/sso-audit-backlog/stage-2/` и доказательства этапов 1–2 сохранены без изменений; `01-session-503-user-preserved.png`/`02-session-retry-restored.png` восстановлены к HEAD после локального перезапуска E2E.
- Следующий шаг — этап 4/5: оставшиеся пять Issues накопительного Draft PR, review этапа 3 и проверка автоматического hosted CI на финальном HEAD.
