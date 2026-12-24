import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const MAIN_SOURCE = readFileSync(path.join(ROOT, "assets/js/main.js"), "utf8");
const I18N_SOURCE = readFileSync(path.join(ROOT, "assets/js/i18n.js"), "utf8");
const EXPECTED_VERSION = "2026-12-24.1";
const VALID_MOCK_CLIENT_KEY = "ysc1_123456789012345678901234567890123456789012345678";
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

class FakeClassList {
  constructor() { this.values = new Set(); }
  add(...names) { names.forEach((name) => this.values.add(name)); }
  remove(...names) { names.forEach((name) => this.values.delete(name)); }
  toggle(name, force) {
    const enabled = force === undefined ? !this.values.has(name) : Boolean(force);
    if (enabled) this.values.add(name); else this.values.delete(name);
    return enabled;
  }
}

class FakeElement {
  constructor(id = "", name = "") {
    this.id = id;
    this.name = name;
    this.value = "";
    this.checked = false;
    this.hidden = false;
    this.disabled = false;
    this.textContent = "";
    this.dataset = {};
    this.attributes = new Map();
    this.listeners = new Map();
    this.classList = new FakeClassList();
    this.style = { setProperty() {} };
    this.customValidity = "";
  }
  addEventListener(type, listener) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(listener);
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  removeAttribute(name) { this.attributes.delete(name); }
  setCustomValidity(message) { this.customValidity = message; }
  querySelector(selector) { return selector === 'button[type="submit"]' ? this.submitButton : null; }
  querySelectorAll() { return []; }
  async emit(type) {
    const event = { type, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
    const results = (this.listeners.get(type) || []).map((listener) => listener(event));
    await Promise.all(results);
  }
}

class FakeForm extends FakeElement {
  constructor(controls, submitButton) {
    super("contact-form");
    this.controls = controls;
    this.submitButton = submitButton;
  }
  checkValidity() {
    if (this.customValidity) return false;
    const name = this.controls.get("f-name");
    const email = this.controls.get("f-email");
    const message = this.controls.get("f-message");
    if (!name.value || !email.value || !message.value || !this.controls.get("f-consent").checked) return false;
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.value);
  }
  reportValidity() {}
  reset() {
    for (const [id, control] of this.controls) {
      if (id === "f-consent") control.checked = false;
      else control.value = "";
    }
  }
}

class FakeCaptcha {
  constructor() {
    this.subscriptions = new Map();
    this.callbacks = [];
    this.resetCalls = 0;
    this.destroyCalls = 0;
    this.renderCalls = 0;
  }
  render(_container, options) {
    this.renderCalls += 1;
    this.options = options;
    this.callbacks.push(options.callback);
    return 7;
  }
  subscribe(_widget, event, callback) { this.subscriptions.set(event, callback); return () => {}; }
  reset(widget) { assert.equal(widget, 7); this.resetCalls += 1; }
  destroy(widget) { assert.equal(widget, 7); this.destroyCalls += 1; }
  succeed(token) { this.options.callback(token); }
  expire() { this.subscriptions.get("token-expired")(); }
  fail() { this.subscriptions.get("network-error")(); }
}

function response(status, { code = "", retryAfter = null, ok = status >= 200 && status < 300 } = {}) {
  return {
    status,
    ok,
    headers: { get(name) { return name.toLowerCase() === "retry-after" && retryAfter !== null ? String(retryAfter) : null; } },
    async json() { return code ? { ok: false, code } : { ok: status === 200 }; },
  };
}

function deterministicUuid(index) {
  return `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`;
}

