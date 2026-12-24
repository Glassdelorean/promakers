from __future__ import annotations

import io
import json
import socket
import unittest
import urllib.error
import urllib.parse
import uuid

from fakes import FUNCTION  # noqa: F401 - configures function imports
from providers import (
    CaptchaUnavailable,
    CaptchaValidationFailed,
    IndeterminateLarkError,
    LarkError,
    LarkProvider,
    SmartCaptchaProvider,
    TelegramNotifier,
    WebhookNotifier,
)


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.status = status

    def getcode(self):
        return self.status

    def read(self, limit=-1):
        return self.payload if limit < 0 else self.payload[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Opener:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, request, timeout):
        self.calls.append((request, timeout))
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


class SmartCaptchaTests(unittest.TestCase):
    def provider(self, results):
        opener = Opener(results)
        return SmartCaptchaProvider("secret", "promakers.pro", opener=opener), opener

    def test_success_posts_secret_token_and_gateway_ip(self):
        provider, opener = self.provider([FakeResponse({"status": "ok", "host": "promakers.pro"})])
        provider.validate("raw-token", "203.0.113.5")
        request, _ = opener.calls[0]
        form = urllib.parse.parse_qs(request.data.decode())
        self.assertEqual({"secret": ["secret"], "token": ["raw-token"], "ip": ["203.0.113.5"]}, form)
        self.assertEqual("https://smartcaptcha.cloud.yandex.ru/validate", request.full_url)

    def test_failed_status_is_rejected(self):
        provider, _ = self.provider([FakeResponse({"status": "failed", "message": "Invalid or expired Token"})])
        with self.assertRaises(CaptchaValidationFailed):
            provider.validate("token", "203.0.113.5")

    def test_missing_or_wrong_host_is_rejected(self):
        for payload in [{"status": "ok"}, {"status": "ok", "host": "attacker.example"}, {"status": "ok", "host": ""}]:
            with self.subTest(payload=payload):
                provider, _ = self.provider([FakeResponse(payload)])
                with self.assertRaises(CaptchaValidationFailed):
                    provider.validate("token", "203.0.113.5")

    def test_non_200_and_http_error_are_unavailable(self):
        for result in [FakeResponse({"status": "ok", "host": "promakers.pro"}, 500), urllib.error.HTTPError("url", 500, "error", {}, io.BytesIO())]:
            with self.subTest(result=result):
                provider, _ = self.provider([result])
                with self.assertRaises(CaptchaUnavailable):
                    provider.validate("token", "203.0.113.5")

    def test_timeout_and_connection_failure_are_unavailable(self):
        for error in [socket.timeout(), TimeoutError(), urllib.error.URLError("offline")]:
            with self.subTest(error=error):
                provider, _ = self.provider([error])
                with self.assertRaises(CaptchaUnavailable):
                    provider.validate("token", "203.0.113.5")

    def test_malformed_success_is_unavailable(self):
        for payload in [b"not-json", b"[]", b"{} trailing"]:
            with self.subTest(payload=payload):
                provider, _ = self.provider([FakeResponse(payload)])
                with self.assertLogs("promakers.form", level="ERROR") as logs:
                    with self.assertRaises(CaptchaUnavailable):
                        provider.validate("token", "203.0.113.5")
                self.assertNotIn(payload.decode(errors="ignore"), "\n".join(logs.output))


class LarkTests(unittest.TestCase):
    def auth(self, token="tenant-token"):
        return FakeResponse({"code": 0, "tenant_access_token": token, "expire": 7200})

    def created(self, record_id="record-1"):
        return FakeResponse({"code": 0, "data": {"record": {"record_id": record_id}}})

    def provider(self, results):
        opener = Opener(results)
        provider = LarkProvider("app-id", "app-secret", "app-token", "table-id", opener=opener)
        return provider, opener

    def test_create_uses_uuid_client_token_query_and_explicit_fields(self):
        provider, opener = self.provider([self.auth(), self.created()])
        key = str(uuid.uuid4())
        fields = {"name": "Иван", "lead_id": "lead"}
        self.assertEqual("record-1", provider.create_record(fields, key))
        create_request, _ = opener.calls[1]
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(create_request.full_url).query)
        self.assertEqual({"client_token": [key]}, query)
        self.assertEqual("Bearer tenant-token", create_request.headers["Authorization"])
        self.assertEqual({"fields": fields}, json.loads(create_request.data))

    def test_tenant_token_is_cached_in_container(self):
        provider, opener = self.provider([self.auth(), self.created("one"), self.created("two")])
        provider.create_record({}, str(uuid.uuid4()))
        provider.create_record({}, str(uuid.uuid4()))
        self.assertEqual(3, len(opener.calls))

    def test_create_timeout_is_indeterminate(self):
        provider, _ = self.provider([self.auth(), socket.timeout()])
        with self.assertRaises(IndeterminateLarkError):
            provider.create_record({}, str(uuid.uuid4()))

    def test_create_server_errors_are_indeterminate_client_errors_are_definite(self):
        for status, expected in [(500, IndeterminateLarkError), (429, IndeterminateLarkError), (400, LarkError)]:
            with self.subTest(status=status):
                error = urllib.error.HTTPError("url", status, "error", {}, io.BytesIO())
                provider, _ = self.provider([self.auth(), error])
                with self.assertRaises(expected):
                    provider.create_record({}, str(uuid.uuid4()))

    def test_auth_timeout_happens_before_create_and_is_definite(self):
        provider, _ = self.provider([socket.timeout()])
        with self.assertRaises(LarkError) as caught:
            provider.create_record({}, str(uuid.uuid4()))
        self.assertNotIsInstance(caught.exception, IndeterminateLarkError)

    def test_api_error_and_missing_record_id_do_not_escape_details(self):
        provider, _ = self.provider([self.auth(), FakeResponse({"code": 999, "msg": "secret"})])
        with self.assertRaises(LarkError) as caught:
            provider.create_record({}, str(uuid.uuid4()))
        self.assertEqual("", str(caught.exception))
        provider, _ = self.provider([self.auth(), FakeResponse({"code": 0, "data": {}})])
        with self.assertRaises(IndeterminateLarkError):
            provider.create_record({}, str(uuid.uuid4()))


class NotificationTests(unittest.TestCase):
    technical = {"lead_id": "lead-uuid", "source": "promakers.pro", "created_at_utc": "2027-01-01T00:00:00Z"}

    def test_lark_webhook_contains_only_technical_fields(self):
        opener = Opener([FakeResponse({})])
        WebhookNotifier("https://open.larksuite.com/open-apis/bot/v2/hook/test", opener=opener).notify(self.technical)
        request, _ = opener.calls[0]
        payload = json.loads(request.data)
        text = payload["content"]["text"]
        self.assertEqual(set(json.loads(text)), {"lead_id", "source", "created_at_utc"})
        self.assertNotIn("email", text)

    def test_telegram_contains_only_technical_fields(self):
        opener = Opener([FakeResponse({})])
        TelegramNotifier("token", "chat", opener=opener).notify(self.technical)
        request, _ = opener.calls[0]
        payload = json.loads(request.data)
        self.assertEqual("chat", payload["chat_id"])
        self.assertEqual(set(json.loads(payload["text"])), {"lead_id", "source", "created_at_utc"})


if __name__ == "__main__":
    unittest.main()
