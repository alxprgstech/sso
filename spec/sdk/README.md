# Контракт ALXPRGS SSO SDK v1

Нормативный профиль серии **vectors/v1**, поверх обычного OIDC; стороннему RP не обязательно устанавливать SDK. Источник истины о форме серверных claims: `backend/app/core/token_{profiles,claims,audience,dates}.py`. [Формальная схема](../../vectors/v1/claims.schema.json) применима **только к уже проверенным** claims. [Шаблоны векторов](../../vectors/v1/cases.json), [нормализованные ошибки](../../vectors/v1/errors.json), [реальная приёмка и запуск](compatibility.md).

## Границы и модели

- `Configuration`: фиксированный issuer и конкретная audience/client_id; отдельный доверенный transport base. Discovery должен подтвердить идентичность issuer буквально, включая схему и путь. В этом SSO endpoint URL строятся от BASE_URL; issuer и transport не обязаны быть равны. Все шесть endpoint URL одного документа, включая UserInfo, должны иметь одинаковый BASE_URL (issuer либо явно настроенный transport) и канонические пути. При UserInfo 401 оба SDK возвращают invalid_token, при 403 — authorization; временная недоступность не считается недействительным токеном. В строгом профиле HTTPS и обычная проверка сертификатов обязательны; HTTP только явно в local-профиле на loopback. Никаких внешних redirects за метаданными, ключами или токенами. Ограничены размер ответа, кэш discovery/JWKS, timeout и внеочередной refresh; stale допускается лишь в явно ограниченном окне доступности для известного ключа. Недоступность OP не превращается в «успешную» проверку.
- `AuthorizationRequest`: browser URL и одноразовые verifier, state, nonce. Authorization Code + PKCE/S256; RP хранит flow server-side с TTL и привязкой к браузеру, проверяет state, одноразово потребляет callback. SDK проверяет ожидаемый nonce ID-токена; state не заменяет nonce. Для confidential RP client_secret остаётся на сервере. Redirect URI должна точно совпадать с регистрацией.
- `TokenSet`: bearer access token, опциональные ID/refresh, expires_in, scope. Пароли, code, verifier, client_secret, cookie, токены и необработанные ответы не попадают в Debug, исключения и отчёты. Обмен, refresh, revoke и redeem не повторяются автоматически. RP атомарно заменяет старый refresh, удаляет локальную сессию при выходе и защищает мутации от CSRF.
- `UserClaims`: sub (непрозрачная строка), roles, scope, опциональные preferred_username, email/email_verified, amr/acr, security_revision. `IdTokenClaims`: идентификатор пользователя, iss, aud, iat/exp и, при наличии/требовании, azp, nonce, auth_time, assurance. Неизвестные опциональные claims не меняют права. Бизнес-роль, объектное разрешение и достаточность assurance определяет RP.
- `StepUpRequest` и `StepUpProofClaims`: server-to-server confidential create, hosted browser factors и CSRF, одноразовый redeem, проверка подписанного proof и контекста транзакции (subject, action, payload_hash, assurance, nonce), срока и issuer/audience. Проверенный proof не исполняет действие RP. Пароль, second factor и recovery не принимаются RP как замена hosted подтверждения.

## Типы credential и инварианты

| Тип | Что может делать клиент | Что проверяется |
|---|---|---|
| access_token | HTTP Bearer, UserInfo | только RS256 корректного RSA signing key, точные iss/aud, числовые времена, token_use=access_token; aud строго строка, даже массив с одним значением отклоняется; scope — непустой ASCII OAuth scope с одним SP между элементами |
| id_token | подтверждение аутентификации для клиента; logout hint по отдельным правилам OP | token_use=id_token, issuer, подпись, время, audience; при нескольких aud требуется azp конкретного RP; ожидаемый nonce и max_age/auth_time проверяются при заданном flow. ID не является access |
| external_step_up_proof | подтверждение конкретной операции после серверного redeem | только одно aud, точное binding, короткое время, типизированные amr/acr и security_revision |
| mfa_step | только внутренний фактор на сервере | purpose, допустимые methods, security_revision; НЕ bearer/ID/step-up proof, SDK не использует его для RP |
| refresh token, authorization code, transaction handle | непрозрачные одноразовые/отзываемые handles | RP не декодирует, проверка срока/PKCE/ротации/повторного использования выполняется OP |
| браузерная сессия | только для OP, отдельно от RP | SDK не трактует cookie как OAuth token и не выдаёт claims из непроверенного заголовка |

