#!/usr/bin/env python3
"""Create two identical synthetic test Lark records with one client_token.

Credentials are read directly from the reviewed test Lockbox secret through yc.
No credential, request payload or provider error text is printed. A Search records
call verifies the number of logical rows for the synthetic lead UUID. This immediate
retry test does not claim to measure Lark's full server-side deduplication window.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SITE = Path(__file__).resolve().parents[2]
FUNCTION = SITE / "function"
if str(FUNCTION) not in sys.path:
    sys.path.insert(0, str(FUNCTION))

from providers import LARK_RECORDS_URL, LarkError, LarkProvider

TEST_SECRET_ID = "e6qqbet7nkjcd4qtg86m"
TEST_APP_ID = "cli_aba73dbf66b8c23d"
TEST_TABLE_ID = "tbl25QA46cyMKdld"
POLICY_VERSION = "2026-12-24.1"
POLICY_SHA256 = "33510dfb23f6a6137c4d4faf5e1f6f72c9c5495c962d52763a0c11e02319b180"


class AcceptanceFailure(RuntimeError):
    pass


def parse_lockbox_payload(payload: dict[str, Any]) -> dict[str, str]:
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise AcceptanceFailure("Lockbox payload has no entries")
    result: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key = entry.get("key")
        value = entry.get("text_value", entry.get("textValue"))
        if isinstance(key, str) and isinstance(value, str):
            result[key] = value
    return result


def load_lark_secret(secret_id: str) -> dict[str, str]:
    try:
        result = subprocess.run(
            ["yc", "lockbox", "payload", "get", "--id", secret_id, "--format", "json"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        raise AcceptanceFailure("Could not execute yc lockbox payload get") from None
    if result.returncode != 0:
        raise AcceptanceFailure("Could not read the test Lockbox payload with the current IAM identity")
    try:
        values = parse_lockbox_payload(json.loads(result.stdout))
    except (json.JSONDecodeError, UnicodeError):
        raise AcceptanceFailure("Lockbox payload is not valid JSON") from None
    required = {"LARK_APP_SECRET", "LARK_APP_TOKEN"}
    if not required.issubset(values) or any(not values[name] for name in required):
        raise AcceptanceFailure("Test Lockbox secret lacks required Lark values")
    return values


def search_record_ids(provider: LarkProvider, lead_id: str) -> list[str]:
    base = LARK_RECORDS_URL.format(app_token=provider.app_token, table_id=provider.table_id)
    url = base + "/search"
    payload = {
        "field_names": ["lead_id"],
        "automatic_fields": False,
        "filter": {
            "conjunction": "and",
            "conditions": [{"field_name": "lead_id", "operator": "is", "value": [lead_id]}],
        },
    }
    data = provider._post_json(url, payload, bearer=provider._tenant_token())
    items = data.get("data", {}).get("items", [])
    if not isinstance(items, list):
        raise LarkError()
    result = []
    for item in items:
        record_id = item.get("record_id") if isinstance(item, dict) else None
        if isinstance(record_id, str):
            result.append(record_id)
    return result


def synthetic_fields(lead_id: str) -> dict[str, Any]:
    return {
        "name": "ProMakers Acceptance",
        "company": "ProMakers Test",
        "email": "acceptance@example.com",
        "phone": "",
        "message": "Synthetic immediate client_token deduplication test",
        "lead_id": lead_id,
        "policy_version": POLICY_VERSION,
        "policy_sha256": POLICY_SHA256,
        "consented_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "locale": "en",
        "source": "promakers-test-site-b1godiplpt3a4ub9e0cb.website.yandexcloud.net",
    }


def run_dedup(provider: LarkProvider, lead_id: str | None = None, client_token: str | None = None) -> dict[str, Any]:
    lead_id = lead_id or str(uuid.uuid4())
    client_token = client_token or str(uuid.uuid4())
    # Both create calls intentionally carry exactly the same fields and client token.
    fields = synthetic_fields(lead_id)
    first = provider.create_record(fields, client_token)
    second = provider.create_record(fields, client_token)
    matching_ids = search_record_ids(provider, lead_id)
    same_response_id = first == second
    exactly_one_row = len(matching_ids) == 1 and matching_ids[0] == first
    return {
        "passed": same_response_id and exactly_one_row,
        "leadId": lead_id,
        "clientToken": client_token,
        "sameResponseRecordId": same_response_id,
        "matchingLogicalRows": len(matching_ids),
        "returnedRecordInSearch": exactly_one_row,
        "deduplicationWindow": "not determined by this immediate two-request test",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--secret-id", default=TEST_SECRET_ID)
    parser.add_argument("--app-id", default=TEST_APP_ID)
    parser.add_argument("--table-id", default=TEST_TABLE_ID)
    parser.add_argument("--output", help="Optional JSON evidence path")
    args = parser.parse_args()
    if (args.secret_id, args.app_id, args.table_id) != (TEST_SECRET_ID, TEST_APP_ID, TEST_TABLE_ID):
        print("Refusing non-reviewed test Lark coordinates", file=sys.stderr)
        return 2

    try:
        secret = load_lark_secret(args.secret_id)
        provider = LarkProvider(
            app_id=args.app_id,
            app_secret=secret["LARK_APP_SECRET"],
            app_token=secret["LARK_APP_TOKEN"],
            table_id=args.table_id,
        )
        result = run_dedup(provider)
        report = {
            "schemaVersion": 1,
            "environment": "test",
            "scope": "real immediate Lark create retry and Search records",
            **result,
        }
    except AcceptanceFailure as error:
        report = {"schemaVersion": 1, "environment": "test", "passed": False, "error": str(error)}
    except LarkError:
        report = {
            "schemaVersion": 1,
            "environment": "test",
            "passed": False,
            "error": "Lark create/search failed; no provider response text was retained",
        }
    except Exception as error:
        report = {
            "schemaVersion": 1,
            "environment": "test",
            "passed": False,
            "error": f"Unexpected {type(error).__name__}; no exception text was retained",
        }

    serialized = json.dumps(report, ensure_ascii=False, indent=2)
    print(serialized)
    if args.output:
        Path(args.output).write_text(serialized + "\n", encoding="utf-8")
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
