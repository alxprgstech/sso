# SSO Audit Backlog — этап 2/5 (Issues #47, #52, #53, #54, #61)

Ветка: `new/sso-audit-backlog` от актуального `origin/main` `ad327dfb4fb1519a1e41c4e9dd23bde0b038550e`; предыдущий этап — HEAD `92007ae5381723bf2ec9683c2cd3a296a439a538`; реализация этапа 2 — commit `a3e75b01434c0c88ca3f404c423123d06f44d46c`; накопительный Draft PR — https://github.com/alxprgstech/sso/pull/74.
Этап 2 закрывает пять Issues аудита; накопительный прогресс Draft PR — 10/25. Доказательства этапа 1 сохранены без изменений в родительском каталоге: `../README.md`, `../evidence.md`, `../screenshots/`.

## Матрица приёмки этапа 2

| Issue | Критерий | Статус | Доказательства |
| --- | --- | --- | --- |
| #47 | Для `__Host-` имён `Set-Cookie` удаления содержит `Secure`, `Path=/`, не содержит `Domain`; атрибуты совпадают с установкой | выполнено | единый `backend/app/core/cookies.py`; `tests/test_auth_cookie_clear.py` (HTTPS/development, production, dev HTTP; session и interaction cookie) |
| #47 | Реальная браузерная проверка подтверждает исчезновение cookie после logout и OIDC logout | выполнено | `frontend/e2e/auth-cookie-clear.spec.ts` — Chromium, реальный HTTPS с self-signed сертификатом и dev HTTP, заголовки из реальных helper-функций backend: logout, OIDC logout, interaction cookie и dev `alx_session` исчезают |
| #47 | Dev/HTTP профиль с `alx_session` продолжает работать | выполнено | `test_auth_cookie_clear.py`, `test_auth_cookie_clear_pg.py::test_dev_http_privacy_cancel_clears_dev_cookie_pg`, `auth-cookie-clear.spec.ts` (dev HTTP), `privacy.spec.ts` (реальный backend, отмена удаления), `sso.spec.ts` (реальный backend, logout) |
| #47 | Unit/интеграционный тест атрибутов удаления для всех пяти call site | выполнено | `test_auth_cookie_clear.py`; `tests/integration/test_auth_cookie_clear_pg.py` — реальные endpoints logout, OIDC logout, OIDC interaction, forced change-password, privacy cancel deletion на PostgreSQL |
| #52 | Для каждого purpose пишется соответствующий `event_type` | выполнено | `backend/app/services/mfa_service.py` (`PURPOSE_EVENTS`, `passkey_event_type`); `tests/integration/test_passkey_audit_purpose_pg.py` — authentication, session_elevation, security_reauth, external_step_up, deletion_request, deletion_cancel |
| #52 | `deletion_factor_verified` остаётся только у deletion request/cancel | выполнено | тот же PG-тест: deletion-метка только для двух deletion purpose; неизвестный purpose → нейтральный `passkey_factor_verified` |
| #52 | Есть regression test минимум на три не-deletion purpose | выполнено | PG-тест покрывает четыре не-deletion purpose и проверяет, что `session_mfa_elevated` пишется один раз с `details={"method":"passkey"}` |
| #52 | Успешные и неуспешные проверки WebAuthn различимы без утечки credential-секретов | выполнено | `test_failed_passkey_assertion_emits_no_success_event_pg`; успешные события содержат только allowlisted `details`, без credential id/подписи/challenge |
| #53 | При выключенном Sentry access-лог показывает `/api/v1/auth/login`, а не `unmatched` | выполнено | `backend/app/main.py` — `register_routes(app)` выполняется независимо от `sentry_active()`; `tests/test_access_log_routes.py` |
| #53 | Неизвестный путь по-прежнему `unmatched` | выполнено | `test_access_log_routes.py` — неизвестный путь даёт `unmatched` |
| #53 | Query/заголовки/тела не попадают в лог | выполнено | `test_access_log_routes.py` — canaries query/header/body/referer/UA не попадают в JSON; route всегда шаблон |
| #53 | Telemetry privacy tests не ослаблены | выполнено | `tests/test_sentry.py` и `tests/test_security_context_redaction.py` PASS; `npm run test:telemetry:browser` 9 passed |
| #54 | Инъекция сбоя аудита не оставляет новых refresh-строк и не отзывает старый токен | выполнено | `tests/integration/test_oidc_transaction_atomicity_pg.py` — monkeypatch `AuditService.log_event` → `RuntimeError` на реальном PostgreSQL, rollback проверен по `refresh_tokens` |
| #54 | Повторный refresh со старым токеном после такого сбоя успешен | выполнено | тот же PG-тест: повтор со старым refresh token возвращает 200 и новую пару; старый отзывается только успешной транзакцией |
| #54 | Успешный путь пишет ровно одно событие `token_issued` | выполнено | тот же PG-тест: успешная выдача/ротация добавляет ровно одно событие; replay не добавляет `token_issued` и отзывает семейство с `refresh_token_replay_detected` |
| #54 | Regression test на PostgreSQL | выполнено | `test_oidc_transaction_atomicity_pg.py` (rotate_refresh_token и exchange_code, rollback, retry, replay detection, success) |
| #61 | Чужой/несуществующий session id не создаёт `session_revoked` | выполнено | `tests/integration/test_session_revoke_audit_pg.py` — missing UUID и foreign session: ответ `not_found`, нет `session_revoked`, есть `session_revoke_miss` без ID сессии |
| #61 | Успешный отзыв по-прежнему аудируется | выполнено | PG-тест: DELETE своей сессии создаёт `session_revoked` с `details={"revoked_count":1}`; logout по-прежнему пишет `logout` |
| #61 | `DELETE /sessions` без других сессий не создаёт ложное success-событие | выполнено | PG-тест: при `revoked_count=0` нет `sessions_revoked`, пишется `sessions_revoke_miss`; при наличии другой сессии — `sessions_revoked` с количеством |
| #61 | Есть PostgreSQL regression test | выполнено | `tests/integration/test_session_revoke_audit_pg.py` на реальном PostgreSQL |

