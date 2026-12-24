from __future__ import annotations

import base64
import copy
import unittest
from concurrent.futures import ThreadPoolExecutor

from fakes import (
    FakeCaptcha,
    FakeLark,
    Harness,
    make_event,
    micros,
    response_json,
    valid_payload,
)
from providers import CaptchaValidationFailed, IndeterminateLarkError


class FencingInterleavingTests(unittest.TestCase):
    def test_takeover_b_completes_then_late_a_complete_is_noop_no_notification(self):
        lark = FakeLark(["record-A", "record-B"])
        lark.block_first = True
        h = Harness(lark=lark)
        event = make_event()
        executor = ThreadPoolExecutor(max_workers=2)
        try:
            a = executor.submit(h.app.handle, event)
            self.assertTrue(lark.started.wait(5))
            h.clock.advance(46)
            b = executor.submit(h.app.handle, event)
            b_response = b.result(5)
            self.assertEqual(200, b_response["statusCode"], b_response)
            self.assertEqual("record-B", response_json(b_response)["recordId"])
            lark.release.set()
            a_response = a.result(5)
        finally:
            lark.release.set()
            executor.shutdown(wait=True)

        self.assertEqual(409, a_response["statusCode"])
        self.assertEqual("stale_attempt", response_json(a_response)["code"])
        key = event["headers"]["Idempotency-Key"]
        row = h.store.requests[key]
        self.assertEqual("completed", row["status"])
        self.assertEqual("record-B", row["record_id"])
        self.assertEqual(2, row["fencing_token"])
        self.assertEqual(2, row["attempt_count"])
        self.assertEqual(1, len(h.notifier.calls))
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(2, len(lark.calls))
        self.assertEqual({key}, {call[1] for call in lark.calls})

    def test_takeover_b_completes_then_late_a_fail_cannot_change_outcome(self):
        lark = FakeLark([IndeterminateLarkError(), "record-B"])
        lark.block_first = True
        h = Harness(lark=lark)
        event = make_event()
        executor = ThreadPoolExecutor(max_workers=2)
        try:
            a = executor.submit(h.app.handle, event)
            self.assertTrue(lark.started.wait(5))
            h.clock.advance(46)
            b = executor.submit(h.app.handle, event)
            self.assertEqual(200, b.result(5)["statusCode"])
            lark.release.set()
            a_response = a.result(5)
        finally:
            lark.release.set()
            executor.shutdown(wait=True)

        self.assertEqual(409, a_response["statusCode"])
        row = h.store.requests[event["headers"]["Idempotency-Key"]]
        self.assertEqual("completed", row["status"])
        self.assertEqual("record-B", row["record_id"])
        self.assertEqual(2, row["fencing_token"])
        self.assertEqual(1, len(h.notifier.calls))

    def test_stale_captcha_success_cannot_overwrite_b_receipt_or_request(self):
        captcha = FakeCaptcha([None, None])
        captcha.block_first = True
        h = Harness(captcha=captcha)
        event = make_event()
        executor = ThreadPoolExecutor(max_workers=2)
        try:
            a = executor.submit(h.app.handle, event)
            self.assertTrue(captcha.started.wait(5))
            h.clock.advance(46)
            b = executor.submit(h.app.handle, event)
            self.assertEqual(200, b.result(5)["statusCode"])
            captcha.release.set()
            a_response = a.result(5)
        finally:
            captcha.release.set()
            executor.shutdown(wait=True)

        self.assertEqual(409, a_response["statusCode"])
        key = event["headers"]["Idempotency-Key"]
        self.assertEqual("completed", h.store.requests[key]["status"])
        receipt = next(iter(h.store.receipts.values()))
        self.assertEqual("valid", receipt["status"])
        self.assertEqual(2, receipt["owner_fencing_token"])
        self.assertEqual(2, len(captcha.calls))
        self.assertEqual(1, len(h.lark.calls))
        self.assertEqual(1, len(h.notifier.calls))

    def test_stale_captcha_failure_cannot_overwrite_b_receipt_or_request(self):
        captcha = FakeCaptcha([CaptchaValidationFailed(), None])
        captcha.block_first = True
        h = Harness(captcha=captcha)
        event = make_event()
        executor = ThreadPoolExecutor(max_workers=2)
        try:
            a = executor.submit(h.app.handle, event)
            self.assertTrue(captcha.started.wait(5))
            h.clock.advance(46)
            b = executor.submit(h.app.handle, event)
            self.assertEqual(200, b.result(5)["statusCode"])
            captcha.release.set()
            a_response = a.result(5)
        finally:
            captcha.release.set()
            executor.shutdown(wait=True)

        self.assertEqual(409, a_response["statusCode"])
        key = event["headers"]["Idempotency-Key"]
        self.assertEqual("completed", h.store.requests[key]["status"])
        self.assertEqual("valid", next(iter(h.store.receipts.values()))["status"])
        self.assertEqual(1, len(h.notifier.calls))


