#!/usr/bin/env python3
"""Build a clean, strictly pinned ProMakers production frontend artifact."""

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
from urllib.parse import urlsplit

from build_release import actual_files, render_captcha_client_key, render_form_endpoint, sha256_file
from check_policy import PolicyError, load_policy_metadata
from check_site import ConfigurationError, check_html_references, normalize_relative_path


POLICY_PATH = "deploy/policy.json"
FORM_SOURCE = "assets/js/main.js"
REVIEWED_BUCKET = "promakers.pro"
REVIEWED_SITE_URL = "https://promakers.pro"
REVIEWED_ENDPOINT = "https://d5dm10hkiu0c9d0ki1ln.sive1a5y.apigw.yandexcloud.net/v1/leads"
REVIEWED_CAPTCHA_KEY = "ysc1_SJAHlbHgcfEsivHSjD3SzB4Y22X2jevAagwOGpEB49e23120"
EXPECTED_PUBLIC_FILES = {
    "index.html",
    "404.html",
    "privacy.html",
    "favicon.ico",
    "assets/css/style.css",
    "assets/js/i18n.js",
    FORM_SOURCE,
    "assets/img/apple-touch-icon.png",
    "assets/img/favicon-32.png",
    "assets/img/logo-full.png",
    "assets/img/logo-mark.png",
    "assets/img/qr-site.png",
}
REQUIRED_EXCLUSIONS = {
    "products.html",
    "function/index.py",
    "function/func1.py",
    "function/func2.py",
    "function/README.md",
    "test-form.json",
    "README.md",
    "style.css",
    POLICY_PATH,
}
REQUIRED_FORBIDDEN_ENDPOINTS = {
    "https://functions.yandexcloud.net/d4el0gcapklb2jk5gsj3",
    "https://functions.yandexcloud.net/d4eemdav1o4qg1teo5pd",
    "https://functions.yandexcloud.net/d4e0porknotjljfn3605",
    "https://d5d1t4k5sv7jqia682ej.pzzsjmlr.apigw.yandexcloud.net/v1/leads",
}
CAPTCHA_CLIENT_KEY_VALUE = re.compile(r"^ysc1_[A-Za-z0-9_-]{20,128}$")
CAPTCHA_CLIENT_KEY_OCCURRENCE = re.compile(r"ysc1_[A-Za-z0-9_-]{20,128}")
CAPTCHA_SERVER_KEY_VALUE = re.compile(r"\bysc2_[A-Za-z0-9_-]+\b")
TEXT_SUFFIXES = {".css", ".html", ".js", ".json", ".svg", ".txt", ".xml"}


def load_production_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)

    if config.get("schema_version") != 1 or config.get("environment") != "production":
        raise ConfigurationError("Production builder requires schema v1 and environment=production")
    if config.get("target_bucket") != REVIEWED_BUCKET:
        raise ConfigurationError("Production target bucket differs from the reviewed bucket")
    if config.get("site_url") != REVIEWED_SITE_URL:
        raise ConfigurationError("Production site URL differs from the reviewed origin")
    if config.get("form_endpoint_source") != FORM_SOURCE:
        raise ConfigurationError("Unexpected production form endpoint source")
    if config.get("allowed_form_endpoints") != [REVIEWED_ENDPOINT]:
        raise ConfigurationError("Production endpoint allowlist must contain only the reviewed Gateway")
    if config.get("allowed_smartcaptcha_client_keys") != [REVIEWED_CAPTCHA_KEY]:
        raise ConfigurationError("Production CAPTCHA allowlist must contain only the reviewed public key")
    if set(config.get("production_hosts", [])) != {"promakers.pro", "www.promakers.pro"}:
        raise ConfigurationError("Unexpected production host list")

    public_files = config.get("public_files")
    if not isinstance(public_files, list):
        raise ConfigurationError("public_files must be a list")
    normalized_files = [normalize_relative_path(item) for item in public_files]
    if len(normalized_files) != len(set(normalized_files)):
        raise ConfigurationError("public_files contains duplicates")
    if set(normalized_files) != EXPECTED_PUBLIC_FILES:
        raise ConfigurationError("Production public file whitelist differs from the reviewed whitelist")
    config["public_files"] = normalized_files

    forbidden_paths = config.get("forbidden_paths")
    if not isinstance(forbidden_paths, list):
        raise ConfigurationError("forbidden_paths must be a list")
    config["forbidden_paths"] = [normalize_relative_path(item) for item in forbidden_paths]
    if REQUIRED_EXCLUSIONS - set(config["forbidden_paths"]):
        raise ConfigurationError("Required production exclusions are missing")
    if set(normalized_files) & set(config["forbidden_paths"]):
        raise ConfigurationError("A forbidden path is included in the production whitelist")

    forbidden_endpoints = config.get("forbidden_form_endpoints")
    if not isinstance(forbidden_endpoints, list):
        raise ConfigurationError("forbidden_form_endpoints must be a list")
    config["forbidden_form_endpoints"] = list(dict.fromkeys(forbidden_endpoints))
    if REQUIRED_FORBIDDEN_ENDPOINTS - set(config["forbidden_form_endpoints"]):
        raise ConfigurationError("Required direct/test endpoint exclusions are missing")
    if REVIEWED_ENDPOINT in config["forbidden_form_endpoints"]:
        raise ConfigurationError("The reviewed production endpoint is forbidden")

    forbidden_text = config.get("forbidden_text")
    if not isinstance(forbidden_text, list) or any(not isinstance(item, str) or not item for item in forbidden_text):
        raise ConfigurationError("forbidden_text must contain non-empty strings")
    config["forbidden_text"] = list(dict.fromkeys(forbidden_text))

    if int(config.get("max_file_bytes", 0)) <= 0 or int(config.get("max_total_bytes", 0)) <= 0:
        raise ConfigurationError("Production size limits must be positive")
    return config


