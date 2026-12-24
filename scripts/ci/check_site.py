#!/usr/bin/env python3
"""Validate the source tree and the explicit public-release configuration."""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import sys
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit


class ConfigurationError(ValueError):
    """Raised when the release configuration is unsafe or inconsistent."""


class LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.references: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        for attribute in ("src", "href"):
            value = values.get(attribute)
            if value:
                self.references.append((attribute, value))


def normalize_relative_path(value: str) -> str:
    if not value or "\\" in value or value.startswith("/"):
        raise ConfigurationError(f"Unsafe relative path: {value!r}")
    normalized = posixpath.normpath(value)
    if normalized in (".", "..") or normalized.startswith("../"):
        raise ConfigurationError(f"Path escapes the release root: {value!r}")
    if normalized != value:
        raise ConfigurationError(f"Path is not normalized: {value!r}")
    return normalized


def load_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)

    if config.get("schema_version") != 1:
        raise ConfigurationError("Unsupported release configuration schema")
    if config.get("environment") != "test":
        raise ConfigurationError("This builder only supports the test environment")

    public_files = config.get("public_files")
    if not isinstance(public_files, list) or not public_files:
        raise ConfigurationError("public_files must be a non-empty list")
    normalized_files = [normalize_relative_path(item) for item in public_files]
    if len(normalized_files) != len(set(normalized_files)):
        raise ConfigurationError("public_files contains duplicates")
    for required in ("index.html", "404.html", "assets/js/main.js"):
        if required not in normalized_files:
            raise ConfigurationError(f"Required public file is missing: {required}")
    config["public_files"] = normalized_files

    forbidden_paths = config.get("forbidden_paths", [])
    config["forbidden_paths"] = [normalize_relative_path(item) for item in forbidden_paths]
    overlap = set(normalized_files) & set(config["forbidden_paths"])
    if overlap:
        raise ConfigurationError(f"Forbidden paths are included in the release: {sorted(overlap)}")

    explicitly_excluded = {"products.html", "test-form.json", "README.md"}
    missing_exclusions = explicitly_excluded - set(config["forbidden_paths"])
    if missing_exclusions:
        raise ConfigurationError(f"Required exclusions are missing: {sorted(missing_exclusions)}")
    for public_file in normalized_files:
        if public_file.startswith(("function/", "download/", ".git/", ".github/")):
            raise ConfigurationError(f"Service path is included in the release: {public_file}")

    endpoint_source = config.get("form_endpoint_source")
    if endpoint_source not in normalized_files:
        raise ConfigurationError("form_endpoint_source must be an included public file")

    forbidden_endpoints = config.get("forbidden_form_endpoints")
    if not isinstance(forbidden_endpoints, list) or not forbidden_endpoints:
        raise ConfigurationError("At least one production form endpoint must be forbidden")
    config["forbidden_form_endpoints"] = list(dict.fromkeys(forbidden_endpoints))

    allowed_test_endpoints = config.get("allowed_test_form_endpoints")
    if not isinstance(allowed_test_endpoints, list) or not allowed_test_endpoints:
        raise ConfigurationError("allowed_test_form_endpoints must be a non-empty reviewed allowlist")
    config["allowed_test_form_endpoints"] = list(dict.fromkeys(allowed_test_endpoints))
    endpoint_overlap = set(config["forbidden_form_endpoints"]) & set(config["allowed_test_form_endpoints"])
    if endpoint_overlap:
        raise ConfigurationError(f"Production endpoints cannot be allowed for test: {sorted(endpoint_overlap)}")

    production_hosts = config.get("production_hosts")
    if not isinstance(production_hosts, list) or not production_hosts:
        raise ConfigurationError("production_hosts must be configured")
    config["production_hosts"] = [host.lower() for host in production_hosts]

    if int(config.get("max_file_bytes", 0)) <= 0:
        raise ConfigurationError("max_file_bytes must be positive")
    if int(config.get("max_total_bytes", 0)) <= 0:
        raise ConfigurationError("max_total_bytes must be positive")
    return config