async function createHarness({
  clientKey = VALID_MOCK_CLIENT_KEY,
  captchaEnabled = true,
  cryptoMode = "native",
  fetchHandler = async () => response(200),
} = {}) {
  const ids = ["f-name", "f-company", "f-email", "f-phone", "f-message", "f-consent"];
  const controls = new Map(ids.map((id) => [id, new FakeElement(id, id === "f-consent" ? "consent" : id.slice(2))]));
  const submitButton = new FakeElement("submit");
  const form = new FakeForm(controls, submitButton);
  const elements = new Map([
    ["contact-form", form],
    ["form-success", new FakeElement("form-success")],
    ["form-error", new FakeElement("form-error")],
    ["smartcaptcha-container", new FakeElement("smartcaptcha-container")],
    ["year", new FakeElement("year")],
    ["header", new FakeElement("header")],
    ["burger", new FakeElement("burger")],
    ["nav", new FakeElement("nav")],
    ...controls,
  ]);
  const languageButtons = ["ru", "en", "zh"].map((lang) => {
    const button = new FakeElement();
    button.dataset.lang = lang;
    return button;
  });
  const documentListeners = new Map();
  const scripts = [];
  const storage = new Map();
  const document = {
    documentElement: { lang: "ru" },
    title: "",
    head: { appendChild(script) { scripts.push(script); } },
    getElementById(id) { return elements.get(id) || null; },
    querySelectorAll(selector) {
      if (selector === ".lang-switch__btn") return languageButtons;
      return [];
    },
    createElement() { return new FakeElement(); },
    addEventListener(type, listener) {
      if (!documentListeners.has(type)) documentListeners.set(type, []);
      documentListeners.get(type).push(listener);
    },
    dispatchEvent(event) {
      for (const listener of documentListeners.get(event.type) || []) listener(event);
    },
  };
  const calls = [];
  const timers = new Map();
  let timerId = 0;
  let uuidIndex = 0;
  let crypto;
  if (cryptoMode === "native") {
    crypto = { randomUUID() { uuidIndex += 1; return deterministicUuid(uuidIndex); } };
  } else if (cryptoMode === "fallback") {
    crypto = { getRandomValues(bytes) { bytes.fill(0); return bytes; } };
  }
  const captcha = captchaEnabled ? new FakeCaptcha() : null;
  const context = {
    console,
    document,
    navigator: { language: "ru" },
    localStorage: {
      getItem(key) { return storage.get(key) ?? null; },
      setItem(key, value) { storage.set(key, String(value)); },
    },
    crypto,
    smartCaptcha: captcha,
    FormData: class {
      constructor(target) { this.target = target; }
      get(name) {
        for (const [id, control] of this.target.controls) {
          if (id === `f-${name}`) return control.value;
        }
        return null;
      }
    },
    CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options?.detail; } },
    IntersectionObserver: class { observe() {} unobserve() {} },
    requestAnimationFrame() {},
    performance: { now() { return 0; } },
    AbortController,
    Uint8Array,
    Date,
    Promise,
    Error,
    JSON,
    Math,
    Number,
    String,
    Object,
    Array,
    RegExp,
    setTimeout(callback, milliseconds) {
      timerId += 1;
      timers.set(timerId, { callback, milliseconds });
      return timerId;
    },
    clearTimeout(id) { timers.delete(id); },
    queueMicrotask,
    scrollY: 0,
    addEventListener() {},
    async fetch(url, options) {
      calls.push({ url, options });
      return fetchHandler(url, options, calls.length);
    },
  };
  context.window = context;
  vm.createContext(context);
  vm.runInContext(I18N_SOURCE, context);
  const source = MAIN_SOURCE.replace(
    'const SMARTCAPTCHA_CLIENT_KEY = "";',
    `const SMARTCAPTCHA_CLIENT_KEY = ${JSON.stringify(clientKey)};`
  );
  vm.runInContext(source, context);
  for (const listener of documentListeners.get("DOMContentLoaded") || []) await listener();

  const harness = {
    context, document, controls, form, submitButton, captcha, calls, scripts, storage, timers,
    error: elements.get("form-error"),
    success: elements.get("form-success"),
    fireRequestTimeout() {
      const entry = [...timers.values()].find((timer) => timer.milliseconds === 15000);
      assert.ok(entry, "request timeout is armed");
      entry.callback();
    },
    fill() {
      controls.get("f-name").value = " Иван ";
      controls.get("f-company").value = " Компания ";
      controls.get("f-email").value = "ivan@example.com";
      controls.get("f-phone").value = " +7 (999) 123-45-67 ";
      controls.get("f-message").value = " Задача ";
      controls.get("f-consent").checked = true;
    },
    async submit() { await form.emit("submit"); },
    async changeField(id, value) {
      controls.get(id).value = value;
      await controls.get(id).emit("input");
    },
    async changeConsent(checked) {
      controls.get("f-consent").checked = checked;
      await controls.get("f-consent").emit("change");
    },
    async setLanguage(lang) {
      const button = languageButtons.find((item) => item.dataset.lang === lang);
      await button.emit("click");
    },
    dictionary: vm.runInContext("I18N", context),
  };
  return harness;
}