def validate_endpoint(value: str) -> str:
    value = value.strip()
    if value != REVIEWED_ENDPOINT:
        raise ConfigurationError("PROD_FORM_ENDPOINT is not the reviewed production Gateway endpoint")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.port not in (None, 443)
        or parsed.path != "/v1/leads"
    ):
        raise ConfigurationError("Production form endpoint is not a canonical HTTPS /v1/leads URL")
    return value


def validate_captcha_key(value: str) -> str:
    value = value.strip()
    if not CAPTCHA_CLIENT_KEY_VALUE.fullmatch(value):
        raise ConfigurationError("PROD_SMARTCAPTCHA_CLIENT_KEY must be a public ysc1_ key")
    if value != REVIEWED_CAPTCHA_KEY:
        raise ConfigurationError("PROD_SMARTCAPTCHA_CLIENT_KEY is not the reviewed production public key")
    return value


def safe_output_path(root: Path, value: str) -> Path:
    output = Path(value)
    if not output.is_absolute():
        output = root / output
    output = output.resolve()
    if output.parent != root or output.name != "dist-production":
        raise ConfigurationError("Production output must be the direct child directory dist-production")
    return output


def safe_manifest_path(root: Path, output: Path, value: str) -> Path:
    manifest = Path(value)
    if not manifest.is_absolute():
        manifest = root / manifest
    manifest = manifest.resolve()
    if manifest.parent != root or manifest.name != "production-release-manifest.json":
        raise ConfigurationError("Production manifest must be production-release-manifest.json at repository root")
    if output == manifest or output in manifest.parents:
        raise ConfigurationError("Production manifest must stay outside the public artifact")
    return manifest