def validate_form_endpoint(endpoint: str, config: dict) -> str:
    endpoint = endpoint.strip()
    if endpoint in config["forbidden_form_endpoints"]:
        raise ConfigurationError("The production form endpoint is forbidden in a test release")
    parsed = urlsplit(endpoint)
    hostname = (parsed.hostname or "").rstrip(".").lower()
    if (
        parsed.scheme != "https"
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.port not in (None, 443)
    ):
        raise ConfigurationError("TEST_FORM_ENDPOINT must be a canonical HTTPS test endpoint")

    direct_function = hostname == "functions.yandexcloud.net" and re.fullmatch(
        r"/d4[a-z0-9]{10,64}", parsed.path
    )
    api_gateway = (
        re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+apigw\.yandexcloud\.net", hostname)
        and parsed.path == "/v1/leads"
    )
    if not direct_function and not api_gateway:
        raise ConfigurationError(
            "TEST_FORM_ENDPOINT must be a Yandex Functions trigger or the reviewed /v1/leads API Gateway route"
        )
    if endpoint not in config["allowed_test_form_endpoints"]:
        raise ConfigurationError("TEST_FORM_ENDPOINT is not in the reviewed test allowlist")
    return endpoint


def validate_test_base_url(base_url: str, config: dict, allow_local_http: bool = False) -> str:
    base_url = base_url.strip().rstrip("/")
    parsed = urlsplit(base_url)
    hostname = (parsed.hostname or "").rstrip(".").lower()
    local_host = hostname in ("127.0.0.1", "localhost", "::1")
    scheme_allowed = parsed.scheme == "https" or (allow_local_http and local_host and parsed.scheme == "http")
    if not scheme_allowed or not hostname or parsed.username or parsed.password:
        raise ConfigurationError("The smoke-test URL must be HTTPS (or explicitly allowed local HTTP)")
    production_hosts = {host.rstrip(".").lower() for host in config["production_hosts"]}
    if hostname in production_hosts:
        raise ConfigurationError("Production hosts are forbidden as smoke-test targets")
    if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ConfigurationError("The smoke-test base URL must not contain a path, query, or fragment")
    return base_url


def local_reference_target(html_file: str, reference: str) -> str | None:
    reference = reference.strip()
    if not reference or reference.startswith(("#", "//")):
        return None
    parsed = urlsplit(reference)
    if parsed.scheme or parsed.netloc:
        return None
    path = unquote(parsed.path)
    if not path:
        return None
    if "\\" in path or "\x00" in path:
        raise ConfigurationError(f"Unsafe URL in {html_file}: {reference!r}")
    if path.startswith("/"):
        target = posixpath.normpath(path.lstrip("/"))
    else:
        target = posixpath.normpath(posixpath.join(posixpath.dirname(html_file), path))
    if path.endswith("/"):
        target = posixpath.normpath(posixpath.join(target, "index.html"))
    if target == ".":
        target = "index.html"
    if target == ".." or target.startswith("../"):
        raise ConfigurationError(f"URL escapes the release root in {html_file}: {reference!r}")
    return target


def check_html_references(root: Path, config: dict) -> int:
    public_files = set(config["public_files"])
    checked = 0
    for html_file in sorted(path for path in public_files if path.endswith(".html")):
        path = root / PurePosixPath(html_file)
        if not path.is_file() or path.is_symlink():
            raise ConfigurationError(f"Required HTML file is missing or is a symlink: {html_file}")
        parser = LinkParser()
        parser.feed(path.read_text(encoding="utf-8"))
        for _, reference in parser.references:
            target = local_reference_target(html_file, reference)
            if target is None:
                continue
            if target not in public_files:
                raise ConfigurationError(
                    f"Local reference in {html_file} is absent from the whitelist: {reference!r} -> {target}"
                )
            target_path = root / PurePosixPath(target)
            if not target_path.is_file() or target_path.is_symlink():
                raise ConfigurationError(f"Broken local reference in {html_file}: {reference!r}")
            checked += 1
    return checked


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Repository root")
    parser.add_argument("--config", default="deploy/test-release.json", help="Test release configuration")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = root / config_path
    try:
        config = load_config(config_path)
        for public_file in config["public_files"]:
            source = root / PurePosixPath(public_file)
            if not source.is_file() or source.is_symlink():
                raise ConfigurationError(f"Whitelisted source is missing or is a symlink: {public_file}")
        checked = check_html_references(root, config)
    except (ConfigurationError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"STATIC CHECK FAILED: {exc}", file=sys.stderr)
        return 1

    print(f"Static checks passed: {len(config['public_files'])} whitelisted files, {checked} local references")
    print("Required exclusions confirmed: products.html, function/, download/, test-form.json, service files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