test("unchecked consent fails closed before fetch", async () => {
  const h = await createHarness();
  h.fill();
  h.controls.get("f-consent").checked = false;
  h.captcha.succeed("token-a");
  await h.submit();
  assert.equal(h.calls.length, 0);
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorConsentRequired"]);
});

test("empty, whitespace, placeholder and malformed client keys fail closed", async () => {
  const invalidKeys = [
    "",
    "   \t  ",
    "YOUR_SMARTCAPTCHA_CLIENT_KEY",
    "ysc1_test",
    "ysc2_12345678901234567890",
    "ysc1_12345678901234567890.extra",
  ];
  for (const clientKey of invalidKeys) {
    const h = await createHarness({ clientKey });
    h.fill();
    await h.submit();
    assert.equal(h.calls.length, 0, `fetch forbidden for ${JSON.stringify(clientKey)}`);
    assert.equal(h.scripts.length, 0, `script forbidden for ${JSON.stringify(clientKey)}`);
    assert.equal(h.captcha.renderCalls, 0);
    assert.equal(h.error.textContent, h.dictionary.ru["form.errorCaptchaNotConfigured"]);
  }
});

test("missing CAPTCHA token fails closed", async () => {
  const h = await createHarness();
  h.fill();
  await h.submit();
  assert.equal(h.calls.length, 0);
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorCaptchaRequired"]);
});

test("successful request has exact payload and UUIDv4 header", async () => {
  const h = await createHarness({ clientKey: `  ${VALID_MOCK_CLIENT_KEY}\n` });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  assert.equal(h.calls.length, 1);
  assert.equal(h.captcha.options.sitekey, VALID_MOCK_CLIENT_KEY);
  const call = h.calls[0];
  assert.match(call.options.headers["Idempotency-Key"], UUID_RE);
  assert.deepEqual(JSON.parse(call.options.body), {
    fields: {
      name: "Иван",
      company: "Компания",
      email: "ivan@example.com",
      phone: "+7 (999) 123-45-67",
      message: "Задача",
    },
    captcha_token: "token-a",
    consent: { accepted: true, policy_version: EXPECTED_VERSION, locale: "ru" },
  });
  assert.equal(Object.hasOwn(JSON.parse(call.options.body), "timestamp"), false);
  assert.equal(h.success.hidden, false);
});

test("getRandomValues fallback creates canonical RFC 4122 UUIDv4", async () => {
  const h = await createHarness({ cryptoMode: "fallback" });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  const key = h.calls[0].options.headers["Idempotency-Key"];
  assert.equal(key, "00000000-0000-4000-8000-000000000000");
  assert.match(key, UUID_RE);
});

test("missing secure cryptography fails closed", async () => {
  const h = await createHarness({ cryptoMode: "none" });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  assert.equal(h.calls.length, 0);
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorCrypto"]);
});

test("timeout retry reuses key, exact body and token", async () => {
  let first = true;
  const h = await createHarness({
    fetchHandler: async (_url, options) => {
      if (!first) return response(200);
      first = false;
      return new Promise((_resolve, reject) => {
        options.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
        queueMicrotask(() => h.fireRequestTimeout());
      });
    },
  });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorTimeout"]);
  await h.submit();
  assert.equal(h.calls.length, 2);
  assert.equal(h.calls[0].options.headers["Idempotency-Key"], h.calls[1].options.headers["Idempotency-Key"]);
  assert.equal(h.calls[0].options.body, h.calls[1].options.body);
  assert.equal(JSON.parse(h.calls[1].options.body).captcha_token, "token-a");
});

test("network, 429 and 503 retries preserve one lifecycle", async () => {
  const outcomes = [
    () => Promise.reject(new TypeError("offline")),
    () => response(429, { code: "rate_limited", retryAfter: 17 }),
    () => response(503, { code: "store_unavailable", retryAfter: 5 }),
    () => response(200),
  ];
  const h = await createHarness({ fetchHandler: () => outcomes.shift()() });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorNetwork"]);
  await h.submit();
  assert.equal(h.error.textContent, "Превышен лимит попыток. Повторите отправку через 17 сек.");
  await h.submit();
  assert.equal(h.error.textContent, "Сервис временно недоступен. Повторите отправку с теми же данными через 5 сек.");
  await h.submit();
  assert.equal(h.calls.length, 4);
  assert.equal(new Set(h.calls.map((call) => call.options.headers["Idempotency-Key"])).size, 1);
  assert.equal(new Set(h.calls.map((call) => call.options.body)).size, 1);
});

