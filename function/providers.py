"""Small HTTP providers. External response text is never exposed or logged."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from diagnostics import technical_exception


SMARTCAPTCHA_URL = "https://smartcaptcha.cloud.yandex.ru/validate"
LARK_TOKEN_URL = "https://open.larksuite.com/open-apis/auth/v3/tenant_access_token/internal"
LARK_RECORDS_URL = (
    "https://open.larksuite.com/open-apis/bitable/v1/apps/"
    "{app_token}/tables/{table_id}/records"
)


class CaptchaUnavailable(Exception):
    pass


class CaptchaValidationFailed(Exception):
    pass


class LarkError(Exception):
    pass


class IndeterminateLarkError(LarkError):
    """The request was sent, but the create outcome is unknown."""


def _read_json(response: Any) -> tuple[int, dict[str, Any]]:
    status = int(response.getcode())
    raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("oversized provider response")
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("invalid provider response")
    return status, value


class SmartCaptchaProvider:
    def __init__(
        self,
        secret: str,
        expected_host: str,
        timeout: float = 5.0,
        opener: Callable[..., Any] = urllib.request.urlopen,
    ):
        self.secret = secret
        self.expected_host = expected_host
        self.timeout = timeout
        self.opener = opener

    def validate(self, token: str, source_ip: str) -> None:
        data = urllib.parse.urlencode(
            {"secret": self.secret, "token": token, "ip": source_ip}
        ).encode("ascii")
        request = urllib.request.Request(
            SMARTCAPTCHA_URL,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status, payload = _read_json(response)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, socket.timeout):
            raise CaptchaUnavailable() from None
        except (ValueError, TypeError, UnicodeError, json.JSONDecodeError) as error:
            technical_exception("captcha_response_parse_failed", error)
            raise CaptchaUnavailable() from None
        if status != 200:
            raise CaptchaUnavailable()
        if payload.get("status") != "ok":
            raise CaptchaValidationFailed()
        host = payload.get("host")
        if not isinstance(host, str) or not host or host != self.expected_host:
            raise CaptchaValidationFailed()


class LarkProvider:
    def __init__(
        self,
        app_id: str,
        app_secret: str,
        app_token: str,
        table_id: str,
        timeout: float = 8.0,
        opener: Callable[..., Any] = urllib.request.urlopen,
        clock: Callable[[], float] = time.time,
    ):
        self.app_id = app_id
        self.app_secret = app_secret
        self.app_token = app_token
        self.table_id = table_id
        self.timeout = timeout
        self.opener = opener
        self.clock = clock
        self._token = ""
        self._token_expires_at = 0.0
        self._lock = threading.Lock()

    def _post_json(self, url: str, payload: dict[str, Any], bearer: str = "", sent_create: bool = False) -> dict[str, Any]:
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status, data = _read_json(response)
        except urllib.error.HTTPError as error:
            if sent_create and (error.code == 429 or error.code >= 500):
                raise IndeterminateLarkError() from None
            raise LarkError() from None
        except (urllib.error.URLError, TimeoutError, socket.timeout):
            if sent_create:
                raise IndeterminateLarkError() from None
            raise LarkError() from None
        except (ValueError, TypeError, UnicodeError, json.JSONDecodeError) as error:
            technical_exception("lark_response_parse_failed", error)
            if sent_create:
                raise IndeterminateLarkError() from None
            raise LarkError() from None
        if status != 200:
            if sent_create and status >= 500:
                raise IndeterminateLarkError()
            raise LarkError()
        if data.get("code") != 0:
            raise LarkError()
        return data

    def _tenant_token(self) -> str:
        now = self.clock()
        if self._token and now < self._token_expires_at - 60:
            return self._token
        with self._lock:
            now = self.clock()
            if self._token and now < self._token_expires_at - 60:
                return self._token
            data = self._post_json(
                LARK_TOKEN_URL, {"app_id": self.app_id, "app_secret": self.app_secret}
            )
            token = data.get("tenant_access_token")
            if not isinstance(token, str) or not token:
                raise LarkError()
            expire = data.get("expire", 7200)
            if not isinstance(expire, (int, float)) or expire <= 120:
                raise LarkError()
            self._token = token
            self._token_expires_at = now + expire
            return token

    def create_record(self, fields: dict[str, Any], client_token: str) -> str:
        token = self._tenant_token()
        base = LARK_RECORDS_URL.format(app_token=self.app_token, table_id=self.table_id)
        url = f"{base}?{urllib.parse.urlencode({'client_token': client_token})}"
        data = self._post_json(url, {"fields": fields}, bearer=token, sent_create=True)
        record = data.get("data", {}).get("record", {})
        record_id = record.get("record_id") if isinstance(record, dict) else None
        if not isinstance(record_id, str) or not record_id:
            raise IndeterminateLarkError()
        return record_id


class CompositeNotifier:
    def __init__(self, targets: list[Any]):
        self.targets = targets

    def notify(self, technical: dict[str, str]) -> None:
        for target in self.targets:
            try:
                target.notify(technical)
            except Exception as error:
                technical_exception("notification_target_failed", error)


class WebhookNotifier:
    """Sends only lead UUID, source and UTC timestamp to a configured webhook."""

    def __init__(self, url: str, timeout: float = 3.0, opener: Callable[..., Any] = urllib.request.urlopen):
        self.url = url
        self.timeout = timeout
        self.opener = opener

    def notify(self, technical: dict[str, str]) -> None:
        allowed = {key: technical[key] for key in ("lead_id", "source", "created_at_utc")}
        text = json.dumps(allowed, ensure_ascii=False, separators=(",", ":"))
        payload = {"msg_type": "text", "content": {"text": text}}
        request = urllib.request.Request(
            self.url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with self.opener(request, timeout=self.timeout) as response:
            response.read(1024)


class TelegramNotifier:
    def __init__(self, bot_token: str, chat_id: str, timeout: float = 3.0, opener: Callable[..., Any] = urllib.request.urlopen):
        self.url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        self.chat_id = chat_id
        self.timeout = timeout
        self.opener = opener

    def notify(self, technical: dict[str, str]) -> None:
        allowed = {key: technical[key] for key in ("lead_id", "source", "created_at_utc")}
        payload = {
            "chat_id": self.chat_id,
            "text": json.dumps(allowed, ensure_ascii=False, separators=(",", ":")),
        }
        request = urllib.request.Request(
            self.url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with self.opener(request, timeout=self.timeout) as response:
            response.read(1024)
