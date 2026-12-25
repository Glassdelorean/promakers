from __future__ import annotations

import importlib
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fakes import FUNCTION, Harness, make_event, micros  # noqa: F401
from store import rate_subjects, request_hash, token_hash


fake_ydb = types.ModuleType("ydb")
fake_ydb.PrimitiveType = SimpleNamespace(Timestamp="SDK_TIMESTAMP")
fake_ydb.QuerySerializableReadWrite = lambda: object()
with patch.dict(sys.modules, {"ydb": fake_ydb}):
    ydb_store = importlib.import_module("ydb_store")


class FakeResultSet:
    def __init__(self, rows):
        self.rows = rows


class FakeResults:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return [FakeResultSet(self.rows)]

    def __exit__(self, *args):
        return False


class FakeTx:
    def __init__(self, request_row=None, receipt_row=None):
        self.request_row = request_row
        self.receipt_row = receipt_row
        self.calls = []
        self.committed = False
        self.rolled_back = False

    def execute(self, query, parameters):
        self.calls.append((query, parameters))
        if "SELECT idempotency_key" in query:
            rows = [self.request_row] if self.request_row is not None else []
        elif "SELECT token_hash" in query:
            rows = [self.receipt_row] if self.receipt_row is not None else []
        else:
            rows = []
        return FakeResults(rows)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


class FakeSession:
    def __init__(self, tx):
        self.tx = tx

    def transaction(self, mode):
        return SimpleNamespace(begin=lambda: self.tx)


class FakePool:
    def __init__(self, tx):
        self.tx = tx

    def retry_operation_sync(self, callee):
        return callee(FakeSession(self.tx))


