"""Strict, side-effect-free parsing of the public request contract."""

from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import re
import unicodedata
import uuid
from typing import Any

from config import Config
from models import APIError, Preflight, RequestData


MAX_BODY_BYTES = 32 * 1024
FIELD_NAMES = {"name", "company", "email", "phone", "message"}
CONSENT_NAMES = {"accepted", "policy_version", "locale"}
TOP_LEVEL_NAMES = {"fields", "captcha_token", "consent"}
PHONE_CHARS = re.compile(r"^[0-9+() .-]+$")
LOCAL_CHARS = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+$")
DOMAIN_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _headers(event: dict[str, Any]) -> dict[str, str]:
    raw = event.get("headers") or {}
    if not isinstance(raw, dict):
        raise APIError(400, "invalid_headers")
    result: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, str):
            normalized = key.lower()
            if normalized in result:
                raise APIError(400, "invalid_headers")
            result[normalized] = value
    return result


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def _decode_body(event: dict[str, Any]) -> bytes:
    body = event.get("body")
    if not isinstance(body, str):
        raise APIError(400, "invalid_json")
    if event.get("isBase64Encoded") is True:
        try:
            raw = base64.b64decode(body, validate=True)
        except (binascii.Error, ValueError):
            raise APIError(400, "invalid_base64") from None
    elif event.get("isBase64Encoded") is False or event.get("isBase64Encoded") is None:
        raw = body.encode("utf-8")
    else:
        raise APIError(400, "invalid_body_encoding")
    if len(raw) > MAX_BODY_BYTES:
        raise APIError(413, "body_too_large")
    if not raw:
        raise APIError(400, "invalid_json")
    return raw


def _load_json(raw: bytes) -> dict[str, Any]:
    try:
        text = raw.decode("utf-8")
        value = json.loads(
            text,
            object_pairs_hook=_json_object,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite")),
        )
    except (UnicodeDecodeError, ValueError, TypeError, RecursionError):
        raise APIError(400, "invalid_json") from None
    if not isinstance(value, dict) or set(value) != TOP_LEVEL_NAMES:
        raise APIError(422, "invalid_request")
    return value


def _text(value: Any, name: str, minimum: int, maximum: int, multiline: bool = False) -> str:
    if not isinstance(value, str):
        raise APIError(422, "invalid_fields")
    value = unicodedata.normalize("NFC", value).strip()
    if not minimum <= len(value) <= maximum:
        raise APIError(422, "invalid_fields")
    for char in value:
        category = unicodedata.category(char)
        if category == "Cc" and not (multiline and char in "\t\n\r"):
            raise APIError(422, "invalid_fields")
    return value


def _email(value: str) -> str:
    if not 3 <= len(value) <= 320 or value.count("@") != 1:
        raise APIError(422, "invalid_fields")
    local, domain = value.rsplit("@", 1)
    if not 1 <= len(local) <= 64 or not LOCAL_CHARS.fullmatch(local):
        raise APIError(422, "invalid_fields")
    if local.startswith(".") or local.endswith(".") or ".." in local:
        raise APIError(422, "invalid_fields")
    try:
        ascii_domain = domain.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        raise APIError(422, "invalid_fields") from None
    if len(ascii_domain) > 255 or "." not in ascii_domain or ascii_domain.endswith("."):
        raise APIError(422, "invalid_fields")
    labels = ascii_domain.split(".")
    if any(not DOMAIN_LABEL.fullmatch(label) for label in labels):
        raise APIError(422, "invalid_fields")
    if len(labels[-1]) < 2:
        raise APIError(422, "invalid_fields")
    return value


def _phone(value: str) -> str:
    if not value:
        return value
    if not PHONE_CHARS.fullmatch(value) or value.count("+") > 1:
        raise APIError(422, "invalid_fields")
    if "+" in value and not value.startswith("+"):
        raise APIError(422, "invalid_fields")
    digits = sum(char.isdigit() for char in value)
    if not 3 <= digits <= 20:
        raise APIError(422, "invalid_fields")
    return value


def _source_ip(event: dict[str, Any]) -> str:
    context = event.get("requestContext")
    if not isinstance(context, dict):
        raise APIError(400, "invalid_source_ip")
    raw: Any = None
    http = context.get("http")
    if isinstance(http, dict) and "sourceIp" in http:
        raw = http.get("sourceIp")
    elif isinstance(context.get("identity"), dict):
        raw = context["identity"].get("sourceIp")
    if not isinstance(raw, str):
        raise APIError(400, "invalid_source_ip")
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        raise APIError(400, "invalid_source_ip") from None


def _idempotency_key(headers: dict[str, str]) -> str:
    raw = headers.get("idempotency-key", "")
    if not re.fullmatch(
        r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}",
        raw,
    ):
        raise APIError(400, "invalid_idempotency_key")
    try:
        parsed = uuid.UUID(raw)
    except (ValueError, AttributeError):
        raise APIError(400, "invalid_idempotency_key") from None
    if parsed.version != 4 or parsed.variant != uuid.RFC_4122:
        raise APIError(400, "invalid_idempotency_key")
    return str(parsed)


def parse_request(event: dict[str, Any], config: Config) -> RequestData | Preflight:
    if not isinstance(event, dict):
        raise APIError(400, "invalid_request")
    headers = _headers(event)
    origin = headers.get("origin", "")
    if origin not in config.origins:
        raise APIError(403, "origin_forbidden")
    context = event.get("requestContext")
    http = context.get("http") if isinstance(context, dict) else None
    method = http.get("method") if isinstance(http, dict) and "method" in http else event.get("httpMethod", "")
    if not isinstance(method, str):
        raise APIError(405, "method_not_allowed")
    method = method.upper()
    if method == "OPTIONS":
        return Preflight(origin=origin)
    if method != "POST":
        raise APIError(405, "method_not_allowed")
    content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise APIError(415, "unsupported_media_type")
    key = _idempotency_key(headers)
    body = _load_json(_decode_body(event))
    raw_fields = body["fields"]
    if not isinstance(raw_fields, dict) or set(raw_fields) != FIELD_NAMES:
        raise APIError(422, "invalid_fields")
    fields = {
        "name": _text(raw_fields["name"], "name", 1, 200),
        "company": _text(raw_fields["company"], "company", 0, 300),
        "email": _text(raw_fields["email"], "email", 3, 320),
        "phone": _text(raw_fields["phone"], "phone", 0, 64),
        "message": _text(raw_fields["message"], "message", 1, 4000, multiline=True),
    }
    fields["email"] = _email(fields["email"])
    fields["phone"] = _phone(fields["phone"])
    token = body["captcha_token"]
    if (
        not isinstance(token, str)
        or not 1 <= len(token) <= 4096
        or token != token.strip()
        or any(unicodedata.category(char) == "Cc" for char in token)
    ):
        raise APIError(422, "invalid_captcha_token")
    consent = body["consent"]
    if not isinstance(consent, dict) or set(consent) != CONSENT_NAMES:
        raise APIError(422, "invalid_consent")
    if consent["accepted"] is not True:
        raise APIError(422, "invalid_consent")
    if consent["policy_version"] != config.policy_version:
        raise APIError(422, "invalid_policy_version")
    if consent["locale"] not in {"ru", "en", "zh"}:
        raise APIError(422, "invalid_locale")
    return RequestData(
        fields=fields,
        captcha_token=token,
        policy_version=config.policy_version,
        locale=consent["locale"],
        idempotency_key=key,
        source_ip=_source_ip(event),
        source=config.origins[origin],
        origin=origin,
    )
