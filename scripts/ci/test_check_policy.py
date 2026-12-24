#!/usr/bin/env python3
"""Offline tests for ancestry and strict policy-version comparisons."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import check_policy


BASE = "2" * 40
HEAD = "1" * 40
DESCENDANT = "3" * 40


def completed(stdout: bytes = b"", returncode: int = 0) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(args=["git"], returncode=returncode, stdout=stdout)


def revision(commit: str, *, ok: bool = True) -> subprocess.CompletedProcess[bytes]:
    return completed(f"{commit}\n".encode("ascii") if ok else b"", 0 if ok else 1)


def resolved_ancestor(
    *responses: subprocess.CompletedProcess[bytes], ancestry: int = 0
) -> list[subprocess.CompletedProcess[bytes]]:
    return [revision(BASE), revision(HEAD), completed(returncode=ancestry), *responses]


def policy_json(version: object) -> bytes:
    return json.dumps({"version": version}).encode("utf-8")


class CheckVersionBumpTests(unittest.TestCase):
    def run_check(
        self,
        base_ref: str,
        responses: list[subprocess.CompletedProcess[bytes]],
        *,
        privacy: bytes = b"current policy",
        version: str = "2026-12-24.2",
    ):
        with (
            patch.dict(os.environ, {"POLICY_BASE_REF": base_ref}, clear=True),
            patch.object(check_policy, "git", side_effect=responses) as git_mock,
        ):
            check_policy.check_version_bump(Path("/unused"), privacy, version)
        self.assertTrue(
            all(call.args[1] in {"rev-parse", "merge-base", "show"} for call in git_mock.call_args_list)
        )
        return git_mock

    def test_missing_base_fails_without_git_fallback(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(check_policy, "git") as git_mock,
            self.assertRaisesRegex(check_policy.PolicyError, "POLICY_BASE_REF is required"),
        ):
            check_policy.check_version_bump(Path("/unused"), b"policy", "2026-12-24.2")
        git_mock.assert_not_called()

    def test_all_zero_first_push_base_fails_without_git(self) -> None:
        with (
            patch.dict(os.environ, {"POLICY_BASE_REF": "0" * 40}, clear=True),
            patch.object(check_policy, "git") as git_mock,
            self.assertRaisesRegex(check_policy.PolicyError, "all-zero first-push"),
        ):
            check_policy.check_version_bump(Path("/unused"), b"policy", "2026-12-24.2")
        git_mock.assert_not_called()

    def test_ambiguous_base_name_fails_without_git(self) -> None:
        with (
            patch.dict(os.environ, {"POLICY_BASE_REF": "main"}, clear=True),
            patch.object(check_policy, "git") as git_mock,
            self.assertRaisesRegex(check_policy.PolicyError, "unambiguous full commit SHA"),
        ):
            check_policy.check_version_bump(Path("/unused"), b"policy", "2026-12-24.2")
        git_mock.assert_not_called()

    def test_malformed_current_version_fails_without_git(self) -> None:
        for version in ("2026-12-24", "2026-13-01.1", "2026-12-24.01", "not-a-version"):
            with self.subTest(version=version):
                with (
                    patch.dict(os.environ, {"POLICY_BASE_REF": BASE}, clear=True),
                    patch.object(check_policy, "git") as git_mock,
                    self.assertRaisesRegex(check_policy.PolicyError, "current policy version"),
                ):
                    check_policy.check_version_bump(Path("/unused"), b"policy", version)
                git_mock.assert_not_called()

    def test_unavailable_base_fails_with_checkout_instruction(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "fetch-depth: 0"):
            self.run_check(BASE, [revision(BASE, ok=False)])

    def test_base_resolving_to_head_fails_self_comparison(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "self-comparison"):
            self.run_check(BASE, [revision(HEAD), revision(HEAD)])

    def test_unrelated_base_fails_ancestry_check(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "not an ancestor"):
            self.run_check(BASE, resolved_ancestor(ancestry=1))

    def test_descendant_base_fails_ancestry_check(self) -> None:
        responses = [revision(DESCENDANT), revision(HEAD), completed(returncode=1)]
        with self.assertRaisesRegex(check_policy.PolicyError, "descendant bases are forbidden"):
            self.run_check(DESCENDANT, responses)

    def test_merge_base_execution_error_fails_explicitly(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "merge-base --is-ancestor failed.*128"):
            self.run_check(BASE, resolved_ancestor(ancestry=128))

    def test_valid_ancestor_is_checked_before_unchanged_policy_passes(self) -> None:
        git_mock = self.run_check(
            BASE,
            resolved_ancestor(completed(b"current policy")),
        )
        self.assertEqual(
            git_mock.call_args_list[2].args[1:],
            ("merge-base", "--is-ancestor", BASE, HEAD),
        )

    def test_changed_privacy_with_same_version_fails(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "must be strictly greater"):
            self.run_check(
                BASE,
                resolved_ancestor(completed(b"previous policy"), completed(policy_json("2026-12-24.2"))),
            )

    def test_sequence_rollback_fails(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "must be strictly greater"):
            self.run_check(
                BASE,
                resolved_ancestor(completed(b"previous policy"), completed(policy_json("2026-12-24.3"))),
                version="2026-12-24.2",
            )

    def test_reused_older_date_with_different_content_fails(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "must be strictly greater"):
            self.run_check(
                BASE,
                resolved_ancestor(completed(b"different previous policy"), completed(policy_json("2026-12-25.1"))),
                version="2026-12-24.2",
            )

    def test_sequence_increase_passes(self) -> None:
        self.run_check(
            BASE,
            resolved_ancestor(completed(b"previous policy"), completed(policy_json("2026-12-24.1"))),
            version="2026-12-24.2",
        )

    def test_date_increase_passes_with_sequence_reset(self) -> None:
        self.run_check(
            BASE,
            resolved_ancestor(completed(b"previous policy"), completed(policy_json("2026-12-24.9"))),
            version="2026-12-25.1",
        )

    def test_genuinely_initial_policy_is_explicitly_reported(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.run_check(BASE, resolved_ancestor(completed(returncode=1)))
        self.assertIn("accepting a genuinely initial policy", output.getvalue())

    def test_missing_base_metadata_is_not_a_bypass_for_existing_policy(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "base deploy/policy.json is missing"):
            self.run_check(
                BASE,
                resolved_ancestor(completed(b"previous policy"), completed(returncode=1)),
            )

    def test_malformed_base_policy_json_fails_closed(self) -> None:
        with self.assertRaisesRegex(check_policy.PolicyError, "Cannot parse deploy/policy.json"):
            self.run_check(
                BASE,
                resolved_ancestor(completed(b"previous policy"), completed(b"not-json")),
            )

    def test_malformed_base_version_fails_closed(self) -> None:
        for version in (None, "2026-02-30.1", "2026-12-24.01", "old"):
            with self.subTest(version=version):
                with self.assertRaisesRegex(check_policy.PolicyError, "base policy version"):
                    self.run_check(
                        BASE,
                        resolved_ancestor(
                            completed(b"previous policy"), completed(policy_json(version))
                        ),
                    )


if __name__ == "__main__":
    unittest.main()