## Изменённые области

- Backend: `app/core/cookies.py` (новый), `app/api/{auth,mfa,oidc,privacy,deps}.py`, `app/core/registration_flow.py`, `app/main.py`, `app/services/{auth_service,mfa_service,oidc_service}.py`.
- Tests: `tests/test_auth_cookie_clear.py`, `tests/test_access_log_routes.py`, `tests/integration/test_auth_cookie_clear_pg.py`, `tests/integration/test_passkey_audit_purpose_pg.py`, `tests/integration/test_oidc_transaction_atomicity_pg.py`, `tests/integration/test_session_revoke_audit_pg.py`.
- Frontend/browser: `frontend/e2e/auth-cookie-clear.spec.ts`, `frontend/e2e/{privacy,sso}.spec.ts`; новый spec добавлен в default-off Playwright job `.github/workflows/ci.yml` (workflow не отключал существующие проверки и не обходил ограничения).
- Documentation: `docs/security.md`, `docs/observability.md`, `CHANGELOG.md`, этот каталог и план/статус/журнал.

## Ограничения и следующий шаг

- Hosted CI вручную не запускался; push в открытый Draft PR автоматически запускает `pull_request` workflow (конкретный автоматический run фиксируется в комментарии PR и итоговом отчёте).
- Новый self-contained HTTPS browser-тест проверяет реальное cookie-хранилище Chromium на заголовках, сгенерированных production helper-функциями backend; реальные HTTP endpoints дополнительно проверены PostgreSQL-интеграционными тестами (в том числе по HTTPS-схеме ASGI). Полный production TLS/DNS/edge контур не проверялся.
- Полный `pytest tests/ -m "not postgres"` локально: 782 passed; два изолированных сбоя среды (оставшийся локальный preview-процесс и недоступная default DB для `test_g8_sec_regression.py::test_multiple_client_auth_methods_rejected_400`) повторно пройдены после устранения причины/подачи тестовой БД; они не связаны с изменениями этапа.
- `scripts/check_secret_scan.py --self-test` показывает те же 4 pre-existing кандидата в `.agent-context/audit-state.json` и `.agent-context/manifest.json`; новые файлы этапа находок не добавляют, `.secrets.baseline` не изменялся.
- Этап 3 продолжает оставшиеся Issues накопительного Draft PR; следующий шаг — выбор/подтверждение пяти Issues этапа 3, review этапа 2 и зелёный автоматический hosted CI на новом HEAD.
