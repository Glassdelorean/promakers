#!/usr/bin/env python3
"""Offline contract tests for non-destructive form smoke checks."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import smoke_test
from check_site import ConfigurationError


BASE_URL = "https://test.example.com"
ORIGIN = "https://test.example.com"
ENDPOINT = "https://d5d0000000000000000.apigw.yandexcloud.net/v1/leads"


class FormSmokeContractTests(unittest.TestCase):
    def run_fake_form(self, options_status: int, schema_status: int, allow_headers: str = "Content-Type, Idempotency-Key"):
        calls = []

        def fake_request(method, url, headers=None, data=None):
            calls.append({"method": method, "url": url, "headers": headers or {}, "data": data})
            if method == "OPTIONS":
                return options_status, {
                    "Access-Control-Allow-Origin": ORIGIN,
                    "Access-Control-Allow-Methods": "POST, OPTIONS",
                    "Access-Control-Allow-Headers": allow_headers,
                }, b""
            if data == b"{not-json":
                return 400, {}, b'{"ok":false}'
            if data == b'{"fields":{}}':
                return schema_status, {}, b'{"ok":false}'
            raise AssertionError(f"Unexpected smoke request: {method} {data!r}")

        with patch.object(smoke_test, "request", side_effect=fake_request):
            smoke_test.check_form_safety(BASE_URL, ENDPOINT)
        return calls

    def test_direct_function_and_gateway_response_variants(self) -> None:
        for options_status, schema_status in ((200, 422), (204, 400)):
            with self.subTest(options_status=options_status, schema_status=schema_status):
                calls = self.run_fake_form(options_status, schema_status)
                self.assertEqual([call["method"] for call in calls], ["OPTIONS", "POST", "POST"])
                self.assertEqual(calls[0]["headers"]["Access-Control-Request-Headers"], "content-type,idempotency-key")
                for call in calls[1:]:
                    self.assertEqual(
                        call["headers"]["Idempotency-Key"],
                        "123e4567-e89b-42d3-a456-426614174000",
                    )

    def test_missing_idempotency_cors_header_fails_closed(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "required request headers"):
            self.run_fake_form(204, 400, allow_headers="Content-Type")


if __name__ == "__main__":
    unittest.main()
