"""Yandex Cloud Function entry point: index.handler.

Cloud SDKs and provider construction are lazy so application logic remains
importable in offline tests without YDB, credentials, environment, or network.
"""

from __future__ import annotations

import os
import threading

from application import Application
from config import Config
from providers import CompositeNotifier, LarkProvider, SmartCaptchaProvider, TelegramNotifier, WebhookNotifier


_lock = threading.Lock()
_application = None


def _required(env: dict[str, str], name: str) -> str:
    value = env.get(name, "")
    if not value:
        raise ValueError(f"missing required environment variable: {name}")
    return value


def build_application() -> Application:
    env = dict(os.environ)
    config = Config.from_env(env)
    from ydb_store import YDBStore

    store = YDBStore(
        endpoint=_required(env, "YDB_ENDPOINT"),
        database=_required(env, "YDB_DATABASE"),
    )
    captcha = SmartCaptchaProvider(
        secret=_required(env, "SMARTCAPTCHA_SERVER_SECRET"),
        expected_host=_required(env, "SMARTCAPTCHA_EXPECTED_HOST"),
    )
    lark = LarkProvider(
        app_id=_required(env, "LARK_APP_ID"),
        app_secret=_required(env, "LARK_APP_SECRET"),
        app_token=_required(env, "LARK_APP_TOKEN"),
        table_id=_required(env, "LARK_TABLE_ID"),
    )
    targets = []
    if env.get("LARK_WEBHOOK_URL"):
        targets.append(WebhookNotifier(env["LARK_WEBHOOK_URL"]))
    if env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID"):
        targets.append(TelegramNotifier(env["TELEGRAM_BOT_TOKEN"], env["TELEGRAM_CHAT_ID"]))
    return Application(config, store, captcha, lark, CompositeNotifier(targets))


def get_application() -> Application:
    global _application
    if _application is None:
        with _lock:
            if _application is None:
                _application = build_application()
    return _application


def handler(event, context):
    return get_application().handle(event, context)
