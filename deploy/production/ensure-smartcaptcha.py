#!/usr/bin/env python3
"""Ensure the reviewed production SmartCaptcha and Lockbox binding exist.

The server key is transferred directly from SmartCaptcha to Lockbox in memory and is
never printed or written to disk. Re-running uses existing resources by name.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

FOLDER_ID = "b1gp1j6el2mrbuet4pea"
RUNTIME_SA_ID = "ajegjf3mcfbq70d0dt6i"
NAME = "promakers-prod-smartcaptcha"


def yc(args: list[str]) -> str:
    result = subprocess.run(
        ["yc", *args], capture_output=True, text=True, timeout=120, check=False
    )
    if result.returncode != 0:
        raise SystemExit(
            f"Cloud CLI failed during {args[0]} {args[1]}; no secret values were printed"
        )
    return result.stdout


def find_server_key(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith("ysc2_"):
        return value
    if isinstance(value, dict):
        for item in value.values():
            found = find_server_key(item)
            if found:
                return found
    if isinstance(value, list):
        for item in value:
            found = find_server_key(item)
            if found:
                return found
    return None


def main() -> None:
    captchas = json.loads(yc([
        "smartcaptcha", "captcha", "list", "--folder-id", FOLDER_ID, "--format", "json",
    ]))
    matching = [item for item in captchas if item.get("name") == NAME]
    if len(matching) > 1:
        raise SystemExit(f"Multiple CAPTCHA resources named {NAME}")

    if matching:
        captcha = matching[0]
    else:
        captcha = json.loads(yc([
            "smartcaptcha", "captcha", "create",
            "--folder-id", FOLDER_ID,
            "--name", NAME,
            "--allowed-sites", "promakers.pro",
            "--complexity", "EASY",
            "--pre-check-type", "SLIDER",
            "--challenge-type", "KALEIDOSCOPE",
            "--format", "json",
        ]))

    captcha_id = captcha["id"]
    client_key = captcha["client_key"]
    if captcha.get("folder_id") != FOLDER_ID:
        raise SystemExit("CAPTCHA folder mismatch")
    if captcha.get("allowed_sites") != ["promakers.pro"]:
        raise SystemExit("CAPTCHA allowed_sites mismatch; review it before continuing")
    if captcha.get("turn_off_hostname_check") is True:
        raise SystemExit("CAPTCHA hostname validation must remain enabled")

    secret_response = json.loads(yc([
        "smartcaptcha", "captcha", "get-secret-key", "--id", captcha_id, "--format", "json",
    ]))
    server_key = find_server_key(secret_response)
    if not server_key:
        raise SystemExit("SmartCaptcha server key was not found in the CLI response")

    secrets = json.loads(yc([
        "lockbox", "secret", "list", "--folder-id", FOLDER_ID, "--format", "json",
    ]))
    existing = [item for item in secrets if item.get("name") == NAME]
    if len(existing) > 1:
        raise SystemExit(f"Multiple Lockbox secrets named {NAME}")

    if existing:
        lockbox = existing[0]
    else:
        payload = [{"key": "SMARTCAPTCHA_SERVER_SECRET", "text_value": server_key}]
        lockbox = json.loads(yc([
            "lockbox", "secret", "create",
            "--folder-id", FOLDER_ID,
            "--name", NAME,
            "--payload", json.dumps(payload),
            "--format", "json",
        ]))

    lockbox_id = lockbox["id"]
    yc([
        "lockbox", "secret", "add-access-binding",
        "--id", lockbox_id,
        "--service-account-id", RUNTIME_SA_ID,
        "--role", "lockbox.payloadViewer",
        "--format", "json",
    ])
    print(json.dumps({
        "captcha_id": captcha_id,
        "client_key": client_key,
        "lockbox_secret_id": lockbox_id,
        "allowed_sites": captcha["allowed_sites"],
        "runtime_access": "lockbox.payloadViewer",
        "status": "PROD_CAPTCHA_READY",
    }, indent=2))


if __name__ == "__main__":
    main()
