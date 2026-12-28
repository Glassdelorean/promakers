#!/usr/bin/env python3
"""Offline safety tests for the pinned production frontend builder."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build_production_release


ROOT = Path(__file__).resolve().parents[2]


class BuildProductionReleaseTests(unittest.TestCase):
    def make_fixture(self) -> tempfile.TemporaryDirectory[str]:
        temporary = tempfile.TemporaryDirectory(prefix=".ci-production-build-test-", dir=ROOT)
        root = Path(temporary.name)
        config_path = ROOT / "deploy" / "production" / "release.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        paths = set(config["public_files"]) | {
            "deploy/production/release.json",
            "deploy/policy.json",
        }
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

    def run_build(
        self,
        root: Path,
        endpoint: str = build_production_release.REVIEWED_ENDPOINT,
        captcha_key: str | None = build_production_release.REVIEWED_CAPTCHA_KEY,
    ) -> tuple[int, str, str]:
        argv = [
            "build_production_release.py",
            "--root",
            str(root),
            "--config",
            "deploy/production/release.json",
            "--output",
            "dist-production",
            "--manifest",
            "production-release-manifest.json",
            "--form-endpoint",
            endpoint,
            "--commit",
            "offline-production-test",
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
            result = build_production_release.main()
        return result, stdout.getvalue(), stderr.getvalue()

    def test_build_is_pinned_to_reviewed_production_targets(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            result, stdout, stderr = self.run_build(root)
            self.assertEqual(result, 0, stderr)
            self.assertIn("PRODUCTION_BUILD_OK", stdout)

            manifest_path = root / "production-release-manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["environment"], "production")
            self.assertEqual(manifest["target_bucket"], "promakers.pro")
            self.assertEqual(manifest["form_endpoint"], build_production_release.REVIEWED_ENDPOINT)
            self.assertEqual(len(manifest["files"]), 12)
            self.assertFalse(manifest_path.is_relative_to(root / "dist-production"))

            main_js = (root / "dist-production" / "assets" / "js" / "main.js").read_text(encoding="utf-8")
            self.assertEqual(main_js.count(build_production_release.REVIEWED_ENDPOINT), 1)
            self.assertEqual(main_js.count(build_production_release.REVIEWED_CAPTCHA_KEY), 1)
            self.assertFalse((root / "dist-production" / "function").exists())
            self.assertFalse((root / "dist-production" / "products.html").exists())
            self.assertFalse((root / "dist-production" / "deploy" / "policy.json").exists())

    def test_test_and_direct_function_endpoints_are_rejected(self) -> None:
        endpoints = [
            "https://d5d1t4k5sv7jqia682ej.pzzsjmlr.apigw.yandexcloud.net/v1/leads",
            "https://functions.yandexcloud.net/d4el0gcapklb2jk5gsj3",
            "https://functions.yandexcloud.net/d4eemdav1o4qg1teo5pd",
        ]
        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint), self.make_fixture() as temporary:
                root = Path(temporary)
                result, _, stderr = self.run_build(root, endpoint=endpoint)
                self.assertEqual(result, 1)
                self.assertIn("not the reviewed production Gateway", stderr)
                self.assertFalse((root / "production-release-manifest.json").exists())
                self.assertFalse((root / "dist-production").exists())

    def test_wrong_or_server_captcha_keys_are_rejected(self) -> None:
        keys = [
            "ysc1_000000000000000000000000000000000000000000000000",
            "ysc1_dfeggpgaqunj6w13gr48rtuMwrIYnkH6brS9SnJc6ccd44c1",
            "ysc2_000000000000000000000000000000000000000000000000",
            None,
        ]
        for key in keys:
            with self.subTest(key=key), self.make_fixture() as temporary:
                root = Path(temporary)
                result, _, stderr = self.run_build(root, captcha_key=key)
                self.assertEqual(result, 1)
                self.assertIn("PROD_SMARTCAPTCHA_CLIENT_KEY", stderr)
                self.assertFalse((root / "production-release-manifest.json").exists())
                self.assertFalse((root / "dist-production").exists())

    def test_test_environment_text_in_public_source_fails_closed(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            main_path = root / "assets" / "js" / "main.js"
            main_path.write_text(
                main_path.read_text(encoding="utf-8")
                + '\nconst testHost = "promakers-test-site-b1godiplpt3a4ub9e0cb.website.yandexcloud.net";\n',
                encoding="utf-8",
            )
            result, _, stderr = self.run_build(root)
            self.assertEqual(result, 1)
            self.assertIn("Forbidden endpoint or environment value", stderr)
            self.assertFalse((root / "production-release-manifest.json").exists())
            self.assertFalse((root / "dist-production").exists())

    def test_unreviewed_public_whitelist_is_rejected(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            config_path = root / "deploy" / "production" / "release.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["public_files"].append("function/index.py")
            config_path.write_text(json.dumps(config), encoding="utf-8")

            result, _, stderr = self.run_build(root)
            self.assertEqual(result, 1)
            self.assertIn("whitelist differs", stderr)
            self.assertFalse((root / "production-release-manifest.json").exists())
            self.assertFalse((root / "dist-production").exists())

    def test_policy_sha_mismatch_fails_closed(self) -> None:
        with self.make_fixture() as temporary:
            root = Path(temporary)
            policy_path = root / "deploy" / "policy.json"
            policy = json.loads(policy_path.read_text(encoding="utf-8"))
            policy["sha256"] = "0" * 64
            policy_path.write_text(json.dumps(policy), encoding="utf-8")

            result, _, stderr = self.run_build(root)
            self.assertEqual(result, 1)
            self.assertIn("Policy SHA mismatch", stderr)
            self.assertFalse((root / "production-release-manifest.json").exists())
            self.assertFalse((root / "dist-production").exists())


if __name__ == "__main__":
    unittest.main()
