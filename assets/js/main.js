/* ============================================================
   ProMakers — main.js
   UI: sticky header, mobile menu, scroll reveal, stat counters,
   card glow tracking, contact form, footer year.
   ============================================================ */

/* URL HTTP-триггера Yandex Cloud Function (прокси формы → Lark Bitable).
   Подставьте реальный адрес после создания функции (см. function/README.md). */
const FORM_ENDPOINT = "https://functions.yandexcloud.net/d4el0gcapklb2jk5gsj3";
const FORM_TIMEOUT_MS = 15000;
const POLICY_VERSION = "2026-12-24.1";
/* Public client key only. Never put SMARTCAPTCHA_SERVER_SECRET in frontend code. */
const SMARTCAPTCHA_CLIENT_KEY = "";
const SMARTCAPTCHA_SCRIPT_URL = "https://smartcaptcha.cloud.yandex.ru/captcha.js?render=onload&onload=promakersSmartCaptchaOnload";

document.addEventListener("DOMContentLoaded", () => {
  /* ---------- Footer year ---------- */
  const yearEl = document.getElementById("year");
  if (yearEl) yearEl.textContent = new Date().getFullYear();

  /* ---------- Sticky header ---------- */
  const header = document.getElementById("header");
  const onScroll = () => header.classList.toggle("is-scrolled", window.scrollY > 10);
  onScroll();
  window.addEventListener("scroll", onScroll, { passive: true });

  /* ---------- Mobile burger ---------- */
  const burger = document.getElementById("burger");
  const nav = document.getElementById("nav");
  burger.addEventListener("click", () => {
    const open = nav.classList.toggle("is-open");
    burger.classList.toggle("is-open", open);
    burger.setAttribute("aria-expanded", String(open));
  });
  nav.querySelectorAll(".nav__link").forEach((link) => {
    link.addEventListener("click", () => {
      nav.classList.remove("is-open");
      burger.classList.remove("is-open");
      burger.setAttribute("aria-expanded", "false");
    });
  });

  /* ---------- Scroll reveal ---------- */
  const revealObserver = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          revealObserver.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.12 }
  );
  document.querySelectorAll(".reveal").forEach((el, i) => {
    el.style.transitionDelay = `${Math.min(i % 6, 4) * 70}ms`;
    revealObserver.observe(el);
  });

  /* ---------- Animated stat counters ---------- */
  const animateValue = (el) => {
    const target = Number(el.dataset.count);
    const suffix = el.dataset.suffix || "";
    const duration = 1600;
    const start = performance.now();
    const tick = (now) => {
      const p = Math.min((now - start) / duration, 1);
      const eased = 1 - Math.pow(1 - p, 3);
      el.textContent = Math.round(target * eased) + suffix;
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  };

  const statObserver = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          animateValue(entry.target);
          statObserver.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.6 }
  );
  document.querySelectorAll(".stat__value[data-count]").forEach((el) => statObserver.observe(el));

  /* ---------- Card glow follows cursor ---------- */
  document.querySelectorAll(".card").forEach((card) => {
    card.addEventListener("pointermove", (e) => {
      const rect = card.getBoundingClientRect();
      card.style.setProperty("--mx", `${e.clientX - rect.left}px`);
      card.style.setProperty("--my", `${e.clientY - rect.top}px`);
    });
  });

  /* ---------- Contact form → Yandex Cloud Function (Lark Bitable) ---------- */
  const form = document.getElementById("contact-form");
  if (form) {
    const success = document.getElementById("form-success");
    const errorBox = document.getElementById("form-error");
    const submitBtn = form.querySelector('button[type="submit"]');
    const consentControl = document.getElementById("f-consent");
    const captchaContainer = document.getElementById("smartcaptcha-container");
    const requiredControls = [
      document.getElementById("f-name"),
      document.getElementById("f-email"),
      document.getElementById("f-message"),
    ];
    const editableControls = [
      ...requiredControls,
      document.getElementById("f-company"),
      document.getElementById("f-phone"),
      consentControl,
    ].filter(Boolean);
    const captchaClientKey = SMARTCAPTCHA_CLIENT_KEY.trim();
    const hasValidCaptchaClientKey = /^ysc1_[A-Za-z0-9_-]{20,128}$/.test(captchaClientKey);
    let isSubmitting = false;
    let disabledControlStates = [];
    let successHideTimer;
    let currentErrorKey = null;
    let currentErrorParams = {};
    let currentSuccessKey = null;
    let currentSuccessParams = {};
    let currentAttempt = null;
    let captchaToken = "";
    let captchaState = hasValidCaptchaClientKey ? "loading" : "not-configured";
    let captchaWidgetId;
    let captchaGeneration = 0;

    const currentLocale = () => {
      const locale = window.PM_LANG || document.documentElement.lang || "ru";
      return ["ru", "en", "zh"].includes(locale) ? locale : "ru";
    };
    const currentDict = () => I18N[currentLocale()] || I18N.ru;
    const translate = (key, params = {}) => {
      const template = currentDict()[key] || currentDict()["form.error"];
      return Object.entries(params).reduce(
        (text, [name, value]) => text.replaceAll(`{${name}}`, String(value)),
        template
      );
    };
    const hideSuccess = () => {
      clearTimeout(successHideTimer);
      successHideTimer = undefined;
      currentSuccessKey = null;
      if (success) success.hidden = true;
    };
    const showFormError = (errorKey, params = {}) => {
      hideSuccess();
      currentErrorKey = errorKey;
      currentErrorParams = params;
      if (!errorBox) return;
      errorBox.textContent = translate(errorKey, params);
      errorBox.hidden = false;
    };
    const showFormSuccess = (successKey, params = {}) => {
      currentErrorKey = null;
      if (errorBox) errorBox.hidden = true;
      currentSuccessKey = successKey;
      currentSuccessParams = params;
      if (!success) return;
      success.textContent = translate(successKey, params);
      success.hidden = false;
      clearTimeout(successHideTimer);
      successHideTimer = setTimeout(() => {
        if (success) success.hidden = true;
        currentSuccessKey = null;
      }, 8000);
    };
    const setSubmitting = (submitting) => {
      isSubmitting = submitting;
      submitBtn.disabled = submitting;
      if (submitting) {
        disabledControlStates = editableControls.map((control) => [control, control.disabled]);
        editableControls.forEach((control) => { control.disabled = true; });
      } else {
        disabledControlStates.forEach(([control, disabled]) => { control.disabled = disabled; });
        disabledControlStates = [];
      }
      form.setAttribute("aria-busy", String(submitting));
      submitBtn.textContent = translate(submitting ? "form.sending" : "form.submit");
    };

    const renderCaptcha = () => {
      if (!hasValidCaptchaClientKey || !captchaContainer || !window.smartCaptcha) return;
      const callbackGeneration = captchaGeneration;
      try {
        captchaWidgetId = window.smartCaptcha.render(captchaContainer, {
          sitekey: captchaClientKey,
          hl: currentLocale() === "ru" ? "ru" : "en",
          callback: (token) => captchaSucceeded(token, callbackGeneration),
        });
        captchaState = "ready";
        if (typeof window.smartCaptcha.subscribe === "function") {
          window.smartCaptcha.subscribe(
            captchaWidgetId, "success", (token) => captchaSucceeded(token, callbackGeneration)
          );
          window.smartCaptcha.subscribe(captchaWidgetId, "token-expired", () => captchaExpired(callbackGeneration));
          window.smartCaptcha.subscribe(captchaWidgetId, "network-error", () => captchaFailed(callbackGeneration));
          window.smartCaptcha.subscribe(captchaWidgetId, "javascript-error", () => captchaFailed(callbackGeneration));
        }
      } catch (_) {
        if (callbackGeneration === captchaGeneration) captchaGeneration += 1;
        currentAttempt = null;
        captchaToken = "";
        captchaState = "error";
        showFormError("form.errorCaptcha");
      }
    };
    const resetCaptcha = () => {
      captchaToken = "";
      const captchaApi = window.smartCaptcha;
      if (captchaWidgetId !== undefined && captchaApi) {
        try {
          if (typeof captchaApi.reset === "function") captchaApi.reset(captchaWidgetId);
          if (typeof captchaApi.destroy === "function") captchaApi.destroy(captchaWidgetId);
        } catch (_) {
          /* A fresh render below still gets a new generation and remains fail closed. */
        }
      }
      captchaWidgetId = undefined;
      if (hasValidCaptchaClientKey && captchaContainer && captchaApi) renderCaptcha();
    };
    const invalidateAttempt = () => {
      currentAttempt = null;
      captchaToken = "";
      captchaGeneration += 1;
      resetCaptcha();
    };
    const captchaExpired = (generation) => {
      if (generation !== captchaGeneration) return;
      invalidateAttempt();
      captchaState = "expired";
      showFormError("form.errorCaptchaExpired");
    };
    const captchaFailed = (generation) => {
      if (generation !== captchaGeneration) return;
      invalidateAttempt();
      captchaState = "error";
      showFormError("form.errorCaptcha");
    };
    const captchaSucceeded = (token, generation) => {
      if (generation !== captchaGeneration) return;
      if (typeof token !== "string" || !token) {
        captchaFailed(generation);
        return;
      }
      if (token !== captchaToken) currentAttempt = null;
      captchaToken = token;
      captchaState = "success";
      if (currentErrorKey && currentErrorKey.startsWith("form.errorCaptcha") && errorBox) {
        currentErrorKey = null;
        errorBox.hidden = true;
      }
    };

    const loadCaptcha = () => {
      if (!hasValidCaptchaClientKey || !captchaContainer) return;
      captchaGeneration += 1;
      captchaContainer.classList.add("is-active");
      if (window.smartCaptcha) {
        renderCaptcha();
        return;
      }
      window.promakersSmartCaptchaOnload = renderCaptcha;
      const script = document.createElement("script");
      script.src = SMARTCAPTCHA_SCRIPT_URL;
      script.async = true;
      script.defer = true;
      script.addEventListener("error", () => captchaFailed(captchaGeneration), { once: true });
      document.head.appendChild(script);
    };

    const uuidv4 = () => {
      const cryptoApi = window.crypto;
      if (!cryptoApi) throw new Error("Secure randomness unavailable");
      if (typeof cryptoApi.randomUUID === "function") return cryptoApi.randomUUID();
      if (typeof cryptoApi.getRandomValues !== "function") throw new Error("Secure randomness unavailable");
      const bytes = new Uint8Array(16);
      cryptoApi.getRandomValues(bytes);
      bytes[6] = (bytes[6] & 0x0f) | 0x40;
      bytes[8] = (bytes[8] & 0x3f) | 0x80;
      const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
      return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    };
    const retryAfterSeconds = (response, fallback) => {
      const value = response && response.headers && typeof response.headers.get === "function"
        ? response.headers.get("Retry-After")
        : null;
      if (!value) return fallback;
      if (/^\d+$/.test(value)) return Math.max(1, Number(value));
      const date = Date.parse(value);
      return Number.isFinite(date) ? Math.max(1, Math.ceil((date - Date.now()) / 1000)) : fallback;
    };
    const responseCode = async (response) => {
      try {
        const body = await response.json();
        return body && typeof body.code === "string" ? body.code : "";
      } catch (_) {
        return "";
      }
    };

    requiredControls.forEach((control) => {
      control.addEventListener("input", () => {
        control.setCustomValidity("");
        control.removeAttribute("aria-invalid");
        invalidateAttempt();
      });
    });
    ["f-company", "f-phone"].forEach((id) => {
      const control = document.getElementById(id);
      if (control) control.addEventListener("input", () => invalidateAttempt());
    });
    consentControl.addEventListener("change", () => {
      consentControl.setCustomValidity("");
      consentControl.removeAttribute("aria-invalid");
      invalidateAttempt();
    });
    document.addEventListener("langchange", () => {
      if (isSubmitting) submitBtn.textContent = translate("form.sending");
      if (currentErrorKey && errorBox && !errorBox.hidden) {
        errorBox.textContent = translate(currentErrorKey, currentErrorParams);
      }
      if (currentSuccessKey && success && !success.hidden) {
        success.textContent = translate(currentSuccessKey, currentSuccessParams);
      }
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (isSubmitting) return;

      hideSuccess();
      currentErrorKey = null;
      if (errorBox) errorBox.hidden = true;
      requiredControls.forEach((control) => {
        control.setCustomValidity("");
        control.removeAttribute("aria-invalid");
      });
      consentControl.setCustomValidity("");
      consentControl.removeAttribute("aria-invalid");

      const dict = currentDict();
      if (!consentControl.checked) {
        consentControl.setCustomValidity(dict["form.errorConsentRequired"]);
        consentControl.setAttribute("aria-invalid", "true");
        showFormError("form.errorConsentRequired");
        form.reportValidity();
        return;
      }
      if (!form.checkValidity()) {
        showFormError("form.errorValidation");
        form.reportValidity();
        return;
      }

      const fd = new FormData(form);
      const fields = {
        name: (fd.get("name") || "").toString().trim(),
        company: (fd.get("company") || "").toString().trim(),
        email: (fd.get("email") || "").toString().trim(),
        phone: (fd.get("phone") || "").toString().trim(),
        message: (fd.get("message") || "").toString().trim(),
      };
      const trimmedRequired = [fields.name, fields.email, fields.message];
      let hasEmptyRequired = false;
      trimmedRequired.forEach((value, index) => {
        if (value) return;
        requiredControls[index].setCustomValidity(dict["form.errorRequired"]);
        requiredControls[index].setAttribute("aria-invalid", "true");
        hasEmptyRequired = true;
      });
      if (hasEmptyRequired) {
        showFormError("form.errorRequired");
        form.reportValidity();
        return;
      }
      if (!hasValidCaptchaClientKey) {
        showFormError("form.errorCaptchaNotConfigured");
        return;
      }
      if (!captchaToken || captchaState !== "success") {
        const captchaErrorKey = captchaState === "error"
          ? "form.errorCaptcha"
          : captchaState === "expired" ? "form.errorCaptchaExpired" : "form.errorCaptchaRequired";
        showFormError(captchaErrorKey);
        return;
      }

      if (!currentAttempt) {
        const payload = {
          fields,
          captcha_token: captchaToken,
          consent: { accepted: true, policy_version: POLICY_VERSION, locale: currentLocale() },
        };
        try {
          currentAttempt = {
            key: uuidv4(),
            token: captchaToken,
            payload,
            body: JSON.stringify(payload),
          };
        } catch (_) {
          showFormError("form.errorCrypto");
          return;
        }
      }
      const attempt = currentAttempt;
      setSubmitting(true);
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), FORM_TIMEOUT_MS);

      try {
        const response = await fetch(FORM_ENDPOINT, {
          method: "POST",
          headers: { "Content-Type": "application/json", "Idempotency-Key": attempt.key },
          body: attempt.body,
          signal: controller.signal,
        });
        if (response.status === 202) {
          showFormSuccess("form.successProcessing", { seconds: retryAfterSeconds(response, 5) });
          return;
        }
        if (!response.ok || response.status !== 200) {
          const httpError = new Error(`HTTP ${response.status}`);
          httpError.name = "HttpError";
          httpError.status = response.status;
          httpError.code = await responseCode(response);
          httpError.retryAfter = retryAfterSeconds(response, response.status === 429 ? 60 : 5);
          throw httpError;
        }
        form.reset();
        invalidateAttempt();
        showFormSuccess("form.success");
      } catch (error) {
        if (error.name === "AbortError") {
          showFormError("form.errorTimeout");
        } else if (error.name !== "HttpError") {
          showFormError("form.errorNetwork");
        } else if (error.status === 429) {
          showFormError("form.errorRateLimit", { seconds: error.retryAfter });
        } else if (error.status === 503) {
          showFormError("form.errorRetryable", { seconds: error.retryAfter });
        } else if (error.code === "invalid_policy_version") {
          invalidateAttempt();
          showFormError("form.errorPolicyUpdate");
        } else if (["captcha_failed", "captcha_expired", "invalid_captcha_token"].includes(error.code)) {
          invalidateAttempt();
          captchaState = "expired";
          showFormError("form.errorCaptchaExpired");
        } else if (error.status === 409) {
          invalidateAttempt();
          showFormError("form.errorConflict");
        } else {
          showFormError("form.errorServer");
        }
      } finally {
        clearTimeout(timeoutId);
        setSubmitting(false);
      }
    });

    loadCaptcha();
  }
});
