# Test-only edge защиты новой функции заявок

Этот каталог содержит **только validate-only шаблоны** для отдельного test-контура:

- `test-apigw-openapi.json` — OpenAPI 3.0, Cloud Functions payload 2.0, POST/OPTIONS,
  request validators и приватный вызов функции через service account;
- `test-sws-arl-policy.json` — нормализованное описание SWS/ARL: global и per-IP
  ограничения POST с блокировкой 429;
- `../../scripts/ci/security/validate_edge_config.py` — offline-проверка шаблонов;
- `../../scripts/ci/security/test_validate_edge_config.py` — negative/positive tests.

Файл политики ARL **не является** SWS API payload или Terraform manifest. Это точная
инструкция для ручной настройки в консоли. Оба JSON намеренно непригодны для прямого
развёртывания: ID ресурсов заменены обязательными placeholders. Не заменяйте их в
репозитории — offline-проверка отклонит такой файл.

Production, frontend, текущие `function/`, `tests/` и `deploy/test-release.json`
этим пакетом не изменяются. Workflows запускают только описанные offline-проверки.

## 1. Offline-проверки

Из каталога `site`:

```bash
python scripts/ci/security/validate_edge_config.py --root . --validate-only
python -m unittest discover -s scripts/ci/security -p "test_*.py" -v
```

Проверки используют только Python stdlib. Они не импортируют облачные SDK, не читают
credentials, не выполняют DNS/HTTP/API-запросы и ничего не развёртывают.

Валидатор специально отклоняет:

- `environment`, отличное от `test`, и `deployment_allowed=true`;
- реальные Function/API Gateway/production endpoints и замену обязательных placeholders;
- `x-yc-apigateway-rate-limit`, `x-yc-apigateway-rate-limits` и legacy `rateLimit(s)`;
- payload, отличный от 2.0, или отсутствие `service_account_id`;
- источник IP, отличный от `requestContext.http.sourceIp`;
- методы, кроме POST/OPTIONS, и media types, кроме `application/json` для POST;
- ARL CAPTCHA, dry-run как конечное состояние и действия, отличные от block 429.

## 2. Обязательное условие совместимости функции с payload 2.0

В payload 2.0 доверенные поля находятся здесь:

```text
requestContext.http.method
requestContext.http.sourceIp
requestContext.requestId
headers
body
isBase64Encoded
```

IP приложение должно брать **только** из `requestContext.http.sourceIp`. Заголовки
`X-Forwarded-For`, `X-Real-IP` и другие клиентские IP-заголовки не являются доверенным
источником для rate limit или CAPTCHA.

Текущий `function/validation.py` уже читает метод из `requestContext.http.method`
(payload 2.0), сохраняя fallback на `event.httpMethod` для payload 1.0. Дополнительная
доработка чтения метода не требуется. Спецификация описывает application preflight 204,
как в текущем `Application.handle`.

OpenAPI validation выполняется до функции и может вернуть собственный 4xx вместо
application 400/422. Поэтому старый direct-Function smoke нельзя без пересмотра переносить
на новый edge endpoint. Ограничение тела 32 KiB остаётся в приложении: OpenAPI validator
не заменяет его.

## 3. Ручные настройки IAM и приватной функции — только test

Выполнять позже вручную в выделенном test folder; этими файлами ресурсы не создаются.

1. Создать **новую** test Function и отдельные service accounts:
   - `promakers-test-leads-runtime` — runtime identity функции;
   - `promakers-test-apigw-invoker` — только вызов функции из API Gateway.
2. Назначить `promakers-test-apigw-invoker` роль `functions.functionInvoker`
   **на новую test Function**, не на folder и не на production function.
3. Сделать новую функцию приватной: удалить публичные invoke bindings для `allUsers` и
   других публичных групп, если они были созданы. Не используйте публичный прямой trigger
   как обходной endpoint. Прямой HTTPS-вызов после этого должен требовать IAM/API key.
4. Во временной копии OpenAPI указать test Function ID, tag `test`, invoker SA ID и
   `payload_format_version: "2.0"` для обеих операций. Один и тот же invoker SA нужен для
   POST и OPTIONS.
5. Runtime SA назначить:
   - `ydb.editor` — только на выделенную test YDB database;
   - `lockbox.payloadViewer` — на каждый test secret из раздела 4;
   - `kms.keys.encrypterDecrypter` — только если test secrets зашифрованы отдельным KMS key;
   - `monium.telemetry.writer` — только на test Monium project и только при прямой отправке
     телеметрии функцией. Для уже доступного Cloud Logging вместо этого используется
     `logging.writer` на выбранную test log group.

