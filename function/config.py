"""Environment configuration and origin parsing."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def parse_origins(raw: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in raw.split(","):
        origin = item.strip()
        if not origin:
            continue
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in {"https", "http"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("ALLOWED_ORIGINS contains an invalid origin")
        normalized = f"{parsed.scheme}://{parsed.netloc}"
        if origin != normalized:
            raise ValueError("ALLOWED_ORIGINS must contain canonical origins")
        result[normalized] = parsed.hostname.lower()
    if not result:
        raise ValueError("ALLOWED_ORIGINS must not be empty")
    return result


@dataclass(frozen=True)
class Config:
    origins: dict[str, str]
    policy_version: str
    policy_sha256: str
    rate_limit_pepper: str
    processing_lease_seconds: int = 45
    captcha_lease_seconds: int = 30
    max_attempts: int = 5

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "Config":
        env = os.environ if environ is None else environ
        policy_version = env.get("POLICY_VERSION", "").strip()
        policy_sha256 = env.get("POLICY_SHA256", "").strip().lower()
        pepper = env.get("RATE_LIMIT_PEPPER", "")
        if not policy_version or len(policy_version) > 100:
            raise ValueError("POLICY_VERSION is required")
        if not _SHA256.fullmatch(policy_sha256):
            raise ValueError("POLICY_SHA256 must be a SHA-256 hex digest")
        if len(pepper.encode("utf-8")) < 32:
            raise ValueError("RATE_LIMIT_PEPPER must contain at least 32 bytes")
        return cls(
            origins=parse_origins(env.get("ALLOWED_ORIGINS", "")),
            policy_version=policy_version,
            policy_sha256=policy_sha256,
            rate_limit_pepper=pepper,
        )
