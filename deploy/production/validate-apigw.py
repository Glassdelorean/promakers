#!/usr/bin/env python3
"""Validate production API Gateway placeholders and security-critical integration fields."""

from __future__ import annotations

import json
from pathlib import Path

PATH = Path(__file__).with_name("apigw-openapi.json")
FUNCTION_ID = "d4eemdav1o4qg1teo5pd"
INVOKER_SA_ID = "ajeo0mjcbkt5bput08ge"
SWS_PLACEHOLDER = "__PROD_SWS_SECURITY_PROFILE_ID__"


def main() -> None:
    data = json.loads(PATH.read_text(encoding="utf-8"))
    serialized = json.dumps(data)
    for forbidden in (
        "__TEST_",
        "d4e0porknotjljfn3605",
        "ajedt6sefkbnlkv5vf2a",
        "promakers-test-site",
        '"tag": "test"',
    ):
        assert forbidden not in serialized, f"Test reference reached production spec: {forbidden}"
    assert data["x-yc-apigateway"]["smartWebSecurity"]["securityProfileId"] == SWS_PLACEHOLDER
    operations = data["paths"]["/v1/leads"]
    assert set(operations) == {"post", "options"}
    for operation in operations.values():
        integration = operation["x-yc-apigateway-integration"]
        assert integration["type"] == "cloud_functions"
        assert integration["function_id"] == FUNCTION_ID
        assert integration["tag"] == "prod"
        assert integration["service_account_id"] == INVOKER_SA_ID
        assert integration["payload_format_version"] == "2.0"
        assert operation["x-yc-apigateway-validator"]["validateRequestParameters"] is True
    assert operations["post"]["x-yc-apigateway-validator"]["validateRequestBody"] is True
    assert operations["options"]["x-yc-apigateway-validator"]["validateRequestBody"] is False
    assert serialized.count(SWS_PLACEHOLDER) == 1
    print("PRODUCTION_APIGW_SPEC_OK")


if __name__ == "__main__":
    main()
