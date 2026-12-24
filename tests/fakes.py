"""Thread-safe offline fakes with SDK-like integer microsecond timestamps."""

from __future__ import annotations

import copy
import json
import math
import threading
import uuid
from pathlib import Path
import sys

SITE = Path(__file__).resolve().parents[1]
FUNCTION = SITE / "function"
if str(FUNCTION) not in sys.path:
    sys.path.insert(0, str(FUNCTION))

from application import Application
from config import Config
from models import ClaimResult, RateLimited, StoreUnavailable
from store import RECEIPT_RETENTION_SECONDS, REQUEST_RETENTION_SECONDS


ORIGIN = "https://promakers.pro"
POLICY_VERSION = "2026-12-23"
POLICY_SHA256 = "a" * 64


def micros(seconds):
    return int(seconds * 1_000_000)


class FakeClock:
    def __init__(self, value: float = 1_800_000_000.0):
        self.value = value
        self.lock = threading.Lock()

    def __call__(self) -> float:
        with self.lock:
            return self.value

    def advance(self, seconds: float) -> None:
        with self.lock:
            self.value += seconds


class FakeStore:
    """Each method is atomic; timestamps mirror the YDB SDK int-microseconds."""

    def __init__(self):
        self.lock = threading.RLock()
        self.requests = {}
        self.receipts = {}
        self.counters = {}
        self.unavailable = False

    def _check(self):
        if self.unavailable:
            raise StoreUnavailable()

    @staticmethod
    def _retry_after(now, lease_ms):
        return max(1, math.ceil(lease_ms / 1000 - now))

    @staticmethod
    def _expired(row, now):
        return row["expire_at"] <= micros(now)

    def _charge(self, subjects, now):
        pending = []
        for subject in subjects:
            start = int(now // subject.window_seconds) * subject.window_seconds
            end = start + subject.window_seconds
            key = (subject.scope, subject.window_seconds, subject.subject_hash, start)
            count = self.counters.get(key, 0)
            if count >= subject.limit:
                raise RateLimited(max(1, math.ceil(end - now)))
            pending.append((key, count + 1))
        for key, count in pending:
            self.counters[key] = count

    def claim(
        self,
        request,
        request_hash,
        captcha_hash,
        lead_id,
        subjects,
        now,
        lease_seconds,
        captcha_lease_seconds,
        max_attempts,
    ):
        with self.lock:
            self._check()
            key = request.idempotency_key
            row = self.requests.get(key)
            now_ms = int(now * 1000)
            if row is not None:
                if row["request_hash"] != request_hash:
                    return ClaimResult("conflict")
                if row["captcha_token_hash"] != captcha_hash:
                    return ClaimResult("conflict")
                if self._expired(row, now):
                    return ClaimResult("request_expired")
                if row["status"] == "completed":
                    return ClaimResult("completed", response_json=row["response_json"])
                if row["status"] == "failed":
                    return ClaimResult(
                        "failed", error_status=row["error_status"], error_code=row["error_code"]
                    )
                if row["status"] == "processing" and row["lease_expires_at_ms"] > now_ms:
                    return ClaimResult(
                        "processing", retry_after=self._retry_after(now, row["lease_expires_at_ms"])
                    )
                if row["attempt_count"] >= max_attempts:
                    return ClaimResult("attempts_exceeded", retry_after=60)

            receipt = self.receipts.get(captcha_hash)
            if receipt is not None:
                if receipt["owner_key"] != key:
                    return ClaimResult("captcha_replayed")
                if self._expired(receipt, now):
                    return ClaimResult("captcha_expired")
                if receipt["status"] == "failed":
                    return ClaimResult("failed", error_status=403, error_code="captcha_failed")
            captcha_valid = receipt is not None and receipt["status"] == "valid"

            # One lock/transaction: ownership, reservation, counters and request.
            self._charge(subjects, now)
            attempts = row["attempt_count"] + 1 if row else 1
            fencing = row["fencing_token"] + 1 if row else 1
            if not captcha_valid:
                self.receipts[captcha_hash] = {
                    "owner_key": key,
                    "owner_fencing_token": fencing,
                    "status": "validating",
                    "lease_expires_at_ms": now_ms + captcha_lease_seconds * 1000,
                    "created_at": receipt["created_at"] if receipt else micros(now),
                    "updated_at": micros(now),
                    "expire_at": receipt["expire_at"] if receipt else micros(now + RECEIPT_RETENTION_SECONDS),
                }
            self.requests[key] = {
                "request_hash": request_hash,
                "status": "processing",
                "lease_expires_at_ms": now_ms + lease_seconds * 1000,
                "attempt_count": attempts,
                "fencing_token": fencing,
                "captcha_token_hash": captcha_hash,
                "captcha_valid": captcha_valid,
                "lead_id": row["lead_id"] if row else lead_id,
                "lark_client_token": row["lark_client_token"] if row else key,
                "record_id": row["record_id"] if row else "",
                "response_json": row["response_json"] if row else "",
                "error_status": 0,
                "error_code": "",
                "created_at": row["created_at"] if row else micros(now),
                "updated_at": micros(now),
                "expire_at": row["expire_at"] if row else micros(now + REQUEST_RETENTION_SECONDS),
            }
            current = self.requests[key]
            return ClaimResult(
                "acquired",
                attempt_count=attempts,
                fencing_token=fencing,
                lead_id=current["lead_id"],
                lark_client_token=current["lark_client_token"],
                captcha_token_hash=captcha_hash,
                captcha_valid=captcha_valid,
            )

    def _current(self, row, request_hash, fencing_token, now):
        return bool(
            row is not None
            and row["request_hash"] == request_hash
            and row["status"] == "processing"
            and row["fencing_token"] == fencing_token
            and row["lease_expires_at_ms"] > int(now * 1000)
            and not self._expired(row, now)
        )

    def finish_captcha(
        self, idempotency_key, request_hash, captcha_hash, fencing_token, status, now
    ):
        with self.lock:
            self._check()
            request = self.requests.get(idempotency_key)
            receipt = self.receipts.get(captcha_hash)
            if not self._current(request, request_hash, fencing_token, now):
                return False
            if not bool(
                receipt is not None
                and receipt["owner_key"] == idempotency_key
                and receipt["owner_fencing_token"] == fencing_token
                and receipt["status"] == "validating"
                and receipt["lease_expires_at_ms"] > int(now * 1000)
                and not self._expired(receipt, now)
            ):
                return False
            receipt["status"] = status
            receipt["lease_expires_at_ms"] = 0
            receipt["updated_at"] = micros(now)
            request["captcha_valid"] = status == "valid"
            request["updated_at"] = micros(now)
            return True

    def fail_request(
        self,
        idempotency_key,
        request_hash,
        fencing_token,
        status,
        error_status,
        error_code,
        now,
    ):
        with self.lock:
            self._check()
            row = self.requests.get(idempotency_key)
            if not self._current(row, request_hash, fencing_token, now):
                return False
            row.update(
                status=status,
                lease_expires_at_ms=0,
                error_status=error_status,
                error_code=error_code,
                updated_at=micros(now),
            )
            return True

    def complete_request(
        self, idempotency_key, request_hash, fencing_token, record_id, response_json, now
    ):
        with self.lock:
            self._check()
            row = self.requests.get(idempotency_key)
            if not self._current(row, request_hash, fencing_token, now):
                return False
            row.update(
                status="completed",
                lease_expires_at_ms=0,
                record_id=record_id,
                response_json=response_json,
                error_status=0,
                error_code="",
                updated_at=micros(now),
            )
            return True


class FakeCaptcha:
    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.calls = []
        self.lock = threading.Lock()
        self.started = threading.Event()
        self.release = threading.Event()
        self.block_first = False

    def validate(self, token, source_ip):
        with self.lock:
            self.calls.append((token, source_ip))
            outcome = self.outcomes.pop(0) if self.outcomes else None
            should_block = self.block_first and len(self.calls) == 1
        if should_block:
            self.started.set()
            if not self.release.wait(5):
                raise AssertionError("captcha fake was not released")
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            outcome()


class FakeLark:
    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.calls = []
        self.lock = threading.Lock()
        self.started = threading.Event()
        self.release = threading.Event()
        self.block_first = False

    def create_record(self, fields, client_token):
        with self.lock:
            self.calls.append((copy.deepcopy(fields), client_token))
            outcome = self.outcomes.pop(0) if self.outcomes else None
            number = len(self.calls)
            should_block = self.block_first and number == 1
        if should_block:
            self.started.set()
            if not self.release.wait(5):
                raise AssertionError("Lark fake was not released")
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome if isinstance(outcome, str) else f"record-{number}"


class FakeNotifier:
    def __init__(self, raises=False):
        self.calls = []
        self.raises = raises
        self.lock = threading.Lock()

    def notify(self, technical):
        with self.lock:
            self.calls.append(copy.deepcopy(technical))
        if self.raises:
            raise RuntimeError("sensitive fake failure must not escape")


class Harness:
    def __init__(self, captcha=None, lark=None, notifier=None, clock=None):
        self.store = FakeStore()
        self.captcha = captcha or FakeCaptcha()
        self.lark = lark or FakeLark()
        self.notifier = notifier or FakeNotifier()
        self.clock = clock or FakeClock()
        self.config = Config(
            origins={ORIGIN: "promakers.pro", "https://example.com": "example.com"},
            policy_version=POLICY_VERSION,
            policy_sha256=POLICY_SHA256,
            rate_limit_pepper="test-pepper-that-is-at-least-32-bytes",
            processing_lease_seconds=45,
            captcha_lease_seconds=30,
            max_attempts=5,
        )
        self.app = Application(self.config, self.store, self.captcha, self.lark, self.notifier, self.clock)


def valid_payload():
    return {
        "fields": {
            "name": "Иван",
            "company": "ProMakers",
            "email": "ivan@example.com",
            "phone": "+7 (999) 123-45-67",
            "message": "Нужна разработка",
        },
        "captcha_token": "captcha-token",
        "consent": {"accepted": True, "policy_version": POLICY_VERSION, "locale": "ru"},
    }


def make_event(payload=None, key=None, origin=ORIGIN, source_ip="203.0.113.10", version=2):
    if key is None:
        key = str(uuid.uuid4())
    body = json.dumps(valid_payload() if payload is None else payload, ensure_ascii=False)
    if version == 2:
        context = {"http": {"sourceIp": source_ip, "method": "POST"}}
    else:
        context = {"identity": {"sourceIp": source_ip}}
    event = {
        "headers": {
            "Origin": origin,
            "Content-Type": "application/json; charset=utf-8",
            "Idempotency-Key": key,
            "X-Forwarded-For": "198.51.100.200",
        },
        "requestContext": context,
        "body": body,
        "isBase64Encoded": False,
    }
    if version == 1:
        event["httpMethod"] = "POST"
    return event


def response_json(response):
    return json.loads(response["body"]) if response["body"] else {}


def assert_no_external_calls(harness):
    assert harness.captcha.calls == []
    assert harness.lark.calls == []
    assert harness.notifier.calls == []