test("field change requires new CAPTCHA token and new key", async () => {
  const outcomes = [response(503), response(200)];
  const h = await createHarness({ fetchHandler: () => outcomes.shift() });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  await h.changeField("f-message", "Новая задача");
  await h.submit();
  assert.equal(h.calls.length, 1, "old token cannot be reused after a field change");
  h.captcha.succeed("token-b");
  await h.submit();
  assert.equal(h.calls.length, 2);
  assert.notEqual(h.calls[0].options.headers["Idempotency-Key"], h.calls[1].options.headers["Idempotency-Key"]);
  assert.equal(JSON.parse(h.calls[1].options.body).captcha_token, "token-b");
});

test("deferred callback from pre-reset generation cannot authorize changed fields", async () => {
  const h = await createHarness();
  h.fill();
  h.captcha.succeed("token-a");
  const staleTokenACallback = h.captcha.callbacks[0];
  await h.changeField("f-message", "Изменённая задача");
  assert.ok(h.captcha.renderCalls >= 2, "reset creates a fresh callback generation");

  staleTokenACallback("token-a");
  await h.submit();
  assert.equal(h.calls.length, 0, "stale token-a must not send the changed message");
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorCaptchaRequired"]);

  h.captcha.succeed("token-b");
  await h.submit();
  assert.equal(h.calls.length, 1);
  const payload = JSON.parse(h.calls[0].options.body);
  assert.equal(payload.fields.message, "Изменённая задача");
  assert.equal(payload.captcha_token, "token-b");
});

test("consent change invalidates previous lifecycle", async () => {
  const outcomes = [response(503), response(200)];
  const h = await createHarness({ fetchHandler: () => outcomes.shift() });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  await h.changeConsent(false);
  await h.changeConsent(true);
  h.captcha.succeed("token-b");
  await h.submit();
  assert.notEqual(h.calls[0].options.headers["Idempotency-Key"], h.calls[1].options.headers["Idempotency-Key"]);
});

test("new CAPTCHA token always means a new idempotency key", async () => {
  const outcomes = [response(503), response(200)];
  const h = await createHarness({ fetchHandler: () => outcomes.shift() });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  h.captcha.succeed("token-b");
  await h.submit();
  assert.notEqual(h.calls[0].options.headers["Idempotency-Key"], h.calls[1].options.headers["Idempotency-Key"]);
  assert.deepEqual(
    h.calls.map((call) => JSON.parse(call.options.body).captcha_token),
    ["token-a", "token-b"],
  );
});

test("success resets form, CAPTCHA and lifecycle", async () => {
  const h = await createHarness();
  h.fill();
  h.captcha.succeed("token-a");
  const staleTokenACallback = h.captcha.callbacks[0];
  await h.submit();
  assert.equal(h.controls.get("f-name").value, "");
  assert.equal(h.controls.get("f-consent").checked, false);
  assert.ok(h.captcha.resetCalls > 0);
  h.fill();
  staleTokenACallback("token-a");
  await h.submit();
  assert.equal(h.calls.length, 1, "post-success stale callback must not authorize a new submission");
  h.captcha.succeed("token-b");
  await h.submit();
  assert.equal(h.calls.length, 2);
  assert.notEqual(h.calls[0].options.headers["Idempotency-Key"], h.calls[1].options.headers["Idempotency-Key"]);
});

test("active fetch locks fields and consent then restores values and disabled states", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const h = await createHarness({ fetchHandler: () => gate });
  h.fill();
  h.controls.get("f-phone").disabled = true;
  h.captcha.succeed("token-a");
  const pending = h.submit();

  for (const control of h.controls.values()) assert.equal(control.disabled, true, `${control.id} must be locked`);
  assert.equal(h.controls.get("f-message").value, " Задача ");
  assert.equal(h.controls.get("f-consent").checked, true);

  release(response(503, { code: "store_unavailable", retryAfter: 5 }));
  await pending;
  for (const [id, control] of h.controls) {
    assert.equal(control.disabled, id === "f-phone", `${id} must restore its prior disabled state`);
  }
  assert.equal(h.controls.get("f-name").value, " Иван ");
  assert.equal(h.controls.get("f-message").value, " Задача ");
  assert.equal(h.controls.get("f-consent").checked, true, "retryable response must not revoke consent");
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorRetryable"].replace("{seconds}", "5"));
});