`ydb.editor` включает широкие операции с БД, поэтому scope строго на test database
обязателен. Runtime SA не нужен `functions.functionInvoker`; эта роль принадлежит только
API Gateway invoker SA.

## 4. Lockbox и env новой test Function

Через Lockbox → environment variables передать:

| Env | Содержимое |
|---|---|
| `SMARTCAPTCHA_SERVER_SECRET` | Server key отдельной test SmartCaptcha |
| `RATE_LIMIT_PEPPER` | Новый случайный test secret, минимум 32 байта |
| `LARK_APP_SECRET` | Secret отдельного test Lark app |
| `LARK_APP_TOKEN` | Token отдельной test Bitable |
| `LARK_WEBHOOK_URL` | Только если test webhook включён |
| `TELEGRAM_BOT_TOKEN` | Только если test notifications включены |
| `TELEGRAM_CHAT_ID` | Только если test notifications включены |

Обычные env:

| Env | Обязательное test-значение |
|---|---|
| `YDB_ENDPOINT` | `grpcs://ydb.serverless.yandexcloud.net:2135` |
| `YDB_DATABASE` | Полный path выделенной test YDB |
| `ALLOWED_ORIGINS` | Только канонические test Origins, без production hosts |
| `SMARTCAPTCHA_EXPECTED_HOST` | Только test host SmartCaptcha |
| `POLICY_VERSION` | Версия опубликованной test policy |
| `POLICY_SHA256` | SHA-256 опубликованной test policy, 64 lowercase hex |
| `LARK_APP_ID` | ID отдельного test Lark app |
| `LARK_TABLE_ID` | ID отдельной test Bitable table |

Не задавать production Origins, production Bitable или production SmartCaptcha keys.
Client key SmartCaptcha публичен, но server key должен существовать только в Lockbox.
Domain validation SmartCaptcha оставить включённой и перечислить только test hosts.

## 5. Ручная настройка test YDB

1. Создать отдельную serverless YDB database в test folder. VPC для serverless подключения
   не требуется.
2. Установить в runtime зависимость из `function/requirements.txt` (`ydb[yc]`).
3. На **пустой** test YDB выполнить каждый statement существующего
   `function/schema.yql`: `form_idempotency`, `form_captcha_receipts`,
   `form_rate_counters`. Сохранить primary keys и TTL на `expire_at`.
4. Не запускать этот `CREATE TABLE` как миграцию существующей БД. Для непустой БД нужна
   отдельная reviewed migration.
5. Проверить, что runtime SA имеет `ydb.editor` только на эту БД, а таблицы не содержат
   raw IP, CAPTCHA token или исходного payload.
6. Оставить приложению собственные YDB counters/idempotency. SWS ARL — дополнительный
   edge-barrier, а не замена serializable YDB-транзакций.

YDB, Lockbox, SmartCaptcha, API Gateway, SWS и Monium могут быть платными. Не создавайте
их без отдельного подтверждения владельца test billing account.

## 6. Ручная настройка SWS и ARL — только test

Создать ARL profile `promakers-test-leads-arl` и два правила. В обоих правилах задать
traffic condition **HTTP method = POST**, чтобы CORS OPTIONS не расходовал лимиты заявок.

| Параметр | `test-leads-global-post` | `test-leads-per-ip-post` |
|---|---|---|
| Priority | `1000` | `2000` |
| Request counting | `No grouping` | `Grouping by property` → `IP address` |
| Limit | `30` / `60 seconds` | `5` / `600 seconds` |
| On exceeding | `Block requests exceeding the limit` | `Temporarily block all requests` |
| Block duration | До конца текущего limit period | `600 seconds` |
| Результат | `429` | `429` |
| CAPTCHA | Нет | Нет |

Значения соответствуют первому application global limit 30/min и per-IP limit 5/10 min.
Остальные application limits (`ip_1d`, IPv6 `/64`, `global_1h`) остаются в YDB.

Сначала допустимо включить `Only logging (dry run)` для проверки условий. Конечное
состояние из JSON — `dry_run=false`: блокировка 429 обязательна. Не выбирать
`Show captcha for requests exceeding the limit` или `Send to CAPTCHA`: для XHR это
HTML/challenge flow, а не application SmartCaptcha.

Создать security profile `promakers-test-leads-sws`:

