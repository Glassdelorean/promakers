from __future__ import annotations

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from fakes import FakeCaptcha, FakeLark, Harness, make_event, response_json


class ConcurrencyTests(unittest.TestCase):
    def test_fifty_concurrent_same_idempotency_key(self):
        captcha = FakeCaptcha()
        captcha.block_first = True
        h = Harness(captcha=captcha)
        event = make_event()
        workers = 50
        barrier = threading.Barrier(workers)

        def invoke():
            barrier.wait(5)
            return h.app.handle(event)

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(invoke) for _ in range(workers)]
            self.assertTrue(captcha.started.wait(5))
            time.sleep(0.25)
            captcha.release.set()
            responses = [future.result(10) for future in futures]

        self.assertTrue(all(response["statusCode"] in {200, 202} for response in responses))
        self.assertGreaterEqual(sum(response["statusCode"] == 200 for response in responses), 1)
        self.assertEqual(1, len(captcha.calls))
        self.assertEqual(1, len(h.lark.calls))
        self.assertEqual(1, len(h.notifier.calls))
        self.assertEqual(1, len(h.store.requests))
        key = event["headers"]["Idempotency-Key"]
        self.assertEqual(1, h.store.requests[key]["attempt_count"])
        successful = [response_json(response) for response in responses if response["statusCode"] == 200]
        self.assertEqual(1, len({body["recordId"] for body in successful}))
        self.assertEqual(1, len({body["leadId"] for body in successful}))

    def test_fifty_concurrent_different_keys_same_captcha(self):
        captcha = FakeCaptcha()
        captcha.block_first = True
        lark = FakeLark()
        h = Harness(captcha=captcha, lark=lark)
        events = [make_event() for _ in range(50)]
        barrier = threading.Barrier(50)

        def invoke(event):
            barrier.wait(5)
            return h.app.handle(event)

        with ThreadPoolExecutor(max_workers=50) as executor:
            futures = [executor.submit(invoke, event) for event in events]
            self.assertTrue(captcha.started.wait(5))
            time.sleep(0.25)
            captcha.release.set()
            responses = [future.result(10) for future in futures]

        self.assertEqual(1, sum(response["statusCode"] == 200 for response in responses))
        self.assertEqual(49, sum(response["statusCode"] == 409 for response in responses))
        self.assertTrue(all(response_json(response)["code"] == "captcha_replayed" for response in responses if response["statusCode"] == 409))
        self.assertEqual(1, len(captcha.calls))
        self.assertEqual(1, len(lark.calls))
        self.assertEqual(1, len(h.notifier.calls))
        self.assertEqual(1, len(h.store.requests))
        self.assertEqual(1, len(h.store.receipts))
        winner_key = next(iter(h.store.requests))
        self.assertNotIn(winner_key, [event["headers"]["Idempotency-Key"] for event, response in zip(events, responses) if response["statusCode"] == 409])
        self.assertEqual(4, len(h.store.counters))
        self.assertTrue(all(count == 1 for count in h.store.counters.values()))

    def test_concurrent_replayed_captcha_after_owner_completed(self):
        h = Harness()
        self.assertEqual(200, h.app.handle(make_event())["statusCode"])
        counters = dict(h.store.counters)
        with ThreadPoolExecutor(max_workers=20) as executor:
            responses = list(executor.map(lambda _: h.app.handle(make_event()), range(20)))
        self.assertTrue(all(response["statusCode"] == 409 for response in responses))
        self.assertEqual(counters, h.store.counters)
        self.assertEqual(1, len(h.captcha.calls))
        self.assertEqual(1, len(h.lark.calls))


if __name__ == "__main__":
    unittest.main()
