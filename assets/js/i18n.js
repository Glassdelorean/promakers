/* ============================================================
   ProMakers — i18n (RU / EN / ZH)
   Перевод хранится в одном словаре; переключение — через
   data-i18n атрибуты в разметке, выбор сохраняется в localStorage.
   ============================================================ */

const I18N = {
  ru: {
    "nav.products": "Продукты",
    "nav.industries": "Компетенции",
    "nav.contact": "Контакты",
    "nav.cta": "Получить консультацию",

    "hero.badge": "IT-консалтинг · Разработка · Инфраструктура",
    "hero.title": "Экспертный IT-консалтинг и цифровая трансформация",
    "hero.subtitle": "Предоставляем полный спектр консалтинговых услуг: от глубокого аудита текущих процессов до построения сложной микросервисной архитектуры и выстраивания отказоустойчивой инфраструктуры.",
    "hero.cta": "Получить консультацию",
    "hero.cta2": "Наши продукты",

    "stats.1.label": "Профильных экспертов в штате",
    "stats.2.label": "Лет суммарного опыта в индустрии",
    "stats.3.label": "Сопровождение проектов любого масштаба",

    "products.eyebrow": "Что мы делаем",
    "products.title": "Наши продукты",
    "products.1.title": "Финансовое обоснование и моделирование P&L",
    "products.1.text": "Комплексная финансовая оценка проекта, позволяющая проверить его прибыльность до инвестирования. Включает прогнозирование выручки, детализацию операционных расходов (OPEX) и капитальных затрат (CAPEX), расчёт юнит-экономики, а также динамическую многолетнюю модель отчёта о прибылях и убытках (P&L).",

    "products.2.title": "Эффективность процессов и операционный аудит",
    "products.2.text": "Сквозная оценка операционных процессов для повышения производительности и снижения затрат. Мы выявляем скрытые неэффективности и предоставляем практическую дорожную карту внедрения инструментов отслеживания, автоматизации и управленческих дашбордов.",

    "products.3.title": "ИТ-инфраструктура, облачные решения и кибербезопасность под ключ",
    "products.3.text": "Полное развёртывание надёжной и безопасной ИТ-основы для вашего бизнеса. Включает офисное оборудование, построение сетей, проектирование серверной архитектуры, интеграцию облачных ресурсов и центров обработки данных, а также комплексную систему кибербезопасности.",

    "products.4.title": "Корпоративная архитектура и выбор программного обеспечения",
    "products.4.text": "Стратегическое проектирование масштабируемого единого ИТ-ландшафта в соответствии с целями вашего бизнеса. Включает целевую архитектуру систем, карту интеграций, независимую оценку поставщиков и подбор оптимального программного обеспечения, чтобы предотвратить формирование дорогостоящих изолированных ИТ-контуров.",

    "products.5.title": "Внедрение и интеграция систем, обеспечение качества",
    "products.5.text": "Полный цикл развёртывания, настройки и тестирования выбранного программного обеспечения, инструментов отслеживания и BI-дашбордов. Включает интеграции через API, миграцию данных, приёмочное тестирование пользователями (UAT), а также обучение и адаптацию команды для плавного запуска в эксплуатацию без сбоев.",

    "products.6.title": "Выход на рынок и запуск ИТ под ключ",
    "products.6.text": "Ваш надёжный локальный партнёр для запуска и масштабирования бизнеса в России. Мы последовательно сопровождаем иностранные компании от финансовой стратегии до практического запуска: проверяем экономическую состоятельность модели P&L, выстраиваем рабочие процессы, развёртываем ИТ- и облачную инфраструктуру и систему кибербезопасности под ключ, проектируем корпоративную архитектуру, а также внедряем, интегрируем и тестируем бизнес-системы.",

    "industries.eyebrow": "Где мы сильны",
    "industries.title": "Отраслевые компетенции",

    "industries.1.title": "Финтех и Банковский сектор",
    "industries.1.text": "Глубокая экспертиза в проектировании межбанковских расчетов, систем дистанционного банковского обслуживания (ДБО), расчетных модулей (СБП, цифровой рубль) и запуске современных платежных инструментов.",

    "industries.2.title": "Госплатформы и Цифровизация",
    "industries.2.text": "Практический опыт методологического сопровождения проектов на платформе ГосТех / ГосОблако, а также проектирования сложных информационных систем для министерств и ведомств.",

    "industries.3.title": "Международный консалтинг",
    "industries.3.text": "Методологическая поддержка международных интеграционных проектов, включая сопровождение процессов открытия зарубежных филиалов и дочерних банков (в т.ч. в КНР).",

    "contact.eyebrow": "Свяжитесь с нами",
    "contact.title": "Заказать IT-аудит и консалтинг",
    "contact.text": "Оставьте заявку — эксперт свяжется с вами в течение рабочего дня, проведет первичный разбор задачи и предложит план действий.",
    "contact.emailLabel": "Почта для заявок",
    "contact.siteLabel": "Сайт",
    "contact.qrCaption": "Наведите камеру, чтобы открыть сайт",

    "form.name": "Имя",
    "form.namePh": "Как к вам обращаться",
    "form.company": "Компания",
    "form.companyPh": "Название организации",
    "form.optional": "(необязательно)",
    "form.email": "E-mail",
    "form.phone": "Телефон",
    "form.phonePh": "+7 (___) ___-__-__",
    "form.message": "Задача",
    "form.messagePh": "Опишите вашу задачу",
    "form.submit": "Отправить заявку",
    "form.sending": "Отправляем…",
    "form.consentBefore": "Я соглашаюсь на обработку моих персональных данных и их возможную трансграничную передачу согласно",
    "form.consentAfter": ".",
    "form.policyLink": "политике обработки персональных данных",
    "form.success": "Заявка отправлена! Мы свяжемся с вами в ближайшее время.",
    "form.successProcessing": "Заявка уже обрабатывается. Повторите попытку через {seconds} сек., чтобы получить результат.",
    "form.error": "Не удалось отправить заявку. Попробуйте ещё раз или напишите на info@promakers.pro.",
    "form.errorValidation": "Проверьте обязательные поля и корректность адреса электронной почты.",
    "form.errorRequired": "Заполните имя, e-mail и задачу. Поля не могут состоять только из пробелов.",
    "form.errorConsentRequired": "Подтвердите согласие на обработку персональных данных и возможную трансграничную передачу.",
    "form.errorCaptchaRequired": "Пройдите проверку SmartCaptcha перед отправкой заявки.",
    "form.errorCaptchaExpired": "Срок проверки SmartCaptcha истёк. Пройдите проверку ещё раз.",
    "form.errorCaptcha": "SmartCaptcha временно недоступна или завершилась с ошибкой. Повторите проверку.",
    "form.errorCaptchaNotConfigured": "Отправка формы не настроена: отсутствует публичный ключ SmartCaptcha. Напишите на info@promakers.pro.",
    "form.errorCrypto": "Браузер не поддерживает безопасную генерацию идентификатора запроса. Обновите браузер или напишите на info@promakers.pro.",
    "form.errorNetwork": "Не удалось связаться с сервером. Проверьте интернет-соединение и повторите попытку с теми же данными.",
    "form.errorTimeout": "Сервер не ответил вовремя. Повторите попытку с теми же данными или напишите на info@promakers.pro.",
    "form.errorServer": "Сервер временно не принимает заявки. Попробуйте позже или напишите на info@promakers.pro.",
    "form.errorRateLimit": "Превышен лимит попыток. Повторите отправку через {seconds} сек.",
    "form.errorRetryable": "Сервис временно недоступен. Повторите отправку с теми же данными через {seconds} сек.",
    "form.errorConflict": "Этот запрос конфликтует с предыдущей попыткой. Измените данные или пройдите CAPTCHA заново.",
    "form.errorPolicyUpdate": "Политика обработки данных обновилась. Откройте политику, подтвердите согласие повторно и обновите страницу перед отправкой.",

    "footer.tagline": "Проектируем цифровое будущее бизнеса",
    "footer.rights": "Все права защищены.",
    "footer.policy": "Политика обработки персональных данных",

    "_meta.title": "ProMakers — Экспертный IT-консалтинг и цифровая трансформация",
    "_meta.description": "Полный спектр IT-консалтинговых услуг: AI-трансформация, импортозамещение, архитектура, DevOps, АБС ЦФТ."
  },

  en: {
    "nav.products": "Products",
    "nav.industries": "Expertise",
    "nav.contact": "Contact",
    "nav.cta": "Get a consultation",

    "hero.badge": "IT Consulting · Engineering · Infrastructure",
    "hero.title": "Expert IT consulting and digital transformation",
    "hero.subtitle": "We provide a full range of consulting services: from in-depth audits of your current processes to designing complex microservice architectures and building fault-tolerant infrastructure.",
    "hero.cta": "Get a consultation",
    "hero.cta2": "Our Products",

    "stats.1.label": "Dedicated domain experts on staff",
    "stats.2.label": "Combined years of industry experience",
    "stats.3.label": "End-to-end delivery of projects of any scale",

    "products.eyebrow": "What we do",
    "products.title": "Our Products",
    "products.1.title": "Financial Feasibility Study & P&L Modeling",
    "products.1.text": "Comprehensive financial evaluation of your project to validate profitability before you invest. Includes revenue forecasting, OPEX/CAPEX breakdown, unit economics, and a dynamic multi-year Profit & Loss (P&L) model.",

    "products.2.title": "Process Efficiency & Operational Audit",
    "products.2.text": "End-to-end evaluation of your operational workflows to boost productivity and reduce costs. We uncover hidden inefficiencies and provide an actionable roadmap for implementing trackers, automations, and executive dashboards.",

    "products.3.title": "Turnkey IT Infrastructure, Cloud & Cybersecurity Setup",
    "products.3.text": "Complete deployment of a reliable and secure IT foundation for your business. Includes office hardware, networking, server architecture, cloud & data center integration, and end-to-end cybersecurity protection.",

    "products.4.title": "Enterprise Architecture & Software Selection",
    "products.4.text": "Strategic design of a scalable, unified IT landscape aligned with your business goals. Includes target system architecture, integration mapping, unbiased vendor evaluation, and optimal software selection to prevent costly tech silos.",

    "products.5.title": "System Implementation, Integration & QA",
    "products.5.text": "End-to-end deployment, configuration, and testing of your selected software, trackers, and BI dashboards. Includes API integrations, data migration, User Acceptance Testing (UAT), and team onboarding to ensure a smooth, bug-free go-live.",

    "products.6.title": "End-to-End Market Entry & IT Launch",
    "products.6.text": "Your trusted local partner for launching and scaling operations in Russia. We guide foreign businesses step by step from financial strategy to on-the-ground execution: validating P&L feasibility, structuring workflows, deploying turnkey IT, cloud, and cybersecurity infrastructure, designing enterprise architecture, and implementing, integrating, and testing business systems.",

    "industries.eyebrow": "Where we excel",
    "industries.title": "Industry expertise",

    "industries.1.title": "Fintech and banking",
    "industries.1.text": "Deep expertise in designing interbank settlement systems, remote banking platforms (RBS), payment modules (SBP instant payments, digital ruble) and launching modern payment instruments.",

    "industries.2.title": "GovTech platforms and digitalization",
    "industries.2.text": "Hands-on experience in methodological support of projects on the GosTech / GosCloud platform, as well as designing complex information systems for ministries and government agencies.",

    "industries.3.title": "International consulting",
    "industries.3.text": "Methodological support for international integration projects, including opening foreign branches and subsidiary banks (including in the PRC).",

    "contact.eyebrow": "Get in touch",
    "contact.title": "Request an IT audit and consulting",
    "contact.text": "Leave a request — an expert will contact you within one business day, review your task and propose an action plan.",
    "contact.emailLabel": "Email for requests",
    "contact.siteLabel": "Website",
    "contact.qrCaption": "Point your camera to open the website",

    "form.name": "Name",
    "form.namePh": "How should we address you",
    "form.company": "Company",
    "form.companyPh": "Organization name",
    "form.optional": "(optional)",
    "form.email": "E-mail",
    "form.phone": "Phone",
    "form.phonePh": "+1 (___) ___-____",
    "form.message": "Your task",
    "form.messagePh": "Describe your task",
    "form.submit": "Send request",
    "form.sending": "Sending…",
    "form.consentBefore": "I consent to the processing of my personal data and its possible cross-border transfer under the",
    "form.consentAfter": ".",
    "form.policyLink": "Personal Data Processing Policy",
    "form.success": "Request sent! We will contact you shortly.",
    "form.successProcessing": "Your request is already being processed. Retry in {seconds} seconds to obtain the result.",
    "form.error": "We could not send your request. Please try again or email info@promakers.pro.",
    "form.errorValidation": "Check the required fields and make sure the email address is valid.",
    "form.errorRequired": "Enter your name, email and task. Fields cannot contain only whitespace.",
    "form.errorConsentRequired": "Confirm your consent to personal data processing and possible cross-border transfer.",
    "form.errorCaptchaRequired": "Complete SmartCaptcha before sending your request.",
    "form.errorCaptchaExpired": "SmartCaptcha verification has expired. Please complete it again.",
    "form.errorCaptcha": "SmartCaptcha is temporarily unavailable or failed. Please retry the verification.",
    "form.errorCaptchaNotConfigured": "The form is not configured: the public SmartCaptcha key is missing. Email info@promakers.pro.",
    "form.errorCrypto": "Your browser cannot securely generate a request identifier. Update your browser or email info@promakers.pro.",
    "form.errorNetwork": "Could not reach the server. Check your connection and retry with the same data.",
    "form.errorTimeout": "The server did not respond in time. Retry with the same data or email info@promakers.pro.",
    "form.errorServer": "The server cannot accept requests right now. Try again later or email info@promakers.pro.",
    "form.errorRateLimit": "Too many attempts. Retry in {seconds} seconds.",
    "form.errorRetryable": "The service is temporarily unavailable. Retry with the same data in {seconds} seconds.",
    "form.errorConflict": "This request conflicts with an earlier attempt. Change the data or complete CAPTCHA again.",
    "form.errorPolicyUpdate": "The data policy has changed. Review it, confirm consent again and reload the page before submitting.",

    "footer.tagline": "Designing the digital future of business",
    "footer.rights": "All rights reserved.",
    "footer.policy": "Personal Data Processing Policy",

    "_meta.title": "ProMakers — Expert IT Consulting and Digital Transformation",
    "_meta.description": "Full-range IT consulting: AI transformation, technology substitution, architecture, DevOps, CFT banking systems."
  },

  zh: {
    "nav.products": "产品",
    "nav.industries": "专业能力",
    "nav.contact": "联系我们",
    "nav.cta": "获取咨询",

    "hero.badge": "IT 咨询 · 研发 · 基础设施",
    "hero.title": "专业的 IT 咨询与数字化转型",
    "hero.subtitle": "我们提供全方位的咨询服务：从对现有流程的深入审计，到复杂微服务架构的设计以及高可用基础设施的搭建。",
    "hero.cta": "获取咨询",
    "hero.cta2": "我们的产品",

    "stats.1.label": "专职领域专家",
    "stats.2.label": "行业累计经验（年）",
    "stats.3.label": "端到端承接任意规模的项目",

    "products.eyebrow": "我们的业务",
    "products.title": "我们的产品",
    "products.1.title": "财务可行性研究与损益（P&L）建模",
    "products.1.text": "对您的项目进行全面财务评估，在投资前验证其盈利能力。服务包括收入预测、运营支出（OPEX）与资本支出（CAPEX）明细、单位经济效益分析，以及动态的多年期损益（P&L）模型。",

    "products.2.title": "流程效率与运营审计",
    "products.2.text": "对您的运营流程进行端到端评估，以提高生产效率并降低成本。我们将发现隐藏的效率问题，并提供可执行的实施路线图，帮助您部署业务跟踪工具、自动化系统和管理层数据看板。",

    "products.3.title": "IT 基础设施、云服务与网络安全一站式部署",
    "products.3.text": "为您的企业全面部署可靠、安全的 IT 基础架构。服务包括办公硬件、网络建设、服务器架构设计、云服务与数据中心集成，以及全方位的网络安全防护。",

    "products.4.title": "企业架构与软件选型",
    "products.4.text": "根据您的业务目标，战略性设计可扩展、统一的 IT 技术体系。服务包括目标系统架构、系统集成关系图、公正的供应商评估和最佳软件选型，避免形成高成本的技术孤岛。",

    "products.5.title": "系统实施、集成与质量保障",
    "products.5.text": "对所选软件、业务跟踪工具和 BI 数据看板进行端到端部署、配置与测试。服务包括 API 集成、数据迁移、用户验收测试（UAT），以及团队培训与使用辅导，确保系统平稳、无故障上线。",

    "products.6.title": "一站式市场进入与 IT 落地",
    "products.6.text": "我们是您值得信赖的本地合作伙伴，助力您在俄罗斯启动并扩展业务。我们为外国企业提供从财务战略到实地执行的分步指导：验证损益（P&L）可行性、梳理业务流程、一站式部署 IT、云服务与网络安全基础设施、设计企业架构，并实施、集成和测试业务系统。",

    "industries.eyebrow": "我们的优势领域",
    "industries.title": "行业专业能力",

    "industries.1.title": "金融科技与银行业",
    "industries.1.text": "在银行间结算系统、远程银行服务系统（ДБО）、支付模块（СБП 快速支付系统、数字卢布）设计以及现代支付工具上线方面拥有深厚经验。",

    "industries.2.title": "政务平台与数字化",
    "industries.2.text": "在 ГосТех / ГосОблако 平台上为项目提供方法论支持的实践经验，以及为各部委和政府部门设计复杂信息系统的经验。",

    "industries.3.title": "国际咨询",
    "industries.3.text": "为国际集成项目提供方法论支持，包括协助开设海外分行及子银行（包括在中国）。",

    "contact.eyebrow": "联系我们",
    "contact.title": "预约 IT 审计与咨询",
    "contact.text": "提交需求后，专家将在一个工作日内与您联系，对任务进行初步分析并提出行动方案。",
    "contact.emailLabel": "需求邮箱",
    "contact.siteLabel": "网站",
    "contact.qrCaption": "扫描二维码访问网站",

    "form.name": "姓名",
    "form.namePh": "如何称呼您",
    "form.company": "公司",
    "form.companyPh": "组织名称",
    "form.optional": "(选填)",
    "form.email": "电子邮箱",
    "form.phone": "电话",
    "form.phonePh": "+86 ___ ____ ____",
    "form.message": "您的需求",
    "form.messagePh": "请描述您的需求",
    "form.submit": "提交需求",
    "form.sending": "正在提交…",
    "form.consentBefore": "我同意按照",
    "form.consentAfter": "处理我的个人数据，并同意可能的跨境传输。",
    "form.policyLink": "《个人数据处理政策》",
    "form.success": "需求已提交！我们将尽快与您联系。",
    "form.successProcessing": "需求正在处理中。请在 {seconds} 秒后重试以获取结果。",
    "form.error": "需求提交失败。请重试或发送邮件至 info@promakers.pro。",
    "form.errorValidation": "请检查必填字段，并确认电子邮箱地址格式正确。",
    "form.errorRequired": "请填写姓名、电子邮箱和需求。字段不能只包含空格。",
    "form.errorConsentRequired": "请确认您同意个人数据处理及可能的跨境传输。",
    "form.errorCaptchaRequired": "请先完成 SmartCaptcha 验证，再提交需求。",
    "form.errorCaptchaExpired": "SmartCaptcha 验证已过期，请重新完成验证。",
    "form.errorCaptcha": "SmartCaptcha 暂时不可用或发生错误，请重新验证。",
    "form.errorCaptchaNotConfigured": "表单尚未配置公开 SmartCaptcha 密钥。请发送邮件至 info@promakers.pro。",
    "form.errorCrypto": "浏览器无法安全生成请求标识符。请更新浏览器或发送邮件至 info@promakers.pro。",
    "form.errorNetwork": "无法连接服务器。请检查网络连接，并使用相同数据重试。",
    "form.errorTimeout": "服务器未能及时响应。请使用相同数据重试，或发送邮件至 info@promakers.pro。",
    "form.errorServer": "服务器暂时无法接收需求。请稍后重试或发送邮件至 info@promakers.pro。",
    "form.errorRateLimit": "尝试次数过多，请在 {seconds} 秒后重试。",
    "form.errorRetryable": "服务暂时不可用，请在 {seconds} 秒后使用相同数据重试。",
    "form.errorConflict": "此请求与之前的尝试冲突。请修改数据或重新完成 CAPTCHA。",
    "form.errorPolicyUpdate": "数据政策已更新。请查阅政策、重新确认同意并刷新页面后再提交。",

    "footer.tagline": "为企业设计数字未来",
    "footer.rights": "版权所有。",
    "footer.policy": "个人数据处理政策",

    "_meta.title": "ProMakers — 专业的 IT 咨询与数字化转型",
    "_meta.description": "全方位 IT 咨询服务：AI 转型、技术栈替代、架构设计、DevOps、CFT 银行系统。"
  }
};