class StrictCaptchaBindingTests(unittest.TestCase):
    def test_completed_replay_with_different_token_is_strict_409(self):
        h = Harness()
        event = make_event()
        self.assertEqual(200, h.app.handle(event)["statusCode"])
        counters = copy.deepcopy(h.store.counters)
        payload = valid_payload()
        payload["captcha_token"] = "different-token"
        response = h.app.handle(make_event(payload, key=event["headers"]["Idempotency-Key"]))
        self.assertEqual(409, response["statusCode"])
        self.assertEqual("idempotency_conflict", response_json(response)["code"])
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, h.store.requests[event["headers"]["Idempotency-Key"]]["attempt_count"])
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))

    def test_active_processing_with_different_token_is_409_without_takeover(self):
        lark = FakeLark()
        lark.block_first = True
        h = Harness(lark=lark)
        event = make_event()
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            first = executor.submit(h.app.handle, event)
            self.assertTrue(lark.started.wait(5))
            counters = copy.deepcopy(h.store.counters)
            payload = valid_payload()
            payload["captcha_token"] = "different-token"
            response = h.app.handle(make_event(payload, key=event["headers"]["Idempotency-Key"]))
            self.assertEqual(409, response["statusCode"])
            self.assertEqual(counters, h.store.counters)
            self.assertEqual(1, h.store.requests[event["headers"]["Idempotency-Key"]]["attempt_count"])
            self.assertEqual(1, len(h.captcha.calls))
            self.assertEqual(1, len(lark.calls))
            lark.release.set()
            self.assertEqual(200, first.result(5)["statusCode"])
        finally:
            lark.release.set()
            executor.shutdown(wait=True)

    def test_terminal_failure_with_different_token_is_409_before_terminal_response(self):
        h = Harness(captcha=FakeCaptcha([CaptchaValidationFailed()]))
        event = make_event()
        self.assertEqual(403, h.app.handle(event)["statusCode"])
        counters = copy.deepcopy(h.store.counters)
        payload = valid_payload()
        payload["captcha_token"] = "different-token"
        response = h.app.handle(make_event(payload, key=event["headers"]["Idempotency-Key"]))
        self.assertEqual(409, response["statusCode"])
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, h.store.requests[event["headers"]["Idempotency-Key"]]["attempt_count"])
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual([], h.lark.calls)


class LogicalExpiryTests(unittest.TestCase):
    def test_expired_completed_row_is_not_replayed_when_ttl_is_delayed(self):
        h = Harness()
        event = make_event()
        self.assertEqual(200, h.app.handle(event)["statusCode"])
        row = h.store.requests[event["headers"]["Idempotency-Key"]]
        row["expire_at"] = micros(h.clock() - 1)
        counters = copy.deepcopy(h.store.counters)
        response = h.app.handle(event)
        self.assertEqual(409, response["statusCode"])
        self.assertEqual("idempotency_expired", response_json(response)["code"])
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))

    def test_expired_processing_row_is_not_returned_as_active_lease(self):
        h = Harness()
        event = make_event()
        key = event["headers"]["Idempotency-Key"]
        # Build a real first attempt, then simulate a delayed TTL row on retry.
        h.lark.outcomes = [IndeterminateLarkError()]
        self.assertEqual(503, h.app.handle(event)["statusCode"])
        row = h.store.requests[key]
        row["status"] = "processing"
        row["lease_expires_at_ms"] = int(h.clock() * 1000) + 30_000
        row["expire_at"] = micros(h.clock() - 1)
        counters = copy.deepcopy(h.store.counters)
        response = h.app.handle(event)
        self.assertEqual(409, response["statusCode"])
        self.assertEqual("idempotency_expired", response_json(response)["code"])
        self.assertEqual(counters, h.store.counters)

    def test_expired_receipt_cannot_authorize_retry_when_ttl_is_delayed(self):
        h = Harness(lark=FakeLark([IndeterminateLarkError()]))
        event = make_event()
        self.assertEqual(503, h.app.handle(event)["statusCode"])
        receipt = next(iter(h.store.receipts.values()))
        receipt["expire_at"] = micros(h.clock() - 1)
        counters = copy.deepcopy(h.store.counters)
        response = h.app.handle(event)
        self.assertEqual(403, response["statusCode"])
        self.assertEqual("captcha_expired", response_json(response)["code"])
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, h.store.requests[event["headers"]["Idempotency-Key"]]["attempt_count"])
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))

    def test_retry_and_completion_do_not_extend_retention_deadlines(self):
        h = Harness(lark=FakeLark([IndeterminateLarkError(), "record-B"]))
        event = make_event()
        self.assertEqual(503, h.app.handle(event)["statusCode"])
        key = event["headers"]["Idempotency-Key"]
        request_expiry = h.store.requests[key]["expire_at"]
        receipt_expiry = next(iter(h.store.receipts.values()))["expire_at"]
        h.clock.advance(100)
        self.assertEqual(200, h.app.handle(event)["statusCode"])
        self.assertEqual(request_expiry, h.store.requests[key]["expire_at"])
        self.assertEqual(receipt_expiry, next(iter(h.store.receipts.values()))["expire_at"])


class PayloadV2RegressionTests(unittest.TestCase):
    def test_api_gateway_v2_method_body_base64_and_source_ip(self):
        h = Harness()
        event = make_event(version=2, source_ip="2001:db8::42")
        self.assertNotIn("httpMethod", event)
        self.assertEqual("POST", event["requestContext"]["http"]["method"])
        event["body"] = base64.b64encode(event["body"].encode()).decode()
        event["isBase64Encoded"] = True
        response = h.app.handle(event)
        self.assertEqual(200, response["statusCode"], response)
        self.assertEqual("2001:db8::42", h.captcha.calls[0][1])

    def test_v2_context_method_takes_precedence_and_v1_fallback_remains(self):
        h = Harness()
        event = make_event(version=2)
        event["requestContext"]["http"]["method"] = "GET"
        event["httpMethod"] = "POST"
        self.assertEqual(405, h.app.handle(event)["statusCode"])
        self.assertEqual([], h.captcha.calls)
        v1 = make_event(version=1)
        v1["httpMethod"] = "GET"
        self.assertEqual(405, h.app.handle(v1)["statusCode"])


if __name__ == "__main__":
    unittest.main()
