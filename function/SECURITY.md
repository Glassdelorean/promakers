# Серверная защита формы ProMakers

Этот каталог содержит новый серверный контракт формы. Frontend, `privacy.html`,
deployment-конфигурация и старые обработчики этим изменением не затрагиваются.
До настройки окружения, применения схемы и публикации новой версии функции защита
в облаке **не активна**.

## 1. Свойства

- Только `POST application/json`, тело после base64-декодирования не более 32 KiB.
  Метод читается из `requestContext.http.method` (Payload 2.0), с fallback на
  `httpMethod` (Payload 1.0); body/base64/sourceIp поддерживаются в обоих форматах.
- Точный allowlist JSON-полей; дубликаты JSON-ключей и неизвестные поля отклоняются.
- Строгий `Origin` из `ALLOWED_ORIGINS`; fallback-источника нет.
- `Idempotency-Key` обязателен и должен быть каноническим UUIDv4 (регистр hex не важен).
- IP берётся только из `requestContext.http.sourceIp` (API v2) или
  `requestContext.identity.sourceIp` (API v1). `X-Forwarded-For` игнорируется.
- Строки NFC + trim; строгие длины и проверки email/phone.
- Согласие принимается только с `accepted === true`, точной серверной версией
  политики и locale `ru`, `en` или `zh`. Время и SHA политики создаются на сервере.
- SmartCaptcha проверяется fail closed. Успех только при HTTP 200,
  `status: "ok"` и точном ожидаемом `host`.
- Распределённые fixed-window counters и idempotency state находятся в YDB,
  а не в памяти контейнера. При недоступности YDB возвращается 503.
- Bitable create получает стабильный `client_token`, равный исходному
  `Idempotency-Key` UUIDv4.
- Ответы и технические уведомления не содержат ПДн. Внешние тексты ошибок,
  payload, IP, CAPTCHA-токены и секреты не логируются и не возвращаются клиенту.
- Все ответы имеют `Cache-Control: no-store`.

Это защита формы от автоматических массовых отправок, а не замена DDoS-защите
на сетевом/API-gateway уровне.

## 2. Публичный контракт

Заголовки:

```text
Origin: https://promakers.pro
Content-Type: application/json
Idempotency-Key: 123e4567-e89b-42d3-a456-426614174000
```

Тело:

```json
{
  "fields": {
    "name": "Иван",
    "company": "Компания",
    "email": "ivan@example.com",
    "phone": "+7 (999) 123-45-67",
    "message": "Задача"
  },
  "captcha_token": "one-time-smartcaptcha-token",
  "consent": {
    "accepted": true,
    "policy_version": "2026-12-23",
    "locale": "ru"
  }
}
```

Никакие клиентские timestamp, policy SHA, source, lead ID или служебные поля не
принимаются. Пределы после NFC + trim:

| Поле | Правило |
|---|---|
| `name` | 1..200 символов, одна строка |
| `company` | 0..300 символов, одна строка |
| `email` | 3..320, один `@`, local part до 64, IDNA-домен с точкой |
| `phone` | 0..64, только цифры, пробел, `+ ( ) . -`; 3..20 цифр, `+` только в начале |
| `message` | 1..4000 символов; допустимы переводы строк и tab |
| `captcha_token` | 1..4096, без trim-изменений и control chars |

Успех:

```json
{
  "ok": true,
  "leadId": "server-generated-uuid",
  "recordId": "lark-record-id",
  "requestId": "technical-request-uuid"
}
```

Ошибка содержит только общий код и `requestId`, например:

```json
{"ok": false, "code": "rate_limited", "requestId": "..."}
```

Активный lease возвращает 202 и `Retry-After`. Rate limit и retryable provider
timeout также возвращают корректный `Retry-After`.

## 3. Транзакции и состояния

Каждая операция store выполняется в `ydb.QuerySerializableReadWrite()` через
`QuerySessionPool.retry_operation_sync`. Все result streams читаются до конца;
после нескольких запросов вызывается явный `tx.commit()`.

### Claim

Одна serializable-транзакция:

