from __future__ import annotations

import copy
import json
import unittest
import uuid

from fakes import (
    FakeCaptcha,
    FakeClock,
    FakeLark,
    FakeNotifier,
    Harness,
    assert_no_external_calls,
    make_event,
    response_json,
    valid_payload,
)
from providers import CaptchaUnavailable, CaptchaValidationFailed, IndeterminateLarkError, LarkError


class ApplicationTests(unittest.TestCase):
    def test_success_is_technical_and_maps_all_server_fields(self):
        h = Harness()
        event = make_event()
        response = h.app.handle(event)
        body = response_json(response)
        self.assertEqual(200, response["statusCode"])
        self.assertTrue(body["ok"])
        self.assertEqual("record-1", body["recordId"])
        self.assertEqual(body["leadId"], uuid.UUID(body["leadId"]).hex and str(uuid.UUID(body["leadId"])))
        fields, client_token = h.lark.calls[0]
        self.assertEqual(event["headers"]["Idempotency-Key"], client_token)
        self.assertEqual(body["leadId"], fields["lead_id"])
        self.assertEqual(h.config.policy_version, fields["policy_version"])
        self.assertEqual(h.config.policy_sha256, fields["policy_sha256"])
        self.assertEqual("ru", fields["locale"])
        self.assertEqual("promakers.pro", fields["source"])
        self.assertTrue(fields["consented_at_utc"].endswith("+00:00") or fields["consented_at_utc"].endswith("Z"))
        for value in [event["body"], "captcha-token", "203.0.113.10"]:
            self.assertNotIn(value, response["body"])

    def test_notification_has_no_personal_data_and_failure_does_not_change_success(self):
        notifier = FakeNotifier(raises=True)
        h = Harness(notifier=notifier)
        with self.assertLogs("promakers.form", level="ERROR") as logs:
            response = h.app.handle(make_event())
        self.assertEqual(200, response["statusCode"])
        self.assertIn("exception_type=RuntimeError", "\n".join(logs.output))
        self.assertNotIn("sensitive fake failure", "\n".join(logs.output))
        self.assertEqual(1, len(notifier.calls))
        self.assertEqual({"lead_id", "source", "created_at_utc"}, set(notifier.calls[0]))
        serialized = json.dumps(notifier.calls[0])
        for secret in ["Иван", "ivan@example.com", "+7 (999)", "Нужна разработка", "captcha-token", "203.0.113.10"]:
            self.assertNotIn(secret, serialized)

    def test_completed_replay_returns_identical_response_without_side_effects(self):
        h = Harness()
        event = make_event()
        first = h.app.handle(event)
        counters = copy.deepcopy(h.store.counters)
        second = h.app.handle(event)
        self.assertEqual(200, second["statusCode"])
        self.assertEqual(response_json(first), response_json(second))
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))
        self.assertEqual(1, len(h.notifier.calls))

    def test_same_key_different_payload_conflicts_before_external_calls(self):
        h = Harness()
        event = make_event()
        self.assertEqual(200, h.app.handle(event)["statusCode"])
        counters = copy.deepcopy(h.store.counters)
        payload = valid_payload()
        payload["fields"]["message"] = "Changed"
        changed = make_event(payload, key=event["headers"]["Idempotency-Key"])
        response = h.app.handle(changed)
        self.assertEqual(409, response["statusCode"])
        self.assertEqual("idempotency_conflict", response_json(response)["code"])
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))

    def test_captcha_failure_is_403_and_terminal_for_key(self):
        h = Harness(captcha=FakeCaptcha([CaptchaValidationFailed()]))
        event = make_event()
        first = h.app.handle(event)
        self.assertEqual(403, first["statusCode"])
        self.assertEqual("captcha_failed", response_json(first)["code"])
        self.assertEqual([], h.lark.calls)
        self.assertEqual([], h.notifier.calls)
        counters = copy.deepcopy(h.store.counters)
        second = h.app.handle(event)
        self.assertEqual(403, second["statusCode"])
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, len(h.captcha.calls))

    def test_captcha_unavailable_is_fail_closed_503_and_retryable(self):
        h = Harness(captcha=FakeCaptcha([CaptchaUnavailable(), None]))
        event = make_event()
        first = h.app.handle(event)
        self.assertEqual(503, first["statusCode"])
        self.assertEqual("captcha_unavailable", response_json(first)["code"])
        self.assertEqual("5", first["headers"]["Retry-After"])
        self.assertEqual([], h.lark.calls)
        second = h.app.handle(event)
        self.assertEqual(200, second["statusCode"])
        self.assertEqual(2, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))

    def test_captcha_receipt_has_one_owner_across_different_keys(self):
        h = Harness()
        first = make_event()
        self.assertEqual(200, h.app.handle(first)["statusCode"])
        counters = copy.deepcopy(h.store.counters)
        replay = h.app.handle(make_event())
        self.assertEqual(409, replay["statusCode"])
        self.assertEqual("captcha_replayed", response_json(replay)["code"])
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))
        self.assertEqual(1, len(h.store.requests))

    def test_lark_timeout_then_retry_reuses_captcha_lead_and_client_token(self):
        h = Harness(lark=FakeLark([IndeterminateLarkError(), "record-after-retry"]))
        event = make_event()
        first = h.app.handle(event)
        self.assertEqual(503, first["statusCode"])
        self.assertEqual("lark_outcome_unknown", response_json(first)["code"])
        key = event["headers"]["Idempotency-Key"]
        lead_id = h.store.requests[key]["lead_id"]
        second = h.app.handle(event)
        self.assertEqual(200, second["statusCode"])
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(2, len(h.lark.calls))
        self.assertEqual([key, key], [call[1] for call in h.lark.calls])
        self.assertEqual([lead_id, lead_id], [call[0]["lead_id"] for call in h.lark.calls])
        self.assertEqual("record-after-retry", response_json(second)["recordId"])

    def test_same_key_cannot_swap_captcha_during_retry(self):
        h = Harness(lark=FakeLark([IndeterminateLarkError()]))
        event = make_event()
        self.assertEqual(503, h.app.handle(event)["statusCode"])
        payload = valid_payload()
        payload["captcha_token"] = "new-captcha-token"
        changed = make_event(payload, key=event["headers"]["Idempotency-Key"])
        response = h.app.handle(changed)
        self.assertEqual(409, response["statusCode"])
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))

    def test_definitive_lark_rejection_does_not_leak_provider_text(self):
        h = Harness(lark=FakeLark([LarkError("secret provider response")]))
        event = make_event()
        first = h.app.handle(event)
        self.assertEqual(502, first["statusCode"])
        self.assertNotIn("secret provider response", first["body"])
        self.assertEqual("lark_rejected", response_json(first)["code"])
        second = h.app.handle(event)
        self.assertEqual(502, second["statusCode"])
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))

    def test_attempt_count_is_capped_at_five(self):
        outcomes = [IndeterminateLarkError()] * 5
        h = Harness(lark=FakeLark(outcomes))
        event = make_event()
        for attempt in range(1, 6):
            response = h.app.handle(event)
            self.assertEqual(503, response["statusCode"])
            self.assertEqual(attempt, h.store.requests[event["headers"]["Idempotency-Key"]]["attempt_count"])
        counters = copy.deepcopy(h.store.counters)
        response = h.app.handle(event)
        self.assertEqual(429, response["statusCode"])
        self.assertEqual("attempts_exceeded", response_json(response)["code"])
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(5, len(h.lark.calls))
        self.assertEqual(len({call[1] for call in h.lark.calls}), 1)

    def test_ip_five_per_ten_minutes_and_retry_after(self):
        clock = FakeClock(1_800_000_001)
        h = Harness(clock=clock)
        for index in range(5):
            payload = valid_payload()
            payload["captcha_token"] = f"token-{index}"
            self.assertEqual(200, h.app.handle(make_event(payload))["statusCode"])
        before = len(h.captcha.calls)
        response = h.app.handle(make_event())
        self.assertEqual(429, response["statusCode"])
        self.assertEqual("599", response["headers"]["Retry-After"])
        self.assertEqual(before, len(h.captcha.calls))
        self.assertEqual(5, len(h.lark.calls))
        self.assertEqual([], h.notifier.calls[5:])

    def test_ip_daily_limit_across_four_short_windows(self):
        h = Harness()
        rejected = None
        for index in range(21):
            if index and index % 5 == 0:
                h.clock.advance(600)
            payload = valid_payload()
            payload["captcha_token"] = f"unique-{index}"
            response = h.app.handle(make_event(payload))
            if index < 20:
                self.assertEqual(200, response["statusCode"], (index, response))
            else:
                rejected = response
        self.assertEqual(429, rejected["statusCode"])
        self.assertEqual("rate_limited", response_json(rejected)["code"])
        self.assertEqual(20, len(h.captcha.calls))
        self.assertEqual(20, len(h.lark.calls))

    def test_ipv6_network_64_limit_does_not_share_with_other_network(self):
        h = Harness()
        for index in range(10):
            payload = valid_payload()
            payload["captcha_token"] = f"token-{index}"
            event = make_event(payload, source_ip=f"2001:db8:1:2::{index + 1}")
            self.assertEqual(200, h.app.handle(event)["statusCode"])
        rejected = h.app.handle(make_event(source_ip="2001:db8:1:2::ffff"))
        self.assertEqual(429, rejected["statusCode"])
        self.assertEqual(10, len(h.captcha.calls))
        other = make_event(source_ip="2001:db8:1:3::1")
        self.assertEqual(200, h.app.handle(other)["statusCode"])

    def test_global_thirty_per_minute(self):
        h = Harness()
        for index in range(30):
            payload = valid_payload()
            payload["captcha_token"] = f"token-{index}"
            event = make_event(payload, source_ip=f"198.51.100.{index + 1}")
            self.assertEqual(200, h.app.handle(event)["statusCode"], index)
        before = len(h.captcha.calls)
        response = h.app.handle(make_event(source_ip="198.51.100.100"))
        self.assertEqual(429, response["statusCode"])
        self.assertEqual("60", response["headers"]["Retry-After"])
        self.assertEqual(before, len(h.captcha.calls))
        self.assertEqual(30, len(h.lark.calls))

    def test_global_three_hundred_per_hour(self):
        h = Harness()
        for index in range(300):
            if index and index % 30 == 0:
                h.clock.advance(60)
            payload = valid_payload()
            payload["captcha_token"] = f"token-{index}"
            event = make_event(payload, source_ip=f"198.51.{index // 250}.{index % 250 + 1}")
            self.assertEqual(200, h.app.handle(event)["statusCode"], index)
        h.clock.advance(60)
        before = len(h.captcha.calls)
        response = h.app.handle(make_event(source_ip="203.0.113.250"))
        self.assertEqual(429, response["statusCode"])
        self.assertEqual(before, len(h.captcha.calls))
        self.assertEqual(300, len(h.lark.calls))

    def test_window_change_allows_new_attempts(self):
        h = Harness()
        for index in range(5):
            payload = valid_payload()
            payload["captcha_token"] = f"token-{index}"
            self.assertEqual(200, h.app.handle(make_event(payload))["statusCode"])
        self.assertEqual(429, h.app.handle(make_event())["statusCode"])
        h.clock.advance(600)
        self.assertEqual(200, h.app.handle(make_event())["statusCode"])

    def test_processing_lease_returns_202_and_expiry_allows_retry(self):
        lark = FakeLark([IndeterminateLarkError(), "record-2"])
        h = Harness(lark=lark)
        event = make_event()
        self.assertEqual(503, h.app.handle(event)["statusCode"])
        key = event["headers"]["Idempotency-Key"]
        h.store.requests[key]["status"] = "processing"
        h.store.requests[key]["lease_expires_at_ms"] = int(h.clock() * 1000) + 10_000
        before = len(h.captcha.calls)
        processing = h.app.handle(event)
        self.assertEqual(202, processing["statusCode"])
        self.assertEqual("10", processing["headers"]["Retry-After"])
        self.assertEqual(before, len(h.captcha.calls))
        h.clock.advance(11)
        self.assertEqual(200, h.app.handle(event)["statusCode"])
        self.assertEqual(2, len(h.lark.calls))

    def test_store_unavailable_fails_closed_before_providers(self):
        h = Harness()
        h.store.unavailable = True
        response = h.app.handle(make_event())
        self.assertEqual(503, response["statusCode"])
        self.assertEqual("store_unavailable", response_json(response)["code"])
        assert_no_external_calls(h)

    def test_store_failure_after_captcha_prevents_lark(self):
        h = Harness()
        original = h.store.finish_captcha
        def fail(*args, **kwargs):
            h.store.unavailable = True
            return original(*args, **kwargs)
        h.store.finish_captcha = fail
        response = h.app.handle(make_event())
        self.assertEqual(503, response["statusCode"])
        self.assertEqual("store_unavailable", response_json(response)["code"])
        self.assertEqual([], h.lark.calls)
        self.assertEqual([], h.notifier.calls)

    def test_late_attempt_failure_cannot_overwrite_completed_response(self):
        h = Harness()
        event = make_event()
        response = h.app.handle(event)
        key = event["headers"]["Idempotency-Key"]
        row = h.store.requests[key]
        expected = row["response_json"]
        applied = h.store.fail_request(
            key, row["request_hash"], row["fencing_token"], "failed", 502, "lark_rejected", h.clock()
        )
        self.assertFalse(applied)
        self.assertEqual("completed", row["status"])
        self.assertEqual(expected, row["response_json"])
        replay = h.app.handle(event)
        self.assertEqual(response_json(response), response_json(replay))
        self.assertEqual(1, len(h.lark.calls))

    def test_unexpected_exception_has_sanitized_technical_logging(self):
        h = Harness()
        def broken(*args, **kwargs):
            raise RuntimeError("raw token and secret must not escape")
        h.store.claim = broken
        with self.assertLogs("promakers.form", level="ERROR") as logs:
            response = h.app.handle(make_event())
        self.assertEqual(500, response["statusCode"])
        self.assertEqual("internal_error", response_json(response)["code"])
        self.assertNotIn("raw token", response["body"])
        logged = "\n".join(logs.output)
        self.assertIn("exception_type=RuntimeError", logged)
        self.assertNotIn("raw token and secret", logged)
        self.assertEqual([], h.captcha.calls)
        self.assertEqual([], h.lark.calls)


if __name__ == "__main__":
    unittest.main()
