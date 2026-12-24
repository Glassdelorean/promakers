# ProMakers — сайт IT-консалтинга

Сайт ProMakers: экспертный IT-консалтинг и цифровая трансформация.
Тёмная тема, адаптивная вёрстка, поддержка трёх языков (русский / English / 中文).

## Стек

- Чистый HTML5 / CSS3 / JavaScript — без production-зависимостей и сборки;
- i18n на `data-i18n`-атрибутах, словарь в `assets/js/i18n.js`;
- статическая трёхъязычная политика `privacy.html`, доступная без JavaScript;
- Yandex SmartCaptcha загружается только для формы и только при настроенном публичном ключе;
- рекламные трекеры отсутствуют; `localStorage` используется только для выбранного языка.

## Структура проекта

```
├── index.html                    # главная страница и форма
├── privacy.html                  # статическая политика RU / EN / ZH
├── 404.html                      # страница ошибки
├── assets/
│   ├── css/style.css             # общая тема, форма, политика, адаптив
│   ├── js/i18n.js                # словарь RU/EN/ZH и переключение языка
│   ├── js/main.js                # UI, CAPTCHA и lifecycle отправки
│   └── img/                      # логотипы, favicon, QR
├── deploy/
│   ├── policy.json               # версия и SHA-256 фактических bytes политики
│   └── test-release.json         # явный whitelist public dist
├── function/                     # серверный обработчик и его документация
├── scripts/
│   ├── dev-server.mjs            # локальный preview без внешних зависимостей
│   └── ci/check_policy.py        # синхронизация privacy/frontend/server config
├── tests/
│   ├── frontend/form.test.mjs    # Node built-in tests, mock DOM/fetch/CAPTCHA
│   └── test_frontend_static.py   # stdlib static checks
├── package.json
└── README.md
```

`deploy/policy.json`, серверный код, тесты и служебные скрипты не входят в static dist.
Публичный список файлов задаётся явно в `deploy/test-release.json`.

## Локализация

Переводы хранятся в словаре `I18N` в `assets/js/i18n.js`; наборы ключей синхронизированы
для `ru`, `en`, `zh`. Для текста используется `data-i18n`, для placeholder — `data-i18n-ph`.
Выбор языка сохраняется под единственным ключом `promakers-lang` в `localStorage`.
На `404.html` используется тот же ключ. Политика не зависит от словаря или JavaScript:
её секции имеют постоянные ссылки `/privacy.html#policy-ru`, `#policy-en`, `#policy-zh`.

## Локальный запуск

```bash
npm run dev
# или с явными параметрами
npm run dev -- --host 127.0.0.1 --port 7100
```

Можно также использовать любой статический HTTP-сервер. Не открывайте форму ради реальной
отправки: локальный preview предназначен для вёрстки и fail-closed проверок.

## Обязательная конфигурация формы

Для рабочей формы обязательны **все** перечисленные компоненты:

1. Публичный client key SmartCaptcha. В исходном `assets/js/main.js` константа по умолчанию
   пуста, поэтому локальный preview не загружает CAPTCHA script и не выполняет `fetch`.
   При test-сборке ключ подставляется из `TEST_SMARTCAPTCHA_CLIENT_KEY`; builder принимает
   только публичный формат `ysc1_` с суффиксом длиной 20–128 символов и отклоняет server key `ysc2_`
   как в параметре, так и в любом текстовом файле public dist. Client key публичен по
   назначению. `SMARTCAPTCHA_SERVER_SECRET` разрешено хранить только в Lockbox.

2. Реальный HTTPS endpoint в существующей декларации `FORM_ENDPOINT` в `assets/js/main.js`.
   При test-сборке endpoint подменяется только reviewed test endpoint из allowlist: либо
   выделенный Function trigger, либо маршрут `/v1/leads` на default domain test API Gateway.

3. Опубликованная серверная функция с настроенными YDB, SmartCaptcha server secret,
   Lark Bitable и обязательными переменными из `function/SECURITY.md`: как минимум
   `ALLOWED_ORIGINS`, `POLICY_VERSION`, `POLICY_SHA256`, `RATE_LIMIT_PEPPER`,
   `SMARTCAPTCHA_SERVER_SECRET`, `SMARTCAPTCHA_EXPECTED_HOST`, параметры Lark и YDB.
   До настройки этих ресурсов и публикации функции облачная защита не считается активной.

Официальный клиентский API SmartCaptcha:
https://yandex.cloud/en/docs/smartcaptcha/concepts/widget-methods

## Поведение формы

- Обязательный checkbox по умолчанию выключен. Без явного согласия запрос не выполняется.
  Checkbox не заменяется CAPTCHA.
- Payload содержит только пять полей `name/company/email/phone/message`, `captcha_token`
  и `consent` с `accepted`, `policy_version`, `locale`. Клиентский timestamp не передаётся.
- Значения полей обрезаются по краям. Таймаут запроса — 15 секунд; повторный submit во
  время активного запроса не создаёт второй `fetch`.
- `Idempotency-Key` — UUIDv4 из `crypto.randomUUID()`. Fallback использует
  `crypto.getRandomValues()` и выставляет RFC 4122 version/variant bits. Если безопасная
  криптография недоступна, отправка блокируется.
- После network error, timeout, HTTP 202/429/503 ручной retry использует тот же key,
  точно тот же сериализованный payload и CAPTCHA token. `Retry-After` показывается,
  если сервер его передал.