1. Проверяет `request_hash` существующего ключа.
2. До completed/processing/terminal ответов строго сравнивает сохранённый
   `captcha_token_hash` с текущим. Другой token при том же key — 409
   `idempotency_conflict`, без counters и attempt increment. Completed не является
   исключением.
3. Проверяет логический `expire_at`, затем возвращает сохранённый completed response,
   terminal error либо 202 для активного processing lease только при совпадающем token.
4. Проверяет максимум 5 попыток и владельца CAPTCHA receipt до counters.
5. Атомарно проверяет и увеличивает все counters.
6. В **той же транзакции** резервирует CAPTCHA receipt и создаёт/возобновляет
   processing request с новыми `attempt_count` и `fencing_token`.

Для 50 разных keys с одним CAPTCHA losers завершаются до counters и не создают
request rows. Отдельной транзакции `begin_captcha` больше нет. Внешние HTTP-вызовы
по-прежнему выполняются только после commit claim.

`request_hash` — SHA-256 канонического JSON нормализованных пяти полей, policy
version, locale и server-derived source. CAPTCHA-токен и IP в hash не входят.
После первой попытки смена CAPTCHA-токена при том же ключе запрещена.

### CAPTCHA receipt

`token_hash = SHA256(raw_token)` — primary key отдельной таблицы. Первый
idempotency key атомарно становится владельцем. Другой ключ получает 409 до
provider validate и до counters. Raw token не сохраняется.

После успешной проверки retry того же ключа использует receipt и не вызывает
SmartCaptcha повторно. Failed receipt остаётся связанным с владельцем, поэтому
его нельзя переиспользовать под другим ключом. Receipt дополнительно хранит
`owner_fencing_token` текущей validation attempt.

### Fencing и межпопыточные гонки

Каждый acquired attempt получает монотонный `fencing_token`. Claim возвращает его
приложению, и приложение передаёт тот же token во **все** `finish_captcha`,
`fail_request` и `complete_request`.

Эти операции читают состояние и выполняют guarded UPDATE только для строки с
`status='processing'`, совпадающим request hash/fencing, активным lease и
непросроченным `expire_at`. CAPTCHA finish одновременно требует receipt с тем же
owner fencing, validating state и активным receipt lease. Request и receipt
обновляются в одной serializable-транзакции. Expiry не продлевается.

Если A просрочил lease, B сделал takeover, а поздний A затем вернул success/fail,
его update становится no-op и приложение возвращает 409 `stale_attempt`. Оно не
может изменить receipt/request B. `complete_request` возвращает признак фактического
completed-transition; notification отправляется только при `True`, поэтому поздний
A complete не создаёт второе уведомление.

### Lark

Серверный lead UUID и `lark_client_token = Idempotency-Key` создаются при первом
claim и сохраняются. После неопределённого create timeout запись переходит в
`retryable`; следующая попытка использует прежний CAPTCHA receipt, lead UUID и
client token. Максимум пять попыток.

Completed response сохраняется с record ID и возвращается без повторных counters,
CAPTCHA, Lark или notification, но только при том же CAPTCHA token. Поздний
fail/complete от старого fencing не перезаписывает completed-строку.

Уведомление отправляется после фактического completed-transition и содержит только
lead UUID, source и UTC. Его ошибка не меняет результат. Fencing исключает второе
уведомление от stale attempt, но авария процесса между completed и notification
может оставить completed без уведомления; exactly-once доставка не обещается.

### Почему не заявляется exactly-once

Внешний HTTP-вызов нельзя атомарно объединить с YDB-транзакцией. Возможен разрыв:
Lark создал запись, но функция завершилась до сохранения completed. Lease,
retryable state и повторный `client_token` предназначены для дедупликации этого
случая. Test acceptance 2026-12-25 подтвердил немедленный повторный create с тем же
`client_token`: Lark вернул тот же `record_id`, а Search records нашёл ровно одну запись.
Полное окно дедупликации Lark не измерено, поэтому exactly-once при произвольном разрыве
**не утверждается**.

## 4. Rate limits

| Scope | Лимит |
|---|---|
| Один IP | 5 попыток / 10 минут |
| Один IP | 20 попыток / сутки |
| IPv6 `/64` | 10 попыток / 10 минут |
| Глобально | 30 попыток / минуту |
| Глобально | 300 попыток / час |

