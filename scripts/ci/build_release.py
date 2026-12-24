#!/usr/bin/env python3
"""Build a clean test-only dist directory and a hashed release manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from check_policy import PolicyError, load_policy_metadata
from check_site import (
    ConfigurationError,
    check_html_references,
    load_config,
    validate_form_endpoint,
)


POLICY_PATH = "deploy/policy.json"


FORM_ENDPOINT_PATTERN = re.compile(
    r"(?P<prefix>\bconst\s+FORM_ENDPOINT\s*=\s*)"
    r"(?P<quote>[\"'])(?P<endpoint>https://[^\"']+)(?P=quote)\s*;"
)
CAPTCHA_CLIENT_KEY_PATTERN = re.compile(
    r"(?P<prefix>\bconst\s+SMARTCAPTCHA_CLIENT_KEY\s*=\s*)"
    r"(?P<quote>[\"'])(?P<key>[^\"']*)(?P=quote)\s*;"
)
CAPTCHA_CLIENT_KEY_VALUE = re.compile(r"^ysc1_[A-Za-z0-9_-]{20,128}$")
CAPTCHA_SERVER_KEY_VALUE = re.compile(r"\bysc2_[A-Za-z0-9_-]+\b")
TEXT_SUFFIXES = {".css", ".html", ".js", ".json", ".svg", ".txt", ".xml"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_output_path(root: Path, value: str) -> Path:
    output = Path(value)
    if not output.is_absolute():
        output = root / output
    output = output.resolve()
    if output == root or root not in output.parents:
        raise ConfigurationError("Build output must be a child of the repository root")
    if output.name != "dist":
        raise ConfigurationError("Build output directory must be named dist")
    return output


def safe_manifest_path(root: Path, output: Path, value: str) -> Path:
    manifest = Path(value)
    if not manifest.is_absolute():
        manifest = root / manifest
    manifest = manifest.resolve()
    if manifest == root or root not in manifest.parents:
        raise ConfigurationError("Manifest must be a file below the repository root")
    if output == manifest or output in manifest.parents:
        raise ConfigurationError("Manifest must stay outside the public dist directory")
    return manifest


def render_form_endpoint(source: str, endpoint: str) -> str:
    matches = list(FORM_ENDPOINT_PATTERN.finditer(source))
    if len(matches) != 1:
        raise ConfigurationError(
            "Expected exactly one HTTPS const FORM_ENDPOINT declaration in assets/js/main.js; "
            "the test renderer requires review after client-side configuration changes"
        )
    replacement = f"{matches[0].group('prefix')}{json.dumps(endpoint, ensure_ascii=True)};"
    return FORM_ENDPOINT_PATTERN.sub(replacement, source, count=1)


def validate_captcha_client_key(value: str) -> str:
    value = value.strip()
    if not CAPTCHA_CLIENT_KEY_VALUE.fullmatch(value):
        raise ConfigurationError(
            "TEST_SMARTCAPTCHA_CLIENT_KEY must be a public ysc1_ key with a 20-128-character suffix"
        )
    return value


def render_captcha_client_key(source: str, client_key: str) -> str:
    matches = list(CAPTCHA_CLIENT_KEY_PATTERN.finditer(source))
    if len(matches) != 1:
        raise ConfigurationError(
            "Expected exactly one const SMARTCAPTCHA_CLIENT_KEY declaration in assets/js/main.js"
        )
    replacement = f"{matches[0].group('prefix')}{json.dumps(client_key, ensure_ascii=True)};"
    return CAPTCHA_CLIENT_KEY_PATTERN.sub(replacement, source, count=1)


def actual_files(root: Path) -> set[str]:
    result: set[str] = set()
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ConfigurationError(f"Symlinks are forbidden in the public artifact: {path}")
        if path.is_file():
            result.add(path.relative_to(root).as_posix())
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Repository root")
    parser.add_argument("--config", default="deploy/test-release.json")
    parser.add_argument("--output", default="dist")
    parser.add_argument("--manifest", default="release-manifest.json")
    parser.add_argument("--form-endpoint", default=os.environ.get("TEST_FORM_ENDPOINT", ""))
    parser.add_argument(
        "--captcha-client-key",
        default=os.environ.get("TEST_SMARTCAPTCHA_CLIENT_KEY", ""),
    )
    parser.add_argument("--commit", default=os.environ.get("GITHUB_SHA", "local"))
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", "local"))
    parser.add_argument("--run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
    args = parser.parse_args()

    root = Path(args.root).resolve()
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = root / config_path

    try:
        config = load_config(config_path)
        policy = load_policy_metadata(root)
        if POLICY_PATH in config["public_files"] or POLICY_PATH not in config["forbidden_paths"]:
            raise ConfigurationError("deploy/policy.json must be forbidden and absent from public_files")
        endpoint = validate_form_endpoint(args.form_endpoint, config)
        captcha_client_key = validate_captcha_client_key(args.captcha_client_key)
        output = safe_output_path(root, args.output)
        manifest_path = safe_manifest_path(root, output, args.manifest)
        check_html_references(root, config)

        for metadata_name, value in (
            ("commit", args.commit),
            ("run_id", args.run_id),
            ("run_attempt", args.run_attempt),
        ):
            if not value or any(character in value for character in "\r\n\x00"):
                raise ConfigurationError(f"Invalid release metadata: {metadata_name}")

        if output.exists():
            if not output.is_dir() or output.is_symlink():
                raise ConfigurationError("Existing dist is not a regular directory")
            shutil.rmtree(output)
        output.mkdir(parents=True)

        total_bytes = 0
        for relative in config["public_files"]:
            source = root / PurePosixPath(relative)
            destination = output / PurePosixPath(relative)
            if not source.is_file() or source.is_symlink():
                raise ConfigurationError(f"Whitelisted source is missing or is a symlink: {relative}")
            size = source.stat().st_size
            if size > int(config["max_file_bytes"]):
                raise ConfigurationError(f"Public file exceeds the size limit: {relative} ({size} bytes)")
            total_bytes += size
            if total_bytes > int(config["max_total_bytes"]):
                raise ConfigurationError("Public artifact exceeds the total size limit")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if relative == config["form_endpoint_source"]:
                source_text = source.read_text(encoding="utf-8")
                rendered = render_form_endpoint(source_text, endpoint)
                rendered = render_captcha_client_key(rendered, captcha_client_key)
                destination.write_text(rendered, encoding="utf-8", newline="\n")
            else:
                shutil.copyfile(source, destination)

        expected_files = set(config["public_files"])
        released_files = actual_files(output)
        if released_files != expected_files:
            raise ConfigurationError(
                f"dist content differs from whitelist: extra={sorted(released_files - expected_files)}, "
                f"missing={sorted(expected_files - released_files)}"
            )
        forbidden_present = released_files & set(config["forbidden_paths"])
        if forbidden_present:
            raise ConfigurationError(f"Forbidden files reached dist: {sorted(forbidden_present)}")
        if POLICY_PATH in released_files or (output / PurePosixPath(POLICY_PATH)).exists():
            raise ConfigurationError("deploy/policy.json reached public dist")
        check_html_references(output, config)

        for relative in sorted(released_files):
            path = output / PurePosixPath(relative)
            if path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            text = path.read_text(encoding="utf-8")
            for production_endpoint in config["forbidden_form_endpoints"]:
                if production_endpoint in text:
                    raise ConfigurationError(f"Production form endpoint remains in {relative}")
            if CAPTCHA_SERVER_KEY_VALUE.search(text):
                raise ConfigurationError(f"SmartCaptcha server key material reached {relative}")

        rendered_main = (output / PurePosixPath(config["form_endpoint_source"])).read_text(encoding="utf-8")
        if rendered_main.count(endpoint) != 1:
            raise ConfigurationError("The test form endpoint was not rendered exactly once")
        if rendered_main.count(captcha_client_key) != 1:
            raise ConfigurationError("The test SmartCaptcha client key was not rendered exactly once")

        files = []
        for relative in sorted(released_files):
            path = output / PurePosixPath(relative)
            files.append(
                {
                    "path": relative,
                    "size": path.stat().st_size,
                    "sha256": sha256_file(path),
                }
            )

        manifest = {
            "schema_version": 1,
            "environment": "test",
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "commit": args.commit,
            "run_id": str(args.run_id),
            "run_attempt": str(args.run_attempt),
            "config_sha256": sha256_file(config_path),
            "policy": policy,
            "form_endpoint": endpoint,
            "forbidden_form_endpoints": config["forbidden_form_endpoints"],
            "allowed_test_form_endpoints": config["allowed_test_form_endpoints"],
            "production_hosts": config["production_hosts"],
            "forbidden_paths": config["forbidden_paths"],
            "files": files,
        }
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except (ConfigurationError, PolicyError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"TEST BUILD FAILED: {exc}", file=sys.stderr)
        return 1

    print(f"Test release built: {len(files)} files, {total_bytes} bytes")
    print(f"Public directory: {output}")
    print(f"Manifest: {manifest_path}")
    print("Production endpoint and SmartCaptcha server keys are absent; test public key is rendered")
    print("products.html and service files are excluded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
