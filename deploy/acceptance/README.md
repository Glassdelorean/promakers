# Test acceptance: YDB fencing и Lark dedup

Эти сценарии предназначены только для уже выделенного test-контура ProMakers. Они не
меняют deployed Function, frontend, API Gateway, SWS или production-ресурсы и не добавляют
test backdoor в код функции. Координаты test YDB/Lark захардкожены как allowlist: запуск с
другими идентификаторами отклоняется.

## 1. YDB: четыре межпопыточные гонки

`ydb_fencing.py` использует настоящий `YDBStore` и настоящий `Application`, но управляемые
fake CAPTCHA/Lark providers. В каждом сценарии A останавливается в provider, через 46 секунд
B выполняет takeover и завершается, после чего A получает success/fail:

- `captcha_success`;
- `captcha_failure`;
- `lark_success`;
- `lark_failure`.

Сценарии идут параллельно, поэтому весь запуск обычно занимает около минуты. Всего восемь
application attempts на четырёх уникальных synthetic TEST-NET IP; deployed endpoint не
получает нагрузку. Проверяются 409 `stale_attempt` у A, completed-строка и response B,
`fencing_token=2`, `attempt_count=2`, receipt, стабильные lead/client token, replay без
новых provider calls и ровно одно application notification.

IAM token получается через `yc iam create-token` внутри процесса и не печатается. Синтетические
строки остаются в test YDB до штатного TTL; скрипт ничего не удаляет.

## 2. Lark: реальный повторный create

`lark_dedup.py` читает `LARK_APP_SECRET` и `LARK_APP_TOKEN` непосредственно из test Lockbox,
не выводя их или payload. Он дважды отправляет одинаковый synthetic create с одним UUIDv4
`client_token`, затем вызывает Search records по synthetic `lead_id`.

Проход означает одновременно:

- оба create вернули одинаковый `record_id`;
- Search нашёл ровно одну логическую запись, и её ID совпадает с ответом create.

Это подтверждает только немедленный retry. Полное серверное окно дедупликации Lark этим
сценарием **не определяется** и не должно объявляться доказанным. Если Search недоступен по
IAM/permission, результат считается неподтверждённым, а не успешным.

## 3. Запуск в Yandex Cloud Shell

Загрузите текущие каталоги `function/` и `deploy/acceptance/`, затем из корня `site` выполните:

```bash
python3.12 -m venv .acceptance-venv
. .acceptance-venv/bin/activate
python -m pip install --require-hashes -r function/requirements.txt

python deploy/acceptance/ydb_fencing.py \
  --output deploy/acceptance/ydb-fencing-evidence.json

python deploy/acceptance/lark_dedup.py \
  --output deploy/acceptance/lark-dedup-evidence.json
```

Каждая команда возвращает exit code 0 только при успешном acceptance и печатает sanitized JSON.
Не присылайте IAM token, содержимое Lockbox, CAPTCHA server key или Lark secret. Для review
достаточно двух JSON evidence и exit codes.

## 4. Полученный test acceptance

2026-12-25 владелец выполнил оба сценария под своим IAM в Cloud Shell:

- `ydb-fencing-evidence.json`: `passed=true` для всех четырёх гонок; A получил 409
  `stale_attempt`, B/replay — 200, `fencing_token=2`, `attempt_count=2`, все durable
  state/provider/notification checks пройдены;
- `lark-dedup-evidence.json`: `passed=true`; одинаковый response `record_id`, ровно одна
  запись Search records для synthetic lead, ID записи совпал.

Это завершает запрошенные real-YDB interleaving и immediate Lark dedup checks. Ограничения
ниже остаются открытыми и не заменяются успешными результатами этих двух сценариев.

## 5. Границы evidence перед production

- Уведомления в fencing harness являются recording test double. Если реальные test webhook /
  Telegram notifications не настроены, live notification failure — **not applicable**, а не
  пройденный сценарий.
- Ранее deployed Function проверен 12 параллельными запросами в каждом concurrency-сценарии,
  а не 50. Требование 50 parallel и лимиты `ip_1d`, IPv6 `/64`, `global_1h` остаются без live
  evidence; опасные нагрузки и подделка IP не выполняются.
- Недиагностированный кратковременный сбой, наблюдавшийся ранее между успешными отправками,
  нельзя считать устранённым последующими успешными тестами.
- Для текущих изменений GitHub Actions ещё не запускался: commit/push не выполнялись.
  Production environment, его отдельные секреты и rehearsed rollback также не подтверждены.
- Production release, commit/push и любое изменение production-контура требуют отдельных
  явных разрешений владельца. До этого release candidate остаётся test-only.