Окна фиксированные по Unix time. IP нормализуется через `ipaddress`; IPv6
дополнительно группируется по `/64`. В YDB сохраняется только
HMAC-SHA256(scope + subject) с серверным `RATE_LIMIT_PEPPER`, не raw IP.

Completed replay и чужой CAPTCHA replay counters не расходуют. Новые попытки и
retry расходуют. При 429 `Retry-After` равен времени до конца ограничившего окна.

## 5. Хранение и TTL

`schema.yql` создаёт:

- `form_idempotency`: request hash, state/lease, attempts, fencing, receipt
  hash/valid, lead/client/record IDs, технический response и timestamps;
- `form_captcha_receipts`: token hash, owner, owner fencing, state/lease и timestamps;
- `form_rate_counters`: scope/window/subject HMAC/count/expiry.

Retention приложения:

- counters: `expire_at` равен концу окна;
- CAPTCHA receipts: 24 часа;
- idempotency records, включая terminal: 7 дней.

TTL удаляет строки после `expire_at` с интервалом `PT1M`; физическое удаление
асинхронно. Логика дополнительно сравнивает `expire_at` с server clock в claim и
каждом guarded UPDATE. Задержка TTL поэтому не продлевает семантику: просроченный
request получает 409 `idempotency_expired`, просроченный receipt при новой попытке —
403 `captcha_expired`. Retry/finish/complete сохраняют исходный deadline, а не
создают новый. Старые rate windows отделены составным PK.

Все YDB Timestamp-параметры передаются как значения с явным
`ydb.PrimitiveType.Timestamp`. SDK-like integer microseconds из `created_at` и
`expire_at` точно преобразуются в UTC datetime перед повторной записью; regression
тесты покрывают retry и lease takeover.

Эти сроки являются локальными техническими настройками, а не задокументированным
сроком дедупликации Lark. До production нужно согласовать retry/retention с
подтверждённым поведением Lark.

## 6. Поля Bitable

Создайте в тестовой таблице явные текстовые поля:

```text
name
company
email
phone
message
lead_id
policy_version
policy_sha256
consented_at_utc
locale
source
```

Первые пять приходят из allowlist. Остальные шесть заполняются только сервером.
`consented_at_utc` — UTC из server clock. `policy_sha256` берётся только из env.
Клиент не может заменить source, lead ID, версию, hash или время.

## 7. Переменные окружения

Обязательные:

| Имя | Назначение |
|---|---|
| `ALLOWED_ORIGINS` | Канонические Origin через запятую, без `/` и path |
| `POLICY_VERSION` | Точная опубликованная версия политики |
| `POLICY_SHA256` | 64 hex символа SHA-256 опубликованной политики |
| `RATE_LIMIT_PEPPER` | Случайный секрет минимум 32 байта |
| `SMARTCAPTCHA_SERVER_SECRET` | Server secret SmartCaptcha |
| `SMARTCAPTCHA_EXPECTED_HOST` | Например `promakers.pro`, без scheme |
| `LARK_APP_ID` | Lark app ID |
| `LARK_APP_SECRET` | Lark app secret |
| `LARK_APP_TOKEN` | Bitable app token |
| `LARK_TABLE_ID` | Bitable table ID |
| `YDB_ENDPOINT` | Например `grpcs://...:2135` |
| `YDB_DATABASE` | Полный database path |

Необязательные уведомления:

- `LARK_WEBHOOK_URL`;
- `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`.

Секреты следует передавать через Lockbox-интеграцию функции, а не сохранять в
репозитории или frontend. Сервисному аккаунту функции нужны минимальные права
чтения/записи только в выделенной YDB и доступ к payload используемых секретов.
`ydb[yc]` позволяет использовать metadata credentials сервисного аккаунта;
альтернативно поддерживаются стандартные `YDB_*` credentials SDK.