def request_row(key, req_hash, captcha_hash, now, **overrides):
    values = dict(
        idempotency_key=key,
        request_hash=req_hash,
        status="retryable",
        lease_expires_at_ms=0,
        attempt_count=1,
        fencing_token=1,
        captcha_token_hash=captcha_hash,
        captcha_valid=False,
        lead_id="original-lead",
        lark_client_token=key,
        record_id="",
        response_json="",
        error_status=503,
        error_code="lark_outcome_unknown",
        created_at=micros(now - 100) + 123,
        expire_at=micros(now + 1000) + 456,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def receipt_row(key, now, **overrides):
    values = dict(
        token_hash="captcha-hash",
        owner_key=key,
        owner_fencing_token=1,
        status="valid",
        lease_expires_at_ms=0,
        created_at=micros(now - 90) + 789,
        expire_at=micros(now + 900) + 987,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class YDBTimestampTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000.25
        self.harness = Harness()
        self.event = make_event()
        self.request = __import__("validation").parse_request(self.event, self.harness.config)
        self.req_hash = request_hash(self.request)
        self.captcha_hash = token_hash(self.request.captcha_token)
        self.key = self.request.idempotency_key

    def store(self, req=None, receipt=None):
        tx = FakeTx(req, receipt)
        store = object.__new__(ydb_store.YDBStore)
        store.pool = FakePool(tx)
        return store, tx

    def claim(self, store):
        return store.claim(
            self.request,
            self.req_hash,
            self.captcha_hash,
            "new-lead",
            rate_subjects(self.request, self.harness.config.rate_limit_pepper),
            self.now,
            45,
            30,
            5,
        )

    def test_retry_preserves_and_types_sdk_int_created_updated_expire(self):
        req = request_row(self.key, self.req_hash, self.captcha_hash, self.now)
        receipt = receipt_row(self.key, self.now)
        store, tx = self.store(req, receipt)
        result = self.claim(store)
        self.assertEqual("acquired", result.action)
        self.assertEqual(2, result.fencing_token)
        self.assertTrue(result.captcha_valid)
        request_upsert = next(params for query, params in tx.calls if "UPSERT INTO `form_idempotency`" in query)
        for name in ["$created", "$updated", "$expire"]:
            value, type_marker = request_upsert[name]
            self.assertIsInstance(value, datetime)
            self.assertEqual("SDK_TIMESTAMP", type_marker)
        self.assertEqual(
            datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=req.created_at),
            request_upsert["$created"][0],
        )
        self.assertEqual(
            datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=req.expire_at),
            request_upsert["$expire"][0],
        )
        for query, params in tx.calls:
            if "UPSERT INTO `form_rate_counters`" in query:
                self.assertEqual("SDK_TIMESTAMP", params["$expire"][1])
        self.assertTrue(tx.committed)

    def test_counter_expiry_converts_window_end_from_epoch_seconds(self):
        store, tx = self.store()
        result = self.claim(store)
        self.assertEqual("acquired", result.action)
        counter_upserts = [
            params for query, params in tx.calls if "UPSERT INTO `form_rate_counters`" in query
        ]
        self.assertEqual(4, len(counter_upserts))
        for params in counter_upserts:
            expected = datetime.fromtimestamp(params["$start"] + params["$window"], timezone.utc)
            self.assertEqual(expected, params["$expire"][0])
            self.assertEqual("SDK_TIMESTAMP", params["$expire"][1])
            self.assertGreater(params["$expire"][0].timestamp(), self.now)
        self.assertTrue(tx.committed)

    def test_lease_takeover_retypes_receipt_int_timestamps_without_extension(self):
        req = request_row(self.key, self.req_hash, self.captcha_hash, self.now, status="processing")
        receipt = receipt_row(
            self.key,
            self.now,
            status="validating",
            lease_expires_at_ms=int(self.now * 1000) - 1,
        )
        store, tx = self.store(req, receipt)
        result = self.claim(store)
        self.assertFalse(result.captcha_valid)
        receipt_upsert = next(params for query, params in tx.calls if "UPSERT INTO `form_captcha_receipts`" in query)
        self.assertEqual(2, receipt_upsert["$fencing"])
        for name in ["$created", "$updated", "$expire"]:
            self.assertEqual("SDK_TIMESTAMP", receipt_upsert[name][1])
        self.assertEqual(receipt.created_at, micros(self.now - 90) + 789)
        self.assertEqual(
            datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=receipt.expire_at),
            receipt_upsert["$expire"][0],
        )

    def test_strict_token_conflict_precedes_completed_and_counters(self):
        req = request_row(
            self.key,
            self.req_hash,
            self.captcha_hash,
            self.now,
            status="completed",
            response_json='{"ok":true}',
        )
        store, tx = self.store(req, None)
        original_hash = self.captcha_hash
        self.captcha_hash = "different-token-hash"
        try:
            result = self.claim(store)
        finally:
            self.captcha_hash = original_hash
        self.assertEqual("conflict", result.action)
        self.assertEqual(1, len(tx.calls))
        self.assertNotIn("form_rate_counters", tx.calls[0][0])

    def test_expired_sdk_int_request_is_logically_rejected(self):
        req = request_row(
            self.key,
            self.req_hash,
            self.captcha_hash,
            self.now,
            status="completed",
            expire_at=micros(self.now - 1),
        )
        store, tx = self.store(req, None)
        self.assertEqual("request_expired", self.claim(store).action)
        self.assertEqual(1, len(tx.calls))

    def test_stale_complete_returns_false_before_update(self):
        req = request_row(
            self.key,
            self.req_hash,
            self.captcha_hash,
            self.now,
            status="processing",
            fencing_token=2,
            lease_expires_at_ms=int(self.now * 1000) + 10_000,
        )
        store, tx = self.store(req, None)
        applied = store.complete_request(
            self.key, self.req_hash, 1, "record-A", "{}", self.now
        )
        self.assertFalse(applied)
        self.assertEqual(1, len(tx.calls))
        self.assertTrue(tx.committed)

    def test_current_complete_uses_fencing_lease_expiry_and_typed_now(self):
        req = request_row(
            self.key,
            self.req_hash,
            self.captcha_hash,
            self.now,
            status="processing",
            fencing_token=2,
            lease_expires_at_ms=int(self.now * 1000) + 10_000,
        )
        store, tx = self.store(req, None)
        applied = store.complete_request(
            self.key, self.req_hash, 2, "record-B", "{}", self.now
        )
        self.assertTrue(applied)
        query, params = tx.calls[-1]
        self.assertIn("status = 'processing'", query)
        self.assertIn("fencing_token = $fencing", query)
        self.assertIn("lease_expires_at_ms > $now_ms", query)
        self.assertIn("expire_at > $now_ts", query)
        self.assertEqual("SDK_TIMESTAMP", params["$updated"][1])
        self.assertEqual("SDK_TIMESTAMP", params["$now_ts"][1])

    def test_stale_captcha_receipt_fence_blocks_both_updates(self):
        req = request_row(
            self.key,
            self.req_hash,
            self.captcha_hash,
            self.now,
            status="processing",
            fencing_token=2,
            lease_expires_at_ms=int(self.now * 1000) + 10_000,
        )
        receipt = receipt_row(
            self.key,
            self.now,
            status="validating",
            owner_fencing_token=1,
            lease_expires_at_ms=int(self.now * 1000) + 10_000,
        )
        store, tx = self.store(req, receipt)
        applied = store.finish_captcha(
            self.key, self.req_hash, self.captcha_hash, 2, "valid", self.now
        )
        self.assertFalse(applied)
        self.assertEqual(2, len(tx.calls))


if __name__ == "__main__":
    unittest.main()
