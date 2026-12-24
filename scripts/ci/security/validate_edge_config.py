#!/usr/bin/env python3
"""Offline validation for the non-deployable TEST API Gateway and SWS bundle."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable


OPENAPI_REL = Path("deploy/security/test-apigw-openapi.json")
POLICY_REL = Path("deploy/security/test-sws-arl-policy.json")
FUNCTION_PLACEHOLDER = "__TEST_LEADS_FUNCTION_ID__"
INVOKER_PLACEHOLDER = "__TEST_API_GW_INVOKER_SA_ID__"
SWS_PLACEHOLDER = "__TEST_SWS_SECURITY_PROFILE_ID__"
FORBIDDEN_EXTENSIONS = {
    "x-yc-apigateway-rate-limit",
    "x-yc-apigateway-rate-limits",
}
FORBIDDEN_TEXT = (
    "promakers.pro",
    "functions.yandexcloud.net",
    "apigw.yandexcloud.net",
    "d4el0gcapklb2jk5gsj3",
)


class ConfigError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ConfigError(message)


def no_duplicate_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError(f"Duplicate JSON member: {key}")
        result[key] = value
    return result


def load_json(path: Path) -> dict[str, Any]:
    require(path.is_file() and not path.is_symlink(), f"Missing or unsafe file: {path}")
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle, object_pairs_hook=no_duplicate_members)
    require(isinstance(value, dict), f"JSON root must be an object: {path}")
    return value


def walk(value: Any, visit: Callable[[str, Any], None], key: str = "") -> None:
    visit(key, value)
    if isinstance(value, dict):
        for child_key, child in value.items():
            require(isinstance(child_key, str), "JSON object key must be a string")
            visit(child_key, child)
            walk(child, visit, child_key)
    elif isinstance(value, list):
        for child in value:
            walk(child, visit, key)


def validate_forbidden_content(documents: list[dict[str, Any]]) -> None:
    def visit(key: str, value: Any) -> None:
        require(key not in FORBIDDEN_EXTENSIONS, f"Deprecated API Gateway rate-limit extension: {key}")
        require(key not in {"rateLimit", "rateLimits"}, f"Legacy API Gateway rate limit is forbidden: {key}")
        if isinstance(value, str):
            lowered = value.lower()
            for marker in FORBIDDEN_TEXT:
                require(marker not in lowered, f"Production or routable endpoint marker is forbidden: {marker}")

    for document in documents:
        walk(document, visit)


def operation_parameters(operation: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    result = {}
    for parameter in operation.get("parameters", []):
        result[(parameter.get("in", ""), parameter.get("name", ""))] = parameter
    return result


def validate_integration(operation: dict[str, Any], method: str) -> None:
    integration = operation.get("x-yc-apigateway-integration")
    require(isinstance(integration, dict), f"{method}: missing Cloud Functions integration")
    expected = {
        "type": "cloud_functions",
        "function_id": FUNCTION_PLACEHOLDER,
        "tag": "test",
        "service_account_id": INVOKER_PLACEHOLDER,
        "payload_format_version": "2.0",
    }
    require(integration == expected, f"{method}: integration must be private TEST payload 2.0 with placeholders")


def validate_openapi(document: dict[str, Any]) -> None:
    require(document.get("openapi") == "3.0.0", "OpenAPI version must be 3.0.0")
    require("servers" not in document, "Routable servers are forbidden in the TEST template")
    guard = document.get("x-promakers-test-only")
    require(isinstance(guard, dict), "Missing TEST safety guard")
    require(guard.get("schema_version") == 1, "Unsupported TEST guard schema")
    require(guard.get("environment") == "test", "Only environment=test is allowed")
    require(guard.get("mode") == "validate-only", "Only validate-only mode is allowed")
    require(guard.get("deployment_allowed") is False, "Template must remain non-deployable")
    require(
        guard.get("trusted_source_ip") == "requestContext.http.sourceIp",
        "Payload 2.0 must use trusted requestContext.http.sourceIp",
    )
    require(guard.get("client_ip_headers_are_untrusted") is True, "Client IP headers must be untrusted")

    gateway = document.get("x-yc-apigateway")
    require(isinstance(gateway, dict), "Missing x-yc-apigateway")
    require(gateway.get("ignoreTrailingSlashes") is False, "Trailing-slash bypass must be disabled")
    require(
        gateway.get("smartWebSecurity") == {"securityProfileId": SWS_PLACEHOLDER},
        "SWS binding must contain only the TEST profile placeholder",
    )

    paths = document.get("paths")
    require(isinstance(paths, dict) and set(paths) == {"/v1/leads"}, "Only /v1/leads is allowed")
    path_item = paths["/v1/leads"]
    require(set(path_item) == {"post", "options"}, "Only POST and OPTIONS are allowed")

    post = path_item["post"]
    options = path_item["options"]
    validate_integration(post, "POST")
    validate_integration(options, "OPTIONS")

    post_validator = post.get("x-yc-apigateway-validator")
    require(
        post_validator == {"validateRequestBody": True, "validateRequestParameters": True},
        "POST must validate JSON body and parameters",
    )
    options_validator = options.get("x-yc-apigateway-validator")
    require(
        options_validator == {"validateRequestBody": False, "validateRequestParameters": True},
        "OPTIONS must validate parameters and must not require a body",
    )

    body = post.get("requestBody")
    require(isinstance(body, dict) and body.get("required") is True, "POST requestBody must be required")
    content = body.get("content")
    require(isinstance(content, dict) and set(content) == {"application/json"}, "POST allows only application/json")
    require(
        content["application/json"].get("schema") == {"$ref": "#/components/schemas/LeadRequest"},
        "POST body must reference LeadRequest",
    )
    require("requestBody" not in options, "OPTIONS must not have a request body")

    post_parameters = operation_parameters(post)
    for name in ("Origin", "Idempotency-Key", "Content-Type"):
        parameter = post_parameters.get(("header", name))
        require(isinstance(parameter, dict) and parameter.get("required") is True, f"POST requires {name} header")
    idempotency_schema = post_parameters[("header", "Idempotency-Key")].get("schema", {})
    require("4[0-9A-Fa-f]{3}" in idempotency_schema.get("pattern", ""), "Idempotency-Key must require UUIDv4")

    options_parameters = operation_parameters(options)
    for name in ("Origin", "Access-Control-Request-Method", "Access-Control-Request-Headers"):
        parameter = options_parameters.get(("header", name))
        require(isinstance(parameter, dict) and parameter.get("required") is True, f"OPTIONS requires {name} header")
    require(
        options_parameters[("header", "Access-Control-Request-Method")].get("schema", {}).get("enum") == ["POST"],
        "OPTIONS preflight must be limited to POST",
    )
    require("200" in post.get("responses", {}) and "429" in post.get("responses", {}), "POST responses incomplete")
    require("204" in options.get("responses", {}), "OPTIONS must document application 204 response")

    schemas = document.get("components", {}).get("schemas", {})
    lead = schemas.get("LeadRequest", {})
    require(lead.get("type") == "object" and lead.get("additionalProperties") is False, "LeadRequest must be closed")
    require(set(lead.get("required", [])) == {"fields", "captcha_token", "consent"}, "LeadRequest required fields differ")
    fields = schemas.get("LeadFields", {})
    require(fields.get("additionalProperties") is False, "LeadFields must reject additional properties")
    require(
        set(fields.get("required", [])) == {"name", "company", "email", "phone", "message"},
        "LeadFields required fields differ",
    )
    consent = schemas.get("Consent", {})
    require(consent.get("additionalProperties") is False, "Consent must reject additional properties")
    require(
        consent.get("properties", {}).get("accepted", {}).get("enum") == [True],
        "Consent.accepted must be true",
    )


def validate_policy(policy: dict[str, Any]) -> None:
    require(policy.get("schema_version") == 1, "Unsupported ARL policy schema")
    require(policy.get("environment") == "test", "ARL policy is TEST only")
    require(policy.get("mode") == "validate-only", "ARL policy is validate-only")
    require(policy.get("deployment_allowed") is False, "ARL policy must remain non-deployable")
    require(
        policy.get("binding")
        == {"openapi": str(OPENAPI_REL).replace("\\", "/"), "security_profile_id_placeholder": SWS_PLACEHOLDER},
        "ARL binding does not match the TEST OpenAPI template",
    )

    profile = policy.get("security_profile", {})
    require(profile.get("default_base_rule") == {"action": "ALLOW"}, "Default base rule must be explicit ALLOW")
    require(
        profile.get("smart_protection") == {"traffic": "ALL", "mode": "API", "challenge": "NONE"},
        "XHR endpoint requires API protection without a CAPTCHA challenge",
    )
    require(
        policy.get("captcha") == {"arl_send_to_captcha": False, "owner": "APPLICATION_SMARTCAPTCHA"},
        "ARL CAPTCHA is forbidden; application SmartCaptcha owns verification",
    )

    rules = policy.get("rules")
    require(isinstance(rules, list) and len(rules) == 2, "Exactly global and per-IP ARL rules are required")
    by_name = {rule.get("name"): rule for rule in rules}
    require(set(by_name) == {"test-leads-global-post", "test-leads-per-ip-post"}, "Unexpected ARL rule names")
    require(len({rule.get("priority") for rule in rules}) == 2, "ARL priorities must be unique")

    global_rule = by_name["test-leads-global-post"]
    require(global_rule.get("traffic") == {"http_method": "POST"}, "Global ARL must count only POST")
    require(global_rule.get("request_counting") == {"grouping": "NONE"}, "Global ARL must not group requests")
    require(global_rule.get("limit", {}).get("period_seconds", 0) > 0, "Global ARL period must be positive")
    require(global_rule.get("limit", {}).get("requests", 0) > 0, "Global ARL limit must be positive")
    require(
        global_rule.get("on_exceed") == {"action": "BLOCK_OVER_LIMIT", "http_status": 429},
        "Global ARL must block over-limit requests with 429",
    )

    ip_rule = by_name["test-leads-per-ip-post"]
    require(ip_rule.get("traffic") == {"http_method": "POST"}, "Per-IP ARL must count only POST")
    require(
        ip_rule.get("request_counting") == {"grouping": "PROPERTY", "property": "IP_ADDRESS"},
        "Per-IP ARL must group by trusted IP address",
    )
    require(ip_rule.get("limit", {}).get("period_seconds", 0) > 0, "Per-IP ARL period must be positive")
    require(ip_rule.get("limit", {}).get("requests", 0) > 0, "Per-IP ARL limit must be positive")
    ip_action = ip_rule.get("on_exceed", {})
    require(
        ip_action.get("action") == "TEMPORARY_BLOCK_ALL" and ip_action.get("http_status") == 429,
        "Per-IP ARL must temporarily block the IP group with 429",
    )
    require(ip_action.get("block_seconds", 0) > 0, "Per-IP ARL block duration must be positive")

    for rule in rules:
        require(rule.get("dry_run") is False, "Desired end state must enforce 429, not dry-run")
        require("captcha" not in json.dumps(rule.get("on_exceed", {})).lower(), "ARL CAPTCHA action is forbidden")


def validate_bundle(root: Path) -> dict[str, Any]:
    root = root.resolve()
    openapi = load_json(root / OPENAPI_REL)
    policy = load_json(root / POLICY_REL)
    validate_forbidden_content([openapi, policy])
    validate_openapi(openapi)
    validate_policy(policy)
    return {"openapi": str(root / OPENAPI_REL), "policy": str(root / POLICY_REL), "arl_rules": 2}


def main() -> int:
    default_root = Path(__file__).resolve().parents[3]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=default_root, help="Repository root")
    parser.add_argument("--validate-only", action="store_true", help="Required explicit offline mode")
    args = parser.parse_args()
    if not args.validate_only:
        parser.error("--validate-only is required; this checker never deploys or accesses the network")
    try:
        result = validate_bundle(args.root)
    except (ConfigError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"EDGE CONFIG CHECK FAILED: {exc}", file=sys.stderr)
        return 1
    print(
        "EDGE CONFIG CHECK PASSED: TEST validate-only; payload 2.0; POST/OPTIONS validators; "
        f"private Function placeholders; trusted sourceIp; {result['arl_rules']} blocking ARL rules; no network access"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