/* ---------- Language switching ---------- */

const I18N_STORAGE_KEY = "promakers-lang";
const I18N_SUPPORTED = ["ru", "en", "zh"];

function i18nDetect() {
  const saved = localStorage.getItem(I18N_STORAGE_KEY);
  if (saved && I18N_SUPPORTED.includes(saved)) return saved;
  const nav = (navigator.language || "ru").slice(0, 2).toLowerCase();
  return I18N_SUPPORTED.includes(nav) ? nav : "ru";
}

function i18nApply(lang) {
  if (!I18N_SUPPORTED.includes(lang)) lang = "ru";
  const dict = I18N[lang];

  document.documentElement.lang = lang;
  window.PM_LANG = lang;
  document.title = dict["_meta.title"];
  const metaDesc = document.getElementById("meta-description");
  if (metaDesc) metaDesc.setAttribute("content", dict["_meta.description"]);

  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.getAttribute("data-i18n");
    if (dict[key] !== undefined) el.textContent = dict[key];
  });

  document.querySelectorAll("[data-i18n-ph]").forEach((el) => {
    const key = el.getAttribute("data-i18n-ph");
    if (dict[key] !== undefined) el.setAttribute("placeholder", dict[key]);
  });

  document.querySelectorAll(".lang-switch__btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.lang === lang);
  });

  localStorage.setItem(I18N_STORAGE_KEY, lang);
  document.dispatchEvent(new CustomEvent("langchange", { detail: { lang } }));
}

document.addEventListener("DOMContentLoaded", () => {
  i18nApply(i18nDetect());

  document.querySelectorAll(".lang-switch__btn").forEach((btn) => {
    btn.addEventListener("click", () => i18nApply(btn.dataset.lang));
  });
});
