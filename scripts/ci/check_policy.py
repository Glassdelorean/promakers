#!/usr/bin/env python3
"""Verify privacy bytes, frontend/server policy versions and optional git-base bump."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import date
from html.parser import HTMLParser
from pathlib import Path


class PolicyError(ValueError):
    pass


class PolicyMetadata(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta: dict[str, str] = {}
        self.section_ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "meta" and values.get("name") in {"policy-version", "policy-effective-date"}:
            self.meta[str(values["name"])] = values.get("content") or ""
        if values.get("id"):
            self.section_ids.add(str(values["id"]))


def read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise PolicyError(f"Expected a JSON object: {path}")
    return value


def load_server_config(root: Path, version: str, digest: str) -> None:
    path = root / "function" / "config.py"
    spec = importlib.util.spec_from_file_location("promakers_policy_config", path)
    if spec is None or spec.loader is None:
        raise PolicyError("Cannot load function/config.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    config = module.Config.from_env(
        {
            "ALLOWED_ORIGINS": "https://promakers.pro",
            "POLICY_VERSION": version,
            "POLICY_SHA256": digest,
            "RATE_LIMIT_PEPPER": "policy-check-only-pepper-32-bytes",
        }
    )
    if config.policy_version != version or config.policy_sha256 != digest:
        raise PolicyError("Server configuration does not preserve manifest version/hash")


def git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False
    )


def policy_version_key(value: object, label: str) -> tuple[date, int]:
    """Parse a canonical YYYY-MM-DD.N version into its strict ordering key."""
    if not isinstance(value, str):
        raise PolicyError(f"Invalid {label}: expected YYYY-MM-DD.N")
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.(0|[1-9]\d*)", value)
    if match is None:
        raise PolicyError(f"Invalid {label} {value!r}: expected YYYY-MM-DD.N")
    try:
        version_date = date.fromisoformat(match.group(1))
    except ValueError as exc:
        raise PolicyError(f"Invalid {label} {value!r}: calendar date does not exist") from exc
    return version_date, int(match.group(2))


def load_policy(root: Path) -> tuple[dict[str, str], bytes, PolicyMetadata]:
    """Read policy metadata and verify its version and hash against public sources."""
    manifest = read_json(root / "deploy" / "policy.json")
    version = manifest.get("version")
    digest = manifest.get("sha256")
    policy_version_key(version, "manifest policy version")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise PolicyError("Manifest has an invalid SHA-256")

    privacy = (root / "privacy.html").read_bytes()
    actual_digest = hashlib.sha256(privacy).hexdigest()
    if actual_digest != digest:
        raise PolicyError(f"Policy SHA mismatch: manifest={digest}, actual={actual_digest}")

    parser_html = PolicyMetadata()
    parser_html.feed(privacy.decode("utf-8"))
    if parser_html.meta.get("policy-version") != version:
        raise PolicyError("privacy.html meta policy-version differs from manifest")

    main_source = (root / "assets" / "js" / "main.js").read_text(encoding="utf-8")
    versions = re.findall(r'\bconst\s+POLICY_VERSION\s*=\s*["\']([^"\']+)["\']\s*;', main_source)
    if versions != [version]:
        raise PolicyError("main.js POLICY_VERSION differs from manifest or is ambiguous")
    return {"version": version, "sha256": digest}, privacy, parser_html


def load_policy_metadata(root: Path) -> dict[str, str]:
    """Expose the exact non-public policy metadata used by release builds."""
    return load_policy(root)[0]


def _resolved_commit(result: subprocess.CompletedProcess[bytes], label: str) -> str:
    if result.returncode != 0:
        raise PolicyError(
            f"Cannot resolve {label}; provide an accessible full commit SHA and checkout with fetch-depth: 0"
        )
    try:
        commit = result.stdout.decode("ascii").strip()
    except UnicodeError as exc:
        raise PolicyError(f"Git returned a non-ASCII commit for {label}") from exc
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise PolicyError(f"Git returned an invalid commit for {label}: {commit!r}")
    return commit


def check_version_bump(root: Path, privacy: bytes, version: str) -> None:
    """Enforce a strict bump against an explicit, accessible ancestor commit."""
    current_key = policy_version_key(version, "current policy version")
    base_ref = os.environ.get("POLICY_BASE_REF", "").strip()
    if not base_ref:
        raise PolicyError(
            "POLICY_BASE_REF is required: use pull_request.base.sha for PRs, github.event.before "
            "for pushes, or a required full commit SHA for manual runs; HEAD fallback is forbidden"
        )
    if not re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", base_ref):
        raise PolicyError("POLICY_BASE_REF must be one unambiguous full commit SHA (40 or 64 hex characters)")
    if set(base_ref) == {"0"}:
        raise PolicyError(
            "POLICY_BASE_REF is the all-zero first-push SHA; rerun with a valid reviewed ancestor commit"
        )

    base_commit = _resolved_commit(
        git(root, "rev-parse", "--verify", f"{base_ref}^{{commit}}"), f"POLICY_BASE_REF {base_ref}"
    )
    head_commit = _resolved_commit(git(root, "rev-parse", "--verify", "HEAD^{commit}"), "HEAD")
    if base_commit == head_commit:
        raise PolicyError("POLICY_BASE_REF resolves to HEAD; refusing policy self-comparison")

    ancestry = git(root, "merge-base", "--is-ancestor", base_commit, head_commit)
    if ancestry.returncode == 1:
        raise PolicyError(
            f"POLICY_BASE_REF {base_commit} is not an ancestor of HEAD; "
            "unrelated and descendant bases are forbidden"
        )
    if ancestry.returncode != 0:
        raise PolicyError(
            f"git merge-base --is-ancestor failed for BASE={base_commit} HEAD={head_commit} "
            f"with exit code {ancestry.returncode}"
        )

    base_privacy = git(root, "show", f"{base_commit}:privacy.html")
    if base_privacy.returncode != 0:
        print(f"Policy base {base_commit} has no privacy.html; accepting a genuinely initial policy")
        return
    if base_privacy.stdout == privacy:
        return

    base_manifest = git(root, "show", f"{base_commit}:deploy/policy.json")
    if base_manifest.returncode != 0:
        raise PolicyError(
            f"privacy.html changed against {base_commit}, but base deploy/policy.json is missing; "
            "cannot verify a strict version increase"
        )
    try:
        previous = json.loads(base_manifest.stdout.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise PolicyError(f"Cannot parse deploy/policy.json at base {base_commit}") from exc
    if not isinstance(previous, dict):
        raise PolicyError(f"Base deploy/policy.json must contain an object at {base_commit}")
    previous_version = previous.get("version")
    previous_key = policy_version_key(previous_version, f"base policy version at {base_commit}")
    if current_key <= previous_key:
        raise PolicyError(
            f"privacy.html changed against {base_commit} without a policy version bump: "
            f"current {version!r} must be strictly greater than base {previous_version!r} "
            "by (date, sequence)"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    args = parser.parse_args()
    root = Path(args.root).resolve()
    try:
        metadata, privacy, parser_html = load_policy(root)
        version = metadata["version"]
        digest = metadata["sha256"]
        if parser_html.meta.get("policy-effective-date") != "2026-12-24":
            raise PolicyError("Unexpected policy effective date")
        missing_sections = {"policy-ru", "policy-en", "policy-zh"} - parser_html.section_ids
        if missing_sections:
            raise PolicyError(f"Missing no-JS policy sections: {sorted(missing_sections)}")

        main_source = (root / "assets" / "js" / "main.js").read_text(encoding="utf-8")
        if "SMARTCAPTCHA_SERVER_SECRET" in re.sub(r"/\*.*?\*/|//[^\n]*", "", main_source, flags=re.S):
            raise PolicyError("SmartCaptcha server secret must not be referenced by frontend code")

        load_server_config(root, version, digest)
        release = read_json(root / "deploy" / "test-release.json")
        public_files = set(release.get("public_files", []))
        forbidden_paths = set(release.get("forbidden_paths", []))
        if "privacy.html" not in public_files:
            raise PolicyError("privacy.html is absent from the public-file whitelist")
        if "deploy/policy.json" in public_files or "deploy/policy.json" not in forbidden_paths:
            raise PolicyError("deploy/policy.json must be excluded from static dist")

        check_version_bump(root, privacy, version)
    except (OSError, UnicodeError, json.JSONDecodeError, PolicyError, ValueError) as exc:
        print(f"POLICY CHECK FAILED: {exc}", file=sys.stderr)
        return 1

    print(f"Policy checks passed: version={version}, sha256={digest}")
    print("Frontend, server environment contract, no-JS sections and dist exclusion are synchronized")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
