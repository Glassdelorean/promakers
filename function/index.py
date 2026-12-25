"""Yandex Cloud Function entry point: index.handler.

Cloud SDKs and provider construction are lazy so application logic remains
importable in offline tests without YDB, credentials, environment, or network.
"""

from __future__ import annotations

import os
import threading
import uuid

from application import Application, allowed_origin
from config import Config
from diagnostics import technical_exception
from models import StoreUnavailable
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


def _initialization_response(event, request_id, status, code, retry_after=None):
    try:
        origins = Config.from_env().origins
    except Exception:
        origins = {}
    return Application._response(
        status,
        {"ok": False, "code": code, "requestId": request_id},
        allowed_origin(event, origins),
        retry_after,
    )


def handler(event, context):
    request_id = str(uuid.uuid4())
    try:
        application = get_application()
    except StoreUnavailable as error:
        technical_exception("function_store_initialization_failed", error, request_id)
        return _initialization_response(event, request_id, 503, "store_unavailable", 5)
    except Exception as error:
        technical_exception("function_initialization_failed", error, request_id)
        return _initialization_response(event, request_id, 500, "internal_error")
    return application.handle(event, context)