test("repeat submit while pending does not duplicate fetch", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const h = await createHarness({ fetchHandler: () => gate });
  h.fill();
  h.captcha.succeed("token-a");
  const first = h.submit();
  const duplicate = h.submit();
  await Promise.resolve();
  assert.equal(h.calls.length, 1);
  release(response(200));
  await Promise.all([first, duplicate]);
  assert.equal(h.calls.length, 1);
});

test("localStorage contains language only, never PII token or key", async () => {
  const h = await createHarness();
  h.fill();
  h.captcha.succeed("sensitive-token");
  await h.submit();
  assert.deepEqual([...h.storage.keys()], ["promakers-lang"]);
  const serialized = JSON.stringify([...h.storage.entries()]);
  for (const secret of ["Иван", "ivan@example.com", "sensitive-token", "Idempotency-Key", "Задача"]) {
    assert.equal(serialized.includes(secret), false);
  }
});

test("RU EN ZH dictionaries cover all consent, CAPTCHA and HTTP lifecycle messages", async () => {
  const h = await createHarness();
  const keys = [
    "form.errorConsentRequired", "form.errorCaptchaRequired", "form.errorCaptchaExpired",
    "form.errorCaptcha", "form.errorCaptchaNotConfigured", "form.errorCrypto",
    "form.successProcessing", "form.errorConflict", "form.errorPolicyUpdate",
    "form.errorRateLimit", "form.errorRetryable", "form.consentBefore", "form.policyLink",
  ];
  for (const locale of ["ru", "en", "zh"]) {
    for (const key of keys) assert.ok(h.dictionary[locale][key], `${locale}.${key}`);
  }
  assert.match(h.dictionary.en["form.consentBefore"], /cross-border/);
  assert.match(h.dictionary.zh["form.consentAfter"], /跨境/);
});

test("language change preserves current error key and Retry-After value", async () => {
  const h = await createHarness({ fetchHandler: () => response(429, { retryAfter: 23 }) });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  assert.match(h.error.textContent, /23/);
  await h.setLanguage("en");
  assert.equal(h.error.textContent, "Too many attempts. Retry in 23 seconds.");
  await h.setLanguage("zh");
  assert.equal(h.error.textContent, "尝试次数过多，请在 23 秒后重试。");
});

test("202 processing and invalid policy have localized non-provider messages", async () => {
  const outcomes = [response(202, { code: "processing", retryAfter: 9 }), response(422, { code: "invalid_policy_version" })];
  const h = await createHarness({ fetchHandler: () => outcomes.shift() });
  h.fill();
  h.captcha.succeed("token-a");
  await h.submit();
  assert.equal(h.success.textContent, "Заявка уже обрабатывается. Повторите попытку через 9 сек., чтобы получить результат.");
  h.captcha.succeed("token-b");
  await h.submit();
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorPolicyUpdate"]);
  assert.equal(h.error.textContent.includes("provider"), false);
});

test("CAPTCHA expiry and error invalidate token and prevent fetch", async () => {
  const h = await createHarness();
  h.fill();
  h.captcha.succeed("token-a");
  h.captcha.expire();
  await h.submit();
  assert.equal(h.calls.length, 0);
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorCaptchaExpired"]);
  h.captcha.succeed("token-b");
  h.captcha.fail();
  await h.submit();
  assert.equal(h.calls.length, 0);
  assert.equal(h.error.textContent, h.dictionary.ru["form.errorCaptcha"]);
});

test("external CAPTCHA script is form-only and loaded only with configured key", async () => {
  const h = await createHarness({ captchaEnabled: false });
  assert.equal(h.scripts.length, 1);
  assert.equal(h.scripts[0].src, "https://smartcaptcha.cloud.yandex.ru/captcha.js?render=onload&onload=promakersSmartCaptchaOnload");
  assert.equal(h.scripts[0].async, true);
  assert.equal(h.scripts[0].defer, true);
  h.context.smartCaptcha = new FakeCaptcha();
  h.context.window.promakersSmartCaptchaOnload();
  h.fill();
  h.context.smartCaptcha.succeed("token-a");
  await h.submit();
  assert.equal(h.calls.length, 1);
});