1. Default base rule — `Allow`.
2. Smart Protection — all traffic, режим **API protection** (block, без CAPTCHA redirect).
3. Подключить `promakers-test-leads-arl` в поле ARL profile.
4. Не добавлять basic/ARL rules с `Show CAPTCHA`.
5. Подключить profile к **новому test API Gateway**. Во временной копии OpenAPI его ID
   указывается в `x-yc-apigateway.smartWebSecurity.securityProfileId`.

ARL обрабатывает трафик после security profile rules. Проверять мониторинг/логи SWS
нужно после отключения dry-run; ожидаемый verdict — `DENY`, HTTP 429.

## 7. Ручная сборка test API Gateway

1. Скопировать `test-apigw-openapi.json` во временный файл **вне репозитория**.
2. Заменить только три placeholders на ID ресурсов выделенного test folder:
   - `__TEST_LEADS_FUNCTION_ID__`;
   - `__TEST_API_GW_INVOKER_SA_ID__`;
   - `__TEST_SWS_SECURITY_PROFILE_ID__`.
3. Не добавлять `servers`, production host или публичный Function URL. Загрузить временную
   спецификацию только в новый test API Gateway.
4. Проверить, что POST имеет required body `application/json`, `validateRequestBody=true`,
   `validateRequestParameters=true`; OPTIONS не имеет body и валидирует CORS parameters.
5. Проверить приватный вызов: неавторизованный прямой Function request отклоняется, а
   API Gateway вызывает функцию через invoker SA.
6. До test acceptance не подключать frontend и не менять существующий test release
   endpoint allowlist.
7. После acceptance добавить точный test API Gateway URL `/v1/leads` в
   `deploy/test-release.json`, затем задать его в GitHub Environment `test` как
   `TEST_FORM_ENDPOINT`. В том же environment задать публичный
   `TEST_SMARTCAPTCHA_CLIENT_KEY` отдельной test CAPTCHA. Server key остаётся только
   в Lockbox и не передаётся в workflow.

## 8. Ограничения и acceptance notes

- SWS 429 формируется edge-слоем и может не содержать application JSON, CORS headers или
  `Retry-After`. Frontend должен обрабатывать не-JSON 429 отдельно.
- ARL per-IP группирует по отдельному IP; ротация IPv6-адресов не заменяется этим правилом.
  Дополнительный IPv6 `/64` limit остаётся обязательным в приложении/YDB.
- Глобальный ARL ограничивает нагрузку, но не даёт application idempotency и не делает Lark
  exactly-once.
- OpenAPI schema намеренно строгая: gateway может отклонить запрос раньше приложения и с
  другим 4xx/body. Общий `scripts/ci/smoke_test.py` принимает preflight `200` от direct
  Function и `204` от приложения через gateway, а invalid schema — `400` от gateway validator
  или `422` от приложения. Во всех POST smoke передаётся тестовый UUIDv4 `Idempotency-Key`;
  валидные CAPTCHA tokens и реальные заявки не используются.
- Не использовать deprecated `x-yc-apigateway-rate-limit(s)` и не применять ARL CAPTCHA.
- Все значения лимитов — начальные test values, а не production recommendation. Перед
  enforce оценить dry-run logs и нормальную нагрузку.
- Реальные concurrency, CORS, 429, SmartCaptcha, YDB и idempotency acceptance tests
  выполняются позже только против test resources. Данный пакет такие запросы не выполняет.

## 9. Использованная официальная документация

- Cloud Functions integration, payload 2.0 и invoker SA:
  https://yandex.cloud/en/docs/api-gateway/concepts/extensions/cloud-functions
- OpenAPI validators:
  https://yandex.cloud/en/docs/api-gateway/concepts/extensions/validator
- API Gateway → Smart Web Security:
  https://yandex.cloud/en/docs/api-gateway/concepts/extensions/sws
- ARL grouping и block/CAPTCHA actions:
  https://yandex.cloud/en/docs/smartwebsecurity/concepts/arl
- Ручное добавление ARL rules:
  https://yandex.cloud/en/docs/smartwebsecurity/operations/arl-rule-add
- Пример API Gateway + SWS:
  https://yandex.cloud/en/docs/tutorials/serverless/api-gw-sws-integration
- Приватный HTTPS-вызов Function:
  https://yandex.cloud/en/docs/functions/operations/function/auth
- Lockbox secrets в env Function:
  https://yandex.cloud/en/docs/lockbox/operations/serverless/functions
