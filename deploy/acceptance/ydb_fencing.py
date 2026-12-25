#!/usr/bin/env python3
"""Test-only interleaving acceptance with real YDB and controlled providers.

The deployed Function is not invoked. Four application attempts use unique synthetic
IPs and idempotency keys; CAPTCHA and Lark are deliberately blocked/released to make
A lease expiry -> B takeover -> late A completion deterministic. No test backdoor is
added to production code. IAM and all evidence values are never printed as secrets.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SITE = Path(__file__).resolve().parents[2]
FUNCTION = SITE / "function"
if str(FUNCTION) not in sys.path:
    sys.path.insert(0, str(FUNCTION))

from application import Application
from config import Config
from models import StoreUnavailable
from providers import CaptchaValidationFailed, IndeterminateLarkError

TEST_ENDPOINT = "grpcs://ydb.serverless.yandexcloud.net:2135"
TEST_DATABASE = "/ru-central1/b1gs8tp8dmrrs8t07mc5/etnalulttq9j4cse3ea6"
TEST_ORIGIN = "https://promakers-test-site-b1godiplpt3a4ub9e0cb.website.yandexcloud.net"
POLICY_VERSION = "2026-12-24.1"
POLICY_SHA256 = "33510dfb23f6a6137c4d4faf5e1f6f72c9c5495c962d52763a0c11e02319b180"
SCENARIOS = ("captcha_success", "captcha_failure", "lark_success", "lark_failure")


class AcceptanceFailure(RuntimeError):
    """A sanitized assertion failure safe to include in acceptance evidence."""


def _body(response: dict[str, Any]) -> dict[str, Any]:
    return json.loads(response["body"]) if response.get("body") else {}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AcceptanceFailure(message)


class ControlledCaptcha:
    def __init__(self, block_first: bool, fail_first: bool = False):
        self.block_first = block_first
        self.fail_first = fail_first
        self.started = threading.Event()
        self.release = threading.Event()
        self.lock = threading.Lock()
        self.calls: list[tuple[str, str]] = []

    def validate(self, token: str, source_ip: str) -> None:
        with self.lock:
            self.calls.append((token, source_ip))
            number = len(self.calls)
        if number == 1 and self.block_first:
            self.started.set()
            if not self.release.wait(180):
                raise AcceptanceFailure("Timed out waiting to release CAPTCHA attempt A")
        if number == 1 and self.fail_first:
            raise CaptchaValidationFailed()


class ControlledLark:
    def __init__(self, block_first: bool, fail_first: bool = False):
        self.block_first = block_first
        self.fail_first = fail_first
        self.started = threading.Event()
        self.release = threading.Event()
        self.lock = threading.Lock()
        self.calls: list[tuple[dict[str, Any], str]] = []

    def create_record(self, fields: dict[str, Any], client_token: str) -> str:
        with self.lock:
            self.calls.append((copy.deepcopy(fields), client_token))
            number = len(self.calls)
        if number == 1 and self.block_first:
            self.started.set()
            if not self.release.wait(180):
                raise AcceptanceFailure("Timed out waiting to release Lark attempt A")
        if number == 1 and self.fail_first:
            raise IndeterminateLarkError()
        return f"acceptance-record-{number}"


class RecordingNotifier:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls: list[dict[str, str]] = []

    def notify(self, technical: dict[str, str]) -> None:
        with self.lock:
            self.calls.append(copy.deepcopy(technical))


def acceptance_config() -> Config:
    return Config(
        origins={TEST_ORIGIN: "promakers-test-site-b1godiplpt3a4ub9e0cb.website.yandexcloud.net"},
        policy_version=POLICY_VERSION,
        policy_sha256=POLICY_SHA256,
        # Acceptance-only HMAC domain separation, not a deployed secret.
        rate_limit_pepper="promakers-acceptance-only-pepper-not-a-deployed-secret",
        processing_lease_seconds=45,
        captcha_lease_seconds=30,
        max_attempts=5,
    )


def make_event(config: Config, scenario: str) -> dict[str, Any]:
    key = str(uuid.uuid4())
    number = SCENARIOS.index(scenario) + 1
    payload = {
        "fields": {
            "name": "ProMakers Acceptance",
            "company": "ProMakers Test",
            "email": "acceptance@example.com",
            "phone": "",
            "message": f"Synthetic fencing scenario: {scenario}",
        },
        "captcha_token": f"synthetic-{scenario}-{uuid.uuid4()}",
        "consent": {"accepted": True, "policy_version": config.policy_version, "locale": "en"},
    }
    return {
        "headers": {
            "Origin": TEST_ORIGIN,
            "Content-Type": "application/json; charset=utf-8",
            "Idempotency-Key": key,
        },
        "requestContext": {
            "http": {"sourceIp": f"198.51.100.{number}", "method": "POST"}
        },
        "body": json.dumps(payload, ensure_ascii=False),
        "isBase64Encoded": False,
    }


def _fields(row: Any, names: tuple[str, ...]) -> dict[str, Any]:
    if isinstance(row, dict):
        return {name: row.get(name) for name in names}
    return {name: getattr(row, name, None) for name in names}


def read_state(store: Any, key: str, captcha_hash: str) -> dict[str, Any]:
    request_names = (
        "status", "record_id", "response_json", "fencing_token", "attempt_count",
        "lease_expires_at_ms", "error_status", "error_code", "lead_id", "captcha_valid",
    )
    receipt_names = ("status", "owner_fencing_token", "lease_expires_at_ms")
    if hasattr(store, "_run"):
        request, receipt = store._run(
            lambda tx: (store._get_request(tx, key), store._get_receipt(tx, captcha_hash))
        )
    else:
        request = store.requests.get(key)
        receipt = store.receipts.get(captcha_hash)
    _require(request is not None, "Request row is missing")
    _require(receipt is not None, "CAPTCHA receipt is missing")
    return {
        "request": _fields(request, request_names),
        "receipt": _fields(receipt, receipt_names),
    }


def run_scenario(
    store: Any,
    scenario: str,
    config: Config | None = None,
    wait_seconds: float = 46,
    clock: Callable[[], float] = time.time,
    wait: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    _require(scenario in SCENARIOS, "Unknown fencing scenario")
    config = config or acceptance_config()
    captcha = ControlledCaptcha(
        block_first=scenario.startswith("captcha"),
        fail_first=scenario == "captcha_failure",
    )
    lark = ControlledLark(
        block_first=scenario.startswith("lark"),
        fail_first=scenario == "lark_failure",
    )
    notifier = RecordingNotifier()
    app = Application(config, store, captcha, lark, notifier, clock)
    event = make_event(config, scenario)
    key = event["headers"]["Idempotency-Key"]
    raw_token = json.loads(event["body"])["captcha_token"]

    from store import token_hash

    executor = ThreadPoolExecutor(max_workers=1)
    try:
        attempt_a = executor.submit(app.handle, event)
        provider = captcha if scenario.startswith("captcha") else lark
        _require(provider.started.wait(10), "Attempt A did not reach the controlled provider")
        wait(wait_seconds)
        response_b = app.handle(event)
        _require(response_b["statusCode"] == 200, "Attempt B did not complete")
        record_b = _body(response_b).get("recordId")
        provider.release.set()
        response_a = attempt_a.result(15)
    finally:
        captcha.release.set()
        lark.release.set()
        executor.shutdown(wait=True)

    _require(response_a["statusCode"] == 409, "Late attempt A was not rejected with 409")
    _require(_body(response_a).get("code") == "stale_attempt", "Late attempt A returned the wrong code")
    replay = app.handle(event)
    _require(replay["statusCode"] == 200, "Completed replay did not return 200")
    _require(replay["body"] == response_b["body"], "Completed replay changed the response")

    state = read_state(store, key, token_hash(raw_token))
    request = state["request"]
    receipt = state["receipt"]
    expected_lark_calls = 2 if scenario.startswith("lark") else 1
    expected_captcha_calls = 2 if scenario.startswith("captcha") else 1
    # A valid receipt is reused for Lark takeover; CAPTCHA takeover revalidates it
    # and therefore moves owner_fencing_token to B only in CAPTCHA scenarios.
    expected_receipt_fencing = 2 if scenario.startswith("captcha") else 1
    checks = {
        "completed": request["status"] == "completed",
        "fencing_token_2": int(request["fencing_token"]) == 2,
        "attempt_count_2": int(request["attempt_count"]) == 2,
        "b_record_preserved": request["record_id"] == record_b,
        "b_response_preserved": request["response_json"] == response_b["body"],
        "lease_cleared": int(request["lease_expires_at_ms"]) == 0,
        "terminal_errors_cleared": int(request["error_status"]) == 0 and request["error_code"] == "",
        "captcha_valid": bool(request["captcha_valid"]),
        "receipt_valid_with_expected_fencing": (
            receipt["status"] == "valid"
            and int(receipt["owner_fencing_token"]) == expected_receipt_fencing
        ),
        "one_notification": len(notifier.calls) == 1,
        "provider_call_counts": len(lark.calls) == expected_lark_calls and len(captcha.calls) == expected_captcha_calls,
        "stable_lark_client_token": {call[1] for call in lark.calls} == {key},
        "stable_lead_id": {call[0]["lead_id"] for call in lark.calls} == {request["lead_id"]},
    }
    failed = [name for name, passed in checks.items() if not passed]
    _require(not failed, "Durable state checks failed: " + ", ".join(failed))
    return {
        "scenario": scenario,
        "passed": True,
        "aStatus": response_a["statusCode"],
        "aCode": _body(response_a).get("code"),
        "bStatus": response_b["statusCode"],
        "replayStatus": replay["statusCode"],
        "fencingToken": int(request["fencing_token"]),
        "attemptCount": int(request["attempt_count"]),
        "notificationCount": len(notifier.calls),
        "checks": checks,
    }


def run_all(store: Any, wait_seconds: float = 46) -> list[dict[str, Any]]:
    config = acceptance_config()
    # Eight total application attempts on four unique synthetic IPs, below every
    # configured global/IP limit. No deployed endpoint is load-tested.
    with ThreadPoolExecutor(max_workers=len(SCENARIOS)) as executor:
        futures = {
            scenario: executor.submit(run_scenario, store, scenario, config, wait_seconds)
            for scenario in SCENARIOS
        }
        results = []
        for scenario in SCENARIOS:
            try:
                results.append(futures[scenario].result())
            except AcceptanceFailure as error:
                results.append({"scenario": scenario, "passed": False, "error": str(error)})
            except Exception as error:
                results.append({
                    "scenario": scenario,
                    "passed": False,
                    "error": f"Unexpected {type(error).__name__}; inspect sanitized technical logs",
                })
        return results


def _iam_token() -> str:
    try:
        result = subprocess.run(
            ["yc", "iam", "create-token"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.SubprocessError):
        raise AcceptanceFailure("Could not execute yc iam create-token") from None
    token = result.stdout.strip()
    if result.returncode != 0 or not token:
        raise AcceptanceFailure("yc iam create-token failed; authenticate yc without sharing the token")
    return token


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default=TEST_ENDPOINT)
    parser.add_argument("--database", default=TEST_DATABASE)
    parser.add_argument("--wait-seconds", type=float, default=46)
    parser.add_argument("--output", help="Optional JSON evidence path")
    args = parser.parse_args()
    if args.endpoint != TEST_ENDPOINT or args.database != TEST_DATABASE:
        print("Refusing non-reviewed test YDB coordinates", file=sys.stderr)
        return 2
    if not 46 <= args.wait_seconds <= 60:
        print("--wait-seconds must be between 46 and 60", file=sys.stderr)
        return 2

    store = None
    try:
        os.environ["YDB_ACCESS_TOKEN_CREDENTIALS"] = _iam_token()
        from ydb_store import YDBStore

        store = YDBStore(endpoint=args.endpoint, database=args.database)
        results = run_all(store, args.wait_seconds)
        report = {
            "schemaVersion": 1,
            "environment": "test",
            "scope": "real YDBStore with controlled fake CAPTCHA/Lark providers; deployed Function not invoked",
            "createdAtUtc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "passed": all(item["passed"] for item in results),
            "results": results,
        }
    except AcceptanceFailure as error:
        report = {"schemaVersion": 1, "environment": "test", "passed": False, "error": str(error)}
    except StoreUnavailable:
        report = {"schemaVersion": 1, "environment": "test", "passed": False, "error": "store_unavailable"}
    except Exception as error:
        report = {
            "schemaVersion": 1,
            "environment": "test",
            "passed": False,
            "error": f"Unexpected {type(error).__name__}; no exception text was retained",
        }
    finally:
        if store is not None:
            try:
                store.close()
            except Exception:
                report["passed"] = False
                report["error"] = "YDB driver shutdown failed"

    serialized = json.dumps(report, ensure_ascii=False, indent=2)
    print(serialized)
    if args.output:
        Path(args.output).write_text(serialized + "\n", encoding="utf-8")
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