- Изменение любого поля или consent создаёт новый lifecycle: старый key больше не
  используется, CAPTCHA сбрасывается и требуется новый token. Новый CAPTCHA token всегда
  означает новый key; старый key с новым token не отправляется.
- После успеха форма, CAPTCHA, key и token сбрасываются.
- Заявка, PII, CAPTCHA token и idempotency key хранятся только в памяти текущей страницы
  и не записываются в `localStorage`.

## Политика, версия и SHA-256

Текущая версия — `2026-12-24.1`, дата вступления в силу — `2026-12-24`.
Сервер получает версию и hash только из собственного окружения; клиент не передаёт hash.

После **любого** изменения `privacy.html`:

1. Строго увеличьте версию в метаданных и видимых текстах `privacy.html`, в `POLICY_VERSION`
   внутри `assets/js/main.js` и в `deploy/policy.json`. Формат — `YYYY-MM-DD.N`; порядок
   определяется парой `(дата, sequence)`. Можно увеличить sequence в пределах даты либо
   перейти на более позднюю дату и начать с `.1`. Откат и повторное использование старой
   версии для других bytes запрещены.
2. Пересчитайте SHA-256 именно фактических bytes файла:

   ```bash
   python -c "import hashlib, pathlib; print(hashlib.sha256(pathlib.Path('privacy.html').read_bytes()).hexdigest())"
   ```

3. Запишите lowercase hex в `deploy/policy.json` и задайте те же значения в server env:

   ```text
   POLICY_VERSION=2026-12-24.1
   POLICY_SHA256=<64 lowercase hex символа>
   ```

4. Задайте `POLICY_BASE_REF` и запустите `POLICY_BASE_REF="$POLICY_BASE_REF" python scripts/ci/check_policy.py`.
   Checker заново читает bytes и проверяет manifest, `main.js`, метаданные/no-JS секции,
   server config contract и исключение manifest из dist. Несовпадение hash/version,
   неувеличение версии или ошибка base завершаются с nonzero exit.
5. При изменении уже опубликованной политики обновите server env и функцию согласованно
   с frontend. Старый клиент получит безопасную ошибку обновления политики.

`POLICY_BASE_REF` **обязателен** и должен содержать полный commit SHA (40 или 64 hex),
а не имя ветки, тег или сокращённый SHA. Нужен git checkout с достаточной историей,
обычно `fetch-depth: 0`. Checker разрешает оба commit, затем обязательно выполняет
`git merge-base --is-ancestor BASE HEAD`: unrelated, descendant, совпадение с `HEAD` и
ошибки Git считаются `PolicyError`. Fallback на `HEAD` отсутствует; вне git checkout
проверка завершается ошибкой, а не пропускается.

Если `privacy.html` отсутствует в ancestor, допускается genuine initial policy. Если базовая
политика существует и её bytes изменились, базовый `deploy/policy.json` обязателен: текущая
версия должна строго превышать базовую по `(дата, sequence)`. Отсутствующая или malformed
базовая metadata не является bypass.

## Offline-тесты

**Production endpoint и реальные внешние API запрещены для локальных и автоматических
тестов.** Не отправляйте тестовые заявки в production Lark, Telegram или Yandex Cloud.
Frontend-тесты подменяют `fetch` и SmartCaptcha; backend-тесты используют fake store и
mock providers. Сеть, credentials и реальный `ydb` package не требуются.

```bash
npm test
python -m unittest discover -s tests -v
python -m py_compile function/*.py tests/*.py scripts/ci/check_policy.py
node --check assets/js/main.js
node --check assets/js/i18n.js
POLICY_BASE_REF="$POLICY_BASE_REF" python scripts/ci/check_policy.py
python scripts/ci/check_site.py
```

Node-покрытие включает unchecked consent, missing key/token, точный payload, UUIDv4 и
fallback, повторы после timeout/network/429/503, новый lifecycle после изменений и нового
token, submit lock, 202/policy errors, RU/EN/ZH переводы и отсутствие PII/token/key в
`localStorage`. Python-проверки дополнительно контролируют policy links, hash/version,
no-JS секции и public whitelist.

Отдельный test/integration rollout с выделенными тестовыми облачными ресурсами описан в
`function/SECURITY.md`. Он не входит в offline-проверки и не должен выполняться против
production.

## Деплой статики

Static dist собирается только из явного whitelist `deploy/test-release.json`.
`privacy.html` включён, а `deploy/policy.json`, workflows, server code и service files
исключены. Команды и ограничения тестовой сборки описаны в `scripts/ci/build_release.py`.
Не публикуйте каталог репозитория целиком.

Offline dry-build с немаршрутизируемыми placeholders:

```bash
TEST_FORM_ENDPOINT="https://d5d0000000000000000.apigw.yandexcloud.net/v1/leads" \
TEST_SMARTCAPTCHA_CLIENT_KEY="ysc1_00000000000000000000" \
python scripts/ci/build_release.py --root . --output dist --manifest release-manifest.json
```

Для реального test workflow в GitHub Environment `test` задаются vars `TEST_FORM_ENDPOINT`,
`TEST_SMARTCAPTCHA_CLIENT_KEY`, `TEST_SITE_URL` и `TEST_BUCKET_NAME`. Точный endpoint сначала
добавляется в reviewed allowlist `deploy/test-release.json`. Публичный client key передаётся
через vars; все server secrets остаются только в Lockbox и не добавляются в GitHub vars,
release manifest или artifact.

## Лицензия

Код — MIT (см. `LICENSE`). Логотип и тексты — собственность ProMakers.
