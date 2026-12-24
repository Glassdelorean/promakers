"""Distributed-store contract and keyed rate-limit subject construction."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
from typing import Protocol

from models import ClaimResult, RateSubject, RequestData


LIMITS = (
    ("ip_10m", 600, 5),
    ("ip_1d", 86400, 20),
    ("ipv6_64_10m", 600, 10),
    ("global_1m", 60, 30),
    ("global_1h", 3600, 300),
)
REQUEST_RETENTION_SECONDS = 7 * 86400
RECEIPT_RETENTION_SECONDS = 86400


def request_hash(request: RequestData) -> str:
    canonical = json.dumps(
        {
            "fields": request.fields,
            "policy_version": request.policy_version,
            "locale": request.locale,
            "source": request.source,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _subject(pepper: str, scope: str, value: str) -> str:
    return hmac.new(
        pepper.encode("utf-8"), f"{scope}\0{value}".encode("utf-8"), hashlib.sha256
    ).hexdigest()


def rate_subjects(request: RequestData, pepper: str) -> list[RateSubject]:
    address = ipaddress.ip_address(request.source_ip)
    network64 = str(ipaddress.ip_network(f"{address}/64", strict=False)) if address.version == 6 else ""
    values = {
        "ip_10m": str(address),
        "ip_1d": str(address),
        "ipv6_64_10m": network64,
        "global_1m": "global",
        "global_1h": "global",
    }
    result = []
    for scope, window, limit in LIMITS:
        if scope == "ipv6_64_10m" and address.version != 6:
            continue
        result.append(RateSubject(scope, window, _subject(pepper, scope, values[scope]), limit))
    return result


class Store(Protocol):
    def claim(
        self,
        request: RequestData,
        request_hash: str,
        captcha_hash: str,
        lead_id: str,
        subjects: list[RateSubject],
        now: float,
        lease_seconds: int,
        captcha_lease_seconds: int,
        max_attempts: int,
    ) -> ClaimResult: ...

    def finish_captcha(
        self,
        idempotency_key: str,
        request_hash: str,
        captcha_hash: str,
        fencing_token: int,
        status: str,
        now: float,
    ) -> bool: ...

    def fail_request(
        self,
        idempotency_key: str,
        request_hash: str,
        fencing_token: int,
        status: str,
        error_status: int,
        error_code: str,
        now: float,
    ) -> bool: ...

    def complete_request(
        self,
        idempotency_key: str,
        request_hash: str,
        fencing_token: int,
        record_id: str,
        response_json: str,
        now: float,
    ) -> bool: ...
