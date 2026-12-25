from __future__ import annotations

import copy
import json
import sys
import unittest
import uuid
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
TESTS = SITE / "tests"
ACCEPTANCE = SITE / "deploy" / "acceptance"
for directory in (TESTS, ACCEPTANCE):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from fakes import FakeStore, FakeClock
import lark_dedup
import ydb_fencing
from lark_dedup import parse_lockbox_payload, run_dedup
from ydb_fencing import acceptance_config, run_scenario


class RealStoreHarnessOfflineTests(unittest.TestCase):
    """Exercise the acceptance harness itself with the SDK-like fake store."""

    def test_policy_metadata_matches_reviewed_release_policy(self):
        policy = json.loads((SITE / "deploy" / "policy.json").read_text(encoding="utf-8"))
        for module in (ydb_fencing, lark_dedup):
            self.assertEqual(policy["version"], module.POLICY_VERSION)
            self.assertEqual(policy["sha256"], module.POLICY_SHA256)

    def _check(self, scenario: str) -> None:
        clock = FakeClock()
        result = run_scenario(
            FakeStore(),
            scenario,
            config=acceptance_config(),
            clock=clock,
            wait=clock.advance,
        )
        self.assertTrue(result["passed"])
        self.assertTrue(all(result["checks"].values()))
        self.assertEqual(409, result["aStatus"])
        self.assertEqual("stale_attempt", result["aCode"])
        self.assertEqual(200, result["bStatus"])
        self.assertEqual(200, result["replayStatus"])
        self.assertEqual(2, result["fencingToken"])
        self.assertEqual(2, result["attemptCount"])
        self.assertEqual(1, result["notificationCount"])

    def test_captcha_late_success(self):
        self._check("captcha_success")

    def test_captcha_late_failure(self):
        self._check("captcha_failure")

    def test_lark_late_success(self):
        self._check("lark_success")

    def test_lark_late_failure(self):
        self._check("lark_failure")


class FakeDedupLark:
    def __init__(self, deduplicates: bool = True):
        self.app_token = "test-app-token"
        self.table_id = "test-table"
        self.deduplicates = deduplicates
        self.by_token = {}
        self.rows = []
        self.create_count = 0

    def create_record(self, fields, client_token):
        self.create_count += 1
        if self.deduplicates and client_token in self.by_token:
            return self.by_token[client_token]
        record_id = f"record-{self.create_count}"
        self.by_token[client_token] = record_id
        self.rows.append((record_id, copy.deepcopy(fields)))
        return record_id

    def _tenant_token(self):
        return "fake-token"

    def _post_json(self, url, payload, bearer=""):
        self.search_url = url
        self.search_payload = copy.deepcopy(payload)
        lead_id = payload["filter"]["conditions"][0]["value"][0]
        return {
            "code": 0,
            "data": {
                "items": [
                    {"record_id": record_id, "fields": {"lead_id": fields["lead_id"]}}
                    for record_id, fields in self.rows
                    if fields["lead_id"] == lead_id
                ]
            },
        }


class LarkDedupHarnessTests(unittest.TestCase):
    def test_lockbox_payload_supports_both_json_key_styles(self):
        entries = [
            {"key": "LARK_APP_SECRET", "text_value": "not-a-real-secret"},
            {"key": "LARK_APP_TOKEN", "textValue": "test-app-token"},
        ]
        for payload in ({"entries": entries}, {"entries": copy.deepcopy(entries)}):
            values = parse_lockbox_payload(payload)
            self.assertEqual("not-a-real-secret", values["LARK_APP_SECRET"])
            self.assertEqual("test-app-token", values["LARK_APP_TOKEN"])

    def test_immediate_retry_requires_same_id_and_one_search_row(self):
        provider = FakeDedupLark()
        result = run_dedup(provider, str(uuid.uuid4()), str(uuid.uuid4()))
        self.assertTrue(result["passed"])
        self.assertEqual(2, provider.create_count)
        self.assertEqual(1, result["matchingLogicalRows"])
        self.assertTrue(result["sameResponseRecordId"])
        self.assertTrue(result["returnedRecordInSearch"])
        self.assertEqual(
            provider.app_token + "/tables/" + provider.table_id + "/records/search",
            provider.search_url.split("/apps/", 1)[1],
        )

    def test_two_rows_fail_acceptance(self):
        provider = FakeDedupLark(deduplicates=False)
        result = run_dedup(provider, str(uuid.uuid4()), str(uuid.uuid4()))
        self.assertFalse(result["passed"])
        self.assertFalse(result["sameResponseRecordId"])
        self.assertEqual(2, result["matchingLogicalRows"])


if __name__ == "__main__":
    unittest.main()