Общие поля: exp > iat, auth_time ≤ iat, nbf/exp/iat проверяются по часам; NumericDate — целое неотрицательное число (boolean не число). Параметр допуска времени не отключает проверку остальных claims. Access/ID amr, если есть, содержит 1–4 различных значения из pwd/otp/hwk/mfa; acr из urn:alxprgs:acr:pwd/mfa. External step-up использует **другое** пространство имён: reauth_basic, reauth_mfa, reauth_strict, reauth_password_mfa. Проверка `kid` — это выбор ключа, не доверие указанному в токене алгоритму.

## Решения по найденным расхождениям

| Расхождение | Решение |
|---|---|
| security_revision в ID | Текущий OP не выпускает его в ID, а общий server profile игнорирует неизвестное расширение; SDK-профиль строже: если расширение есть, допускается только целое неотрицательное число (boolean запрещён). |
| Более мягкая проверка amr/acr в старом Python SDK | Следовать серверному профилю; векторы access.bad_amr / access.bad_acr обязательны. |
| Разная форма aud в access и ID | Access — только строка; ID допускает множество с azp. Позитивные и негативные общие кейсы. |
| Граница сервисной доступности и доверия | Сбой получения известного набора ключей ≠ плохой токен; неизвестный kid после успешного обновления ≠ сбой сети. |
| Нормализация scope на запросе vs в подписанном токене | OP канонизирует на входе; после подписи SDK не «исправляет» невалидную строку. |
| Issuer vs transport/отдельный browser frontend | Конфигурируются независимо и явно; immutable issuer проверяется и при локальной доставке. |
| External step-up vs стандартный ACR | Отдельный тип и bindings, не подмена стандартного ACR. Неподдерживаемые стандартные параметры не рекламируются клиентом как рабочие. |

### Стандарты и продуктовые решения

| Уровень | Источник | Решение профиля |
|---|---|---|
| Требование OpenID Connect | [OIDC Core §3.1.3.7](https://openid.net/specs/openid-connect-core-1_0.html#IDTokenValidation) | Проверки issuer, audience, времени, nonce при его отправке; профиль строго требует azp для нескольких aud. |
| OAuth BCP | [RFC 9700 §§2.1, 4.5, 4.13](https://www.rfc-editor.org/rfc/rfc9700.html) | Code + PKCE S256, точная привязка callback, ротация refresh. Implicit/password grant не добавляются. |
| JWT BCP | [RFC 8725 §§3.1, 3.8, 3.9, 3.12](https://www.rfc-editor.org/rfc/rfc8725.html) | Независимый allowlist алгоритмов, проверка issuer/audience, несовместимые профили для разных целей. |
| Профиль ALXPRGS (не универсальное требование OIDC) | Схема v1 | RS256 only, token_use, single-string aud access, роли, security_revision, assurance, external step-up и точные пути discovery. |
| Рекомендация эксплуатации RP | Контракт v1 | Ограниченный кэш, отказ при сомнительной подписи/форме ключа, controlled retry GET, корректное закрытие HTTP-клиента. |

### Третий язык и SemVer

1. Реализуйте клиент поверх поддерживаемой JOSE-библиотеки, не копируя серверный валидатор и не реализуя криптографию самостоятельно. Экспортируемые API и документированные normalized codes — публичный контракт.
2. Добавление необязательного claim или нового непротиворечивого кейса — совместимое расширение: сохраняйте все старые значения, дайте документацию, добавьте новый вектор и adapter assertions. Расширение закрытого enum требует явно документированной стратегии обработки неизвестного значения; по умолчанию отказ, не доверие. Переименование/удаление публичной ошибки, изменение типа/обязательности claims или результата зафиксированного вектора требует новой major-версии контракта (vectors/v2) и migration note; не переписывайте v1.
3. Реализуйте адаптер формата bundle → JSON `{name: normalized_result}`. Каждый case обязан пройти через реальный публичный API этого языка; нельзя вернуть ожидаемый ответ, прочитанный из входа. Пропущенные, лишние и неверные результаты вызывают failure. Прогоните полную матрицу; ограничения среды фиксируйте отдельно от PASS.