`requirements.txt` содержит полный lock из 29 дистрибутивов для Linux x86_64 /
CPython 3.12, включая прямую зависимость `ydb[yc]==3.40.0`. Режим
`--require-hashes` обязателен: каждая версия закреплена SHA-256 reviewed wheel.
Lock сгенерирован из фактического разрешения зависимостей PyPI 2026-12-25 и проверен
offline-установкой всех 29 пакетов. При обновлении любой зависимости lock нужно заново
сгенерировать для целевой платформы, проверить offline и вынести на отдельное review.

### Диагностика

Неожиданные программные ошибки и сбои YDB/notification логируются только как fixed
event name, request ID (если есть) и `exception_type`. Текст исключения, traceback,
SQL parameters, payload, IP, token, secret и webhook URL не логируются. Клиенту
по-прежнему возвращается только общий код и request ID. Ошибки инициализации
перехватываются в `index.handler`: недоступная YDB возвращает 503 `store_unavailable`,
остальные ошибки запуска — 500 `internal_error`; runtime stack trace и `errorType`
не попадают в HTTP-ответ.

## 8. Локальный запуск проверок

Из каталога `site`:

```bash
python -m unittest discover -s tests -v
python -m py_compile function/*.py tests/*.py
```

Тесты используют только stdlib `unittest`, thread-safe SDK-like fake store и mock
HTTP/YDB. Реальный `ydb` package, credentials и сеть не требуются. Отдельные
interleaving-тесты блокируют A в provider, выполняют B takeover и затем отпускают A;
это не сериализованный happy path.

## 9. Обязательный test/integration rollout

Выполнять только на выделенных тестовых YDB, функции, SmartCaptcha и Bitable:

1. Установить зависимости из `function/requirements.txt` в runtime Python 3.12.
2. Применить каждый statement `function/schema.yql` к пустой тестовой YDB.
   Для существующих таблиц подготовить отдельную миграцию с `fencing_token` и
   `owner_fencing_token`; `CREATE TABLE` не обновляет схему.
3. Настроить сервисный аккаунт, Lockbox/env и точные поля Bitable из раздела 6.
4. Проверить инициализацию YDB SDK, реальное чтение Timestamp как integer
   microseconds, явные типы created/updated/expire, serializable commit и отсутствие
   raw IP/token/payload в трёх таблицах.
5. Отправить реальный one-time SmartCaptcha token. Проверить expected host,
   failed status, истечение 5 минут и одноразовость.
6. Повторить тот же completed request: тот же response/record ID, без новой
   Bitable-записи и без нового уведомления.
7. Выполнить 50 параллельных запросов с одним key и 50 с разными keys/одним
   CAPTCHA token на реальной тестовой YDB. Проверить отсутствие request rows и
   counters у losers. Отдельно воспроизвести A lease expiry → B takeover → поздние
   A CAPTCHA/Lark success/fail и проверить fencing/no-op/no second notification.
8. Смоделировать потерю ответа после Lark create. Retry должен содержать тот же
   UUIDv4 `client_token`; сверить Bitable по `lead_id` и подтвердить отсутствие
   дублей. Отдельно зафиксировать фактическое окно дедупликации Lark.
9. Проверить каждый лимит и `Retry-After`, отключение тестовой YDB (503), ошибку
   notification (completed не меняется) и отсутствие ПДн в логах/уведомлениях.
10. Проверить Payload 2.0 и 1.0 через тестовый trigger, логический expiry при
    задержанном TTL, sanitized logs и полный transitive/hash lock зависимостей.
11. Только после acceptance обновить frontend под новый контракт и опубликовать
    функцию. Frontend и production этой серверной задачей не изменялись.

## 10. Официальные спецификации

- SmartCaptcha validation:
  https://yandex.cloud/en/docs/smartcaptcha/concepts/validation
- Lark Create record (`client_token` UUIDv4):
  https://open.larksuite.com/document/server-docs/docs/bitable-v1/app-table-record/create
- YDB Python transaction control:
  https://ydb.tech/docs/en/recipes/ydb-sdk/tx-control
- YDB Python example app (`retry_operation_sync`, `tx.execute`, `commit`):
  https://ydb.tech/docs/en/dev/example-app/python/
- YDB TTL:
  https://ydb.tech/docs/en/yql/reference/recipes/ttl
- YDB Python SDK release metadata:
  https://pypi.org/pypi/ydb/json
