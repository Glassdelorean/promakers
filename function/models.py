"""Shared types. This module deliberately has no cloud SDK dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


class APIError(Exception):
    def __init__(self, status: int, code: str, retry_after: Optional[int] = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.retry_after = retry_after


class StoreUnavailable(Exception):
    """The distributed anti-spam state cannot be read or committed."""


class RateLimited(Exception):
    def __init__(self, retry_after: int):
        super().__init__("rate limited")
        self.retry_after = max(1, retry_after)


@dataclass(frozen=True)
class RequestData:
    fields: dict[str, str]
    captcha_token: str
    policy_version: str
    locale: str
    idempotency_key: str
    source_ip: str
    source: str
    origin: str


@dataclass(frozen=True)
class Preflight:
    origin: str


@dataclass(frozen=True)
class RateSubject:
    scope: str
    window_seconds: int
    subject_hash: str
    limit: int


@dataclass
class ClaimResult:
    action: str
    attempt_count: int = 0
    fencing_token: int = 0
    lead_id: str = ""
    lark_client_token: str = ""
    captcha_token_hash: str = ""
    captcha_valid: bool = False
    response_json: str = ""
    retry_after: int = 0
    error_status: int = 0
    error_code: str = ""
