from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from validate_edge_config import (
    ConfigError,
    OPENAPI_REL,
    POLICY_REL,
    load_json,
    validate_bundle,
)


REPO_ROOT = Path(__file__).resolve().parents[3]


class EdgeConfigValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        for relative in (OPENAPI_REL, POLICY_REL):
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / relative, target)
        self.openapi = load_json(self.root / OPENAPI_REL)
        self.policy = load_json(self.root / POLICY_REL)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def write_json(self, relative: Path, value: dict) -> None:
        (self.root / relative).write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def assert_invalid(self, relative: Path, value: dict, message_part: str) -> None:
        self.write_json(relative, value)
        with self.assertRaisesRegex(ConfigError, message_part):
            validate_bundle(self.root)

    def test_valid_bundle(self) -> None:
        result = validate_bundle(self.root)
        self.assertEqual(result["arl_rules"], 2)

    def test_real_function_id_cannot_replace_placeholder(self) -> None:
        changed = copy.deepcopy(self.openapi)
        changed["paths"]["/v1/leads"]["post"]["x-yc-apigateway-integration"]["function_id"] = "d4ci1234567890123456"
        self.assert_invalid(OPENAPI_REL, changed, "private TEST payload 2.0 with placeholders")

    def test_production_endpoint_is_rejected(self) -> None:
        changed = copy.deepcopy(self.openapi)
        changed["info"]["x-test-note"] = "https://promakers.pro"
        self.assert_invalid(OPENAPI_REL, changed, "Production or routable endpoint")

    def test_deprecated_gateway_rate_limit_is_rejected(self) -> None:
        changed = copy.deepcopy(self.openapi)
        changed["x-yc-apigateway-rate-limit"] = {"allRequests": {"rps": 1}}
        self.assert_invalid(OPENAPI_REL, changed, "Deprecated API Gateway rate-limit")

    def test_payload_2_is_mandatory_for_both_operations(self) -> None:
        changed = copy.deepcopy(self.openapi)
        changed["paths"]["/v1/leads"]["options"]["x-yc-apigateway-integration"]["payload_format_version"] = "1.0"
        self.assert_invalid(OPENAPI_REL, changed, "private TEST payload 2.0")

    def test_private_invocation_service_account_is_mandatory(self) -> None:
        changed = copy.deepcopy(self.openapi)
        del changed["paths"]["/v1/leads"]["post"]["x-yc-apigateway-integration"]["service_account_id"]
        self.assert_invalid(OPENAPI_REL, changed, "private TEST payload 2.0")

    def test_trusted_source_ip_contract_is_mandatory(self) -> None:
        changed = copy.deepcopy(self.openapi)
        changed["x-promakers-test-only"]["trusted_source_ip"] = "headers.x-forwarded-for"
        self.assert_invalid(OPENAPI_REL, changed, "trusted requestContext.http.sourceIp")

    def test_arl_captcha_action_is_rejected(self) -> None:
        changed = copy.deepcopy(self.policy)
        changed["rules"][1]["on_exceed"]["action"] = "SEND_TO_CAPTCHA"
        self.assert_invalid(POLICY_REL, changed, "Per-IP ARL must temporarily block")

    def test_only_post_is_counted_by_arl(self) -> None:
        changed = copy.deepcopy(self.policy)
        changed["rules"][0]["traffic"] = {"http_method": "ALL"}
        self.assert_invalid(POLICY_REL, changed, "Global ARL must count only POST")

    def test_post_content_type_is_json_only(self) -> None:
        changed = copy.deepcopy(self.openapi)
        content = changed["paths"]["/v1/leads"]["post"]["requestBody"]["content"]
        content["text/plain"] = content["application/json"]
        self.assert_invalid(OPENAPI_REL, changed, "only application/json")


if __name__ == "__main__":
    unittest.main()
