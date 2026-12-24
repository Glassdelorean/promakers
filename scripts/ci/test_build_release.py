#!/usr/bin/env python3
"""Offline release-build tests for non-public policy metadata."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_release


ROOT = Path(__file__).resolve().parents[2]
ENDPOINT = "https://functions.yandexcloud.net/d4ci0000000000000000"
CAPTCHA_KEY = "ysc1_000000000000000000000000000000000000000000000000"


class BuildReleasePolicyTests(unittest.TestCase):
    def make_fixture(self) -> tempfile.TemporaryDirectory[str]:
        temporary = tempfile.TemporaryDirectory(prefix=".ci-build-test-", dir=ROOT)
        root = Path(temporary.name)
        config = json.loads((ROOT / "deploy" / "test-release.json").read_text(encoding="utf-8"))
        paths = set(config["public_files"]) | {"deploy/test-release.json", "deploy/policy.json"}
        try:
            for relative in paths:
                source = ROOT / relative
                destination = root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
        except Exception:
            temporary.cleanup()
            raise
        return temporary

    def run_build(self, root: Path, captcha_key: str | None = CAPTCHA_KEY) -> tuple[int, str, str]:
        argv = [
            "build_release.py",
            "--root",
            str(root),
            "--config",
            "deploy/test-release.json",
            "--output",
            "dist",
            "--manifest",
            "release-manifest.json",
            "--form-endpoint",
            ENDPOINT,
            "--commit",
            "offline-test",
            "--run-id",
            "1",
            "--run-attempt",
            "1",
        ]
        if captcha_key is not None:
            argv.extend(["--captcha-client-key", captcha_key])
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            patch.object(sys, "argv", argv),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            result = build_release.main()
        return result, stdout.getvalue(), stderr.getvalue()

    def test_manifest_has_policy_metadata_but_public_release_does_not(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            result, _, stderr = self.run_build(root)
            self.assertEqual(result, 0, stderr)

            manifest_path = root / "release-manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            expected = json.loads((root / "deploy" / "policy.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["policy"], expected)
            self.assertEqual(
                manifest["policy"]["sha256"],
                hashlib.sha256((root / "privacy.html").read_bytes()).hexdigest(),
            )
            self.assertNotIn("deploy/policy.json", {item["path"] for item in manifest["files"]})
            self.assertNotIn("deploy/policy.json", manifest.get("public_files", []))
            self.assertFalse((root / "dist" / "deploy" / "policy.json").exists())
            self.assertFalse(manifest_path.is_relative_to(root / "dist"))

    def test_policy_sha_mismatch_fails_build(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            policy_path = root / "deploy" / "policy.json"
            policy = json.loads(policy_path.read_text(encoding="utf-8"))
            policy["sha256"] = "0" * 64
            policy_path.write_text(json.dumps(policy), encoding="utf-8")

            result, _, stderr = self.run_build(root)
            self.assertEqual(result, 1)
            self.assertIn("Policy SHA mismatch", stderr)
            self.assertFalse((root / "release-manifest.json").exists())

    def test_policy_version_mismatch_fails_build(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            policy_path = root / "deploy" / "policy.json"
            policy = json.loads(policy_path.read_text(encoding="utf-8"))
            policy["version"] = "2026-12-24.999"
            policy_path.write_text(json.dumps(policy), encoding="utf-8")

            result, _, stderr = self.run_build(root)
            self.assertEqual(result, 1)
            self.assertIn("policy-version differs from manifest", stderr)
            self.assertFalse((root / "release-manifest.json").exists())

    def test_public_captcha_key_is_rendered_exactly_once(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            result, _, stderr = self.run_build(root)
            self.assertEqual(result, 0, stderr)
            main_js = (root / "dist" / "assets" / "js" / "main.js").read_text(encoding="utf-8")
            self.assertEqual(main_js.count(CAPTCHA_KEY), 1)
            self.assertIn(f'const SMARTCAPTCHA_CLIENT_KEY = "{CAPTCHA_KEY}";', main_js)

    def test_missing_captcha_key_fails_build(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            result, _, stderr = self.run_build(root, captcha_key=None)
            self.assertEqual(result, 1)
            self.assertIn("TEST_SMARTCAPTCHA_CLIENT_KEY", stderr)
            self.assertFalse((root / "release-manifest.json").exists())

    def test_server_captcha_key_cannot_be_injected(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            result, _, stderr = self.run_build(root, captcha_key="ysc2_00000000000000000000")
            self.assertEqual(result, 1)
            self.assertIn("public ysc1_ key", stderr)
            self.assertFalse((root / "release-manifest.json").exists())

    def test_server_captcha_key_elsewhere_in_public_js_fails_build(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            main_path = root / "assets" / "js" / "main.js"
            main_path.write_text(
                main_path.read_text(encoding="utf-8") + '\nconst leaked = "ysc2_000000000000000000000000000000000000000000000000";\n',
                encoding="utf-8",
            )
            result, _, stderr = self.run_build(root)
            self.assertEqual(result, 1)
            self.assertIn("server key material", stderr)
            self.assertFalse((root / "release-manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