def remove_artifact(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Repository root")
    parser.add_argument("--config", default="deploy/production/release.json")
    parser.add_argument("--output", default="dist-production")
    parser.add_argument("--manifest", default="production-release-manifest.json")
    parser.add_argument("--form-endpoint", default=os.environ.get("PROD_FORM_ENDPOINT", ""))
    parser.add_argument("--captcha-client-key", default=os.environ.get("PROD_SMARTCAPTCHA_CLIENT_KEY", ""))
    parser.add_argument("--commit", default=os.environ.get("GITHUB_SHA", "local"))
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", "local"))
    parser.add_argument("--run-attempt", default=os.environ.get("GITHUB_RUN_ATTEMPT", "1"))
    args = parser.parse_args()

    root = Path(args.root).resolve()
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = root / config_path
    output: Path | None = None
    manifest_path: Path | None = None

    try:
        config = load_production_config(config_path)
        endpoint = validate_endpoint(args.form_endpoint)
        captcha_key = validate_captcha_key(args.captcha_client_key)
        policy = load_policy_metadata(root)
        output = safe_output_path(root, args.output)
        manifest_path = safe_manifest_path(root, output, args.manifest)

        for metadata_name, value in (
            ("commit", args.commit),
            ("run_id", args.run_id),
            ("run_attempt", args.run_attempt),
        ):
            if not value or any(character in value for character in "\r\n\x00"):
                raise ConfigurationError(f"Invalid release metadata: {metadata_name}")

        check_html_references(root, config)
        remove_artifact(output)
        remove_artifact(manifest_path)
        output.mkdir(parents=True)

        total_bytes = 0
        for relative in config["public_files"]:
            source = root / PurePosixPath(relative)
            destination = output / PurePosixPath(relative)
            if not source.is_file() or source.is_symlink():
                raise ConfigurationError(f"Whitelisted source is missing or is a symlink: {relative}")
            size = source.stat().st_size
            if size > int(config["max_file_bytes"]):
                raise ConfigurationError(f"Public file exceeds the size limit: {relative}")
            total_bytes += size
            if total_bytes > int(config["max_total_bytes"]):
                raise ConfigurationError("Production artifact exceeds the total size limit")
            destination.parent.mkdir(parents=True, exist_ok=True)
            if relative == FORM_SOURCE:
                rendered = render_form_endpoint(source.read_text(encoding="utf-8"), endpoint)
                rendered = render_captcha_client_key(rendered, captcha_key)
                destination.write_text(rendered, encoding="utf-8", newline="\n")
            else:
                shutil.copyfile(source, destination)

        released_files = actual_files(output)
        if released_files != EXPECTED_PUBLIC_FILES:
            raise ConfigurationError("Production artifact differs from the reviewed public whitelist")
        if released_files & set(config["forbidden_paths"]):
            raise ConfigurationError("A forbidden file reached the production artifact")
        check_html_references(output, config)

        endpoint_occurrences = 0
        captcha_key_occurrences = 0
        for relative in sorted(released_files):
            path = output / PurePosixPath(relative)
            if path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            text = path.read_text(encoding="utf-8")
            for forbidden in config["forbidden_form_endpoints"] + config["forbidden_text"]:
                if forbidden in text:
                    raise ConfigurationError(f"Forbidden endpoint or environment value reached {relative}")
            if CAPTCHA_SERVER_KEY_VALUE.search(text):
                raise ConfigurationError(f"SmartCaptcha server key material reached {relative}")
            for found_key in CAPTCHA_CLIENT_KEY_OCCURRENCE.findall(text):
                if found_key != captcha_key:
                    raise ConfigurationError(f"Unexpected SmartCaptcha client key reached {relative}")
            endpoint_occurrences += text.count(endpoint)
            captcha_key_occurrences += text.count(captcha_key)

        if endpoint_occurrences != 1:
            raise ConfigurationError("Production endpoint must occur exactly once in the public artifact")
        if captcha_key_occurrences != 1:
            raise ConfigurationError("Production CAPTCHA key must occur exactly once in the public artifact")

        files = []
        for relative in sorted(released_files):
            path = output / PurePosixPath(relative)
            files.append({"path": relative, "size": path.stat().st_size, "sha256": sha256_file(path)})

        manifest = {
            "schema_version": 1,
            "environment": "production",
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "commit": args.commit,
            "run_id": str(args.run_id),
            "run_attempt": str(args.run_attempt),
            "config_sha256": sha256_file(config_path),
            "policy": policy,
            "target_bucket": REVIEWED_BUCKET,
            "site_url": REVIEWED_SITE_URL,
            "form_endpoint": endpoint,
            "captcha_client_key_sha256": hashlib.sha256(captcha_key.encode("utf-8")).hexdigest(),
            "forbidden_form_endpoints": config["forbidden_form_endpoints"],
            "production_hosts": config["production_hosts"],
            "forbidden_paths": config["forbidden_paths"],
            "files": files,
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    except (ConfigurationError, PolicyError, OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
        if output is not None:
            remove_artifact(output)
        if manifest_path is not None:
            remove_artifact(manifest_path)
        print(f"PRODUCTION BUILD FAILED: {exc}", file=sys.stderr)
        return 1

    print(f"Production release built: {len(files)} files, {total_bytes} bytes")
    print(f"Public directory: {output}")
    print(f"Manifest: {manifest_path}")
    print("Reviewed production Gateway and SmartCaptcha public key rendered exactly once")
    print("Direct Function URLs, test endpoints, server keys and service files are absent")
    print("PRODUCTION_BUILD_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
