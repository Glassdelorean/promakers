#!/usr/bin/env python3
"""Run non-destructive HTTP smoke tests against a deployed test release."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from check_site import ConfigurationError, validate_form_endpoint, validate_test_base_url


def read_manifest(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    if manifest.get("schema_version") != 1 or manifest.get("environment") != "test":
        raise ConfigurationError("Smoke tests require a test release manifest")
    if not manifest.get("files"):
        raise ConfigurationError("Release manifest contains no public files")
    return manifest


def request(method: str, url: str, headers: dict[str, str] | None = None, data: bytes | None = None) -> tuple[int, dict[str, str], bytes]:
    req = Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urlopen(req, timeout=20) as response:  # noqa: S310 - target is explicitly validated
            return response.status, dict(response.headers.items()), response.read()
    except HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def expect_status(method: str, url: str, expected: set[int], **kwargs) -> tuple[int, dict[str, str], bytes]:
    status, headers, body = request(method, url, **kwargs)
    if status not in expected:
        preview = body[:200].decode("utf-8", errors="replace")
        raise ConfigurationError(f"{method} {url}: expected {sorted(expected)}, got {status}: {preview!r}")
    return status, headers, body


def check_form_safety(base_url: str, endpoint: str) -> None:
    origin = f"{urlsplit(base_url).scheme}://{urlsplit(base_url).netloc}"
    _, headers, _ = expect_status(
        "OPTIONS",
        endpoint,
        {200, 204},
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,idempotency-key",
        },
    )
    normalized_headers = {key.lower(): value for key, value in headers.items()}
    allowed_origin = normalized_headers.get("access-control-allow-origin", "")
    if allowed_origin != origin:
        raise ConfigurationError(
            f"Unexpected CORS origin from test function: expected {origin!r}, got {allowed_origin!r}"
        )
    allowed_methods = {
        item.strip().upper()
        for item in normalized_headers.get("access-control-allow-methods", "").split(",")
    }
    if not {"POST", "OPTIONS"}.issubset(allowed_methods):
        raise ConfigurationError("CORS preflight does not allow POST and OPTIONS")
    allowed_headers = {
        item.strip().lower()
        for item in normalized_headers.get("access-control-allow-headers", "").split(",")
    }
    if not {"content-type", "idempotency-key"}.issubset(allowed_headers):
        raise ConfigurationError("CORS preflight does not allow the required request headers")

    request_headers = {
        "Origin": origin,
        "Content-Type": "application/json",
        "Idempotency-Key": "123e4567-e89b-42d3-a456-426614174000",
    }
    expect_status(
        "POST",
        endpoint,
        {400},
        headers=request_headers,
        data=b"{not-json",
    )
    expect_status(
        "POST",
        endpoint,
        {400, 422},
        headers=request_headers,
        data=b'{"fields":{}}',
    )
    print("Form safety checks passed: CORS, invalid JSON and invalid schema; no lead was created")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--form-endpoint", default="")
    parser.add_argument("--check-form", action="store_true", help="Also run CORS and rejecting-input checks")
    parser.add_argument("--allow-local-http", action="store_true", help="Allow loopback HTTP for local dry-runs")
    parser.add_argument("--validate-only", action="store_true", help="Validate targets without network requests")
    args = parser.parse_args()

    try:
        manifest = read_manifest(Path(args.manifest))
        config = {
            "production_hosts": manifest["production_hosts"],
            "forbidden_form_endpoints": manifest["forbidden_form_endpoints"],
            "allowed_test_form_endpoints": manifest["allowed_test_form_endpoints"],
        }
        base_url = validate_test_base_url(args.base_url, config, args.allow_local_http)
        endpoint = validate_form_endpoint(args.form_endpoint or manifest["form_endpoint"], config)
        if endpoint != manifest["form_endpoint"]:
            raise ConfigurationError("Form endpoint differs from the endpoint recorded in the release manifest")
        if args.validate_only:
            print(f"Smoke targets validated without network access: {base_url} and reviewed test form endpoint")
            return 0

        files = {item["path"]: item for item in manifest["files"]}
        for relative, item in sorted(files.items()):
            url = f"{base_url}/{quote(relative)}"
            _, _, body = expect_status("GET", url, {200})
            actual_hash = hashlib.sha256(body).hexdigest()
            if actual_hash != item["sha256"]:
                raise ConfigurationError(f"Content hash mismatch for {url}")
            if len(body) != int(item["size"]):
                raise ConfigurationError(f"Content size mismatch for {url}")

        _, _, root_body = expect_status("GET", f"{base_url}/", {200})
        if hashlib.sha256(root_body).hexdigest() != files["index.html"]["sha256"]:
            raise ConfigurationError("The site root does not serve the released index.html")

        _, _, not_found_body = expect_status("GET", f"{base_url}/__promakers_smoke_missing__", {404})
        if b"404" not in not_found_body:
            raise ConfigurationError("The configured 404 page was not returned")

        for forbidden in manifest["forbidden_paths"]:
            expect_status("GET", f"{base_url}/{quote(forbidden)}", {403, 404})

        if args.check_form:
            check_form_safety(base_url, endpoint)

        print(
            f"HTTP smoke passed: {len(files)} release files, site root, 404 handling, "
            f"{len(manifest['forbidden_paths'])} forbidden paths"
        )
        return 0
    except (ConfigurationError, OSError, UnicodeError, json.JSONDecodeError, KeyError) as exc:
        print(f"SMOKE TEST FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
