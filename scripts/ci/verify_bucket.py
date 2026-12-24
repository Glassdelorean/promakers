#!/usr/bin/env python3
"""Compare the deployed bucket's object list and sizes with the release manifest."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def load_objects_from_stdin() -> dict[str, int]:
    payload = json.load(sys.stdin)
    contents = payload.get("Contents", []) if isinstance(payload, dict) else payload
    return {item["Key"]: int(item["Size"]) for item in contents}


def load_objects_from_bucket(bucket: str, endpoint_url: str) -> dict[str, int]:
    objects: dict[str, int] = {}
    continuation_token = ""
    while True:
        command = [
            "aws",
            "s3api",
            "list-objects-v2",
            "--bucket",
            bucket,
            "--endpoint-url",
            endpoint_url,
            "--output",
            "json",
        ]
        if continuation_token:
            command.extend(["--continuation-token", continuation_token])
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        payload = json.loads(result.stdout)
        for item in payload.get("Contents", []):
            objects[item["Key"]] = int(item["Size"])
        if not payload.get("IsTruncated"):
            break
        continuation_token = payload["NextContinuationToken"]
    return objects


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--bucket", help="Dedicated test bucket; omitted only for a stdin dry-run")
    parser.add_argument("--objects-json", action="store_true", help="Read mocked list-objects-v2 JSON from stdin")
    parser.add_argument("--endpoint-url", default="https://storage.yandexcloud.net")
    args = parser.parse_args()

    if bool(args.bucket) == bool(args.objects_json):
        parser.error("Specify exactly one of --bucket or --objects-json")

    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        if manifest.get("environment") != "test":
            raise ValueError("Refusing to verify a non-test manifest")
        expected = {item["path"]: int(item["size"]) for item in manifest["files"]}
        actual = load_objects_from_stdin() if args.objects_json else load_objects_from_bucket(args.bucket, args.endpoint_url)

        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        wrong_sizes = sorted(path for path in set(expected) & set(actual) if expected[path] != actual[path])
        if missing or extra or wrong_sizes:
            print(
                f"BUCKET VERIFICATION FAILED: missing={missing}, extra={extra}, wrong_sizes={wrong_sizes}",
                file=sys.stderr,
            )
            return 1
        print(f"Bucket verification passed: exact object whitelist and sizes match ({len(expected)} objects)")
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, subprocess.CalledProcessError) as exc:
        print(f"BUCKET VERIFICATION FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
