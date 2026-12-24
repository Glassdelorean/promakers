#!/usr/bin/env python3
"""Offline validation tests for reviewed test-only form endpoints."""

from __future__ import annotations

import unittest
from pathlib import Path

from check_site import ConfigurationError, load_config, validate_form_endpoint


ROOT = Path(__file__).resolve().parents[2]
DIRECT_TEST_ENDPOINT = "https://functions.yandexcloud.net/d4ci0000000000000000"
GATEWAY_TEST_ENDPOINT = "https://d5d0000000000000000.apigw.yandexcloud.net/v1/leads"


class FormEndpointValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(ROOT / "deploy" / "test-release.json")

    def test_reviewed_direct_test_trigger_is_allowed(self) -> None:
        self.assertEqual(validate_form_endpoint(DIRECT_TEST_ENDPOINT, self.config), DIRECT_TEST_ENDPOINT)

    def test_reviewed_api_gateway_route_is_allowed(self) -> None:
        self.assertEqual(validate_form_endpoint(GATEWAY_TEST_ENDPOINT, self.config), GATEWAY_TEST_ENDPOINT)

    def test_unreviewed_api_gateway_is_rejected(self) -> None:
        endpoint = "https://d5d1111111111111111.apigw.yandexcloud.net/v1/leads"
        with self.assertRaisesRegex(ConfigurationError, "reviewed test allowlist"):
            validate_form_endpoint(endpoint, self.config)

    def test_production_trigger_is_rejected(self) -> None:
        endpoint = self.config["forbidden_form_endpoints"][0]
        with self.assertRaisesRegex(ConfigurationError, "production form endpoint"):
            validate_form_endpoint(endpoint, self.config)

    def test_unexpected_api_gateway_path_is_rejected(self) -> None:
        endpoint = "https://d5d0000000000000000.apigw.yandexcloud.net/production"
        with self.assertRaisesRegex(ConfigurationError, "reviewed /v1/leads"):
            validate_form_endpoint(endpoint, self.config)


if __name__ == "__main__":
    unittest.main()
