#!/usr/bin/env bash
set -euo pipefail

FOLDER_ID="b1gp1j6el2mrbuet4pea"
SOURCE_VERSION_ID="d4e9tbk705l6u9hh1gc5"
RELEASE_COMMIT="7ea5761fdf59c81b62074d3829018f6522508ff8"
EXPECTED_CONTENT_SHA256="895ba19878e54c0d9411681105ae2a8b12d4c0b1d96e34659498a28d89bd9d1c"
RUNTIME_SA_ID="ajegjf3mcfbq70d0dt6i"
INVOKER_SA_ID="ajeo0mjcbkt5bput08ge"
FUNCTION_NAME="promakers-prod-leads"
SOURCE_ZIP="$HOME/promakers-prod-function.zip"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

YDB_ENDPOINT="grpcs://ydb.serverless.yandexcloud.net:2135"
YDB_DATABASE="/ru-central1/b1gs8tp8dmrrs8t07mc5/etnbsg4pqnucsbtmvi9m"
POLICY_VERSION="2026-12-24.1"
POLICY_SHA256="33510dfb23f6a6137c4d4faf5e1f6f72c9c5495c962d52763a0c11e02319b180"

if ! git -C "$REPO_ROOT" diff --exit-code "$RELEASE_COMMIT" -- function >/dev/null; then
  echo "Function code differs from reviewed release $RELEASE_COMMIT" >&2
  exit 2
fi

python3.12 - "$REPO_ROOT" "$SOURCE_ZIP" "$EXPECTED_CONTENT_SHA256" <<'PY'
from pathlib import Path
import hashlib
import sys
import zipfile

root = Path(sys.argv[1]) / "function"
out = Path(sys.argv[2])
expected_content_sha256 = sys.argv[3]
files = [
    "index.py", "application.py", "config.py", "diagnostics.py", "models.py",
    "providers.py", "store.py", "validation.py", "ydb_store.py", "requirements.txt",
]
release = hashlib.sha256()
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
    for name in files:
        data = (root / name).read_bytes().replace(b"\r\n", b"\n")
        release.update(name.encode("utf-8"))
        release.update(b"\0")
        release.update(hashlib.sha256(data).digest())
        info = zipfile.ZipInfo(name, date_time=(2026, 12, 25, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o100644 << 16
        archive.writestr(info, data)
with zipfile.ZipFile(out) as archive:
    assert archive.namelist() == files
    assert archive.testzip() is None
    for name in files:
        archived = archive.read(name)
        source = (root / name).read_bytes().replace(b"\r\n", b"\n")
        assert archived == source, f"Archived content differs: {name}"
actual_content_sha256 = release.hexdigest()
if actual_content_sha256 != expected_content_sha256:
    raise SystemExit(f"Unexpected function content SHA-256: {actual_content_sha256}")
print(f"Verified reviewed function content: {actual_content_sha256}")
PY

SECRET_IDS=()
SECRET_VERSIONS=()
SECRET_NAMES=(
  "promakers-prod-lark"
  "promakers-prod-telegram"
  "promakers-prod-rate-limit"
  "promakers-prod-smartcaptcha"
)

for secret_name in "${SECRET_NAMES[@]}"; do
  secret_json="$(yc lockbox secret get --name "$secret_name" --folder-id "$FOLDER_ID" --format json)"
  secret_id="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$secret_json")"
  secret_version="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["current_version"]["id"])' <<<"$secret_json")"
  SECRET_IDS+=("$secret_id")
  SECRET_VERSIONS+=("$secret_version")
  yc lockbox secret add-access-binding \
    --id "$secret_id" \
    --service-account-id "$RUNTIME_SA_ID" \
    --role "lockbox.payloadViewer" \
    --format json >/dev/null
  echo "Verified runtime access: $secret_name"
done

source_version_json="$(yc serverless function version get --id "$SOURCE_VERSION_ID" --format json)"
LARK_APP_ID="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["environment"]["LARK_APP_ID"])' <<<"$source_version_json")"
LARK_TABLE_ID="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["environment"]["LARK_TABLE_ID"])' <<<"$source_version_json")"

if function_json="$(yc serverless function get --name "$FUNCTION_NAME" --folder-id "$FOLDER_ID" --format json 2>/dev/null)"; then
  FUNCTION_ID="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$function_json")"
  echo "Using existing private production Function: $FUNCTION_ID"
else
  function_json="$(yc serverless function create \
    --name "$FUNCTION_NAME" \
    --folder-id "$FOLDER_ID" \
    --format json)"
  FUNCTION_ID="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$function_json")"
  echo "Created private production Function: $FUNCTION_ID"
fi

yc serverless function add-access-binding \
  --id "$FUNCTION_ID" \
  --service-account-id "$INVOKER_SA_ID" \
  --role "functions.functionInvoker" \
  --format json >/dev/null

if version_json="$(yc serverless function version get-by-tag --function-id "$FUNCTION_ID" --tag prod --format json 2>/dev/null)"; then
  echo "Using existing production Function version with tag prod"
else
  version_json="$(yc serverless function version create \
    --function-id "$FUNCTION_ID" \
    --runtime python312 \
    --entrypoint index.handler \
    --memory 256m \
    --execution-timeout 15s \
    --source-path "$SOURCE_ZIP" \
    --service-account-id "$RUNTIME_SA_ID" \
    --environment "YDB_ENDPOINT=$YDB_ENDPOINT,YDB_DATABASE=$YDB_DATABASE,ALLOWED_ORIGINS=https://promakers.pro,SMARTCAPTCHA_EXPECTED_HOST=promakers.pro,POLICY_VERSION=$POLICY_VERSION,POLICY_SHA256=$POLICY_SHA256,LARK_APP_ID=$LARK_APP_ID,LARK_TABLE_ID=$LARK_TABLE_ID" \
    --secret "environment-variable=LARK_APP_SECRET,id=${SECRET_IDS[0]},version-id=${SECRET_VERSIONS[0]},key=LARK_APP_SECRET" \
    --secret "environment-variable=LARK_APP_TOKEN,id=${SECRET_IDS[0]},version-id=${SECRET_VERSIONS[0]},key=LARK_APP_TOKEN" \
    --secret "environment-variable=TELEGRAM_BOT_TOKEN,id=${SECRET_IDS[1]},version-id=${SECRET_VERSIONS[1]},key=TELEGRAM_BOT_TOKEN" \
    --secret "environment-variable=TELEGRAM_CHAT_ID,id=${SECRET_IDS[1]},version-id=${SECRET_VERSIONS[1]},key=TELEGRAM_CHAT_ID" \
    --secret "environment-variable=RATE_LIMIT_PEPPER,id=${SECRET_IDS[2]},version-id=${SECRET_VERSIONS[2]},key=RATE_LIMIT_PEPPER" \
    --secret "environment-variable=SMARTCAPTCHA_SERVER_SECRET,id=${SECRET_IDS[3]},version-id=${SECRET_VERSIONS[3]},key=SMARTCAPTCHA_SERVER_SECRET" \
    --format json)"
  VERSION_ID_FOR_TAG="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$version_json")"
  yc serverless function version set-tag \
    --id "$VERSION_ID_FOR_TAG" \
    --tag prod \
    --format json >/dev/null
fi

VERSION_ID="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$version_json")"
VERSION_STATUS="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["status"])' <<<"$version_json")"

python3.12 - "$FUNCTION_ID" "$VERSION_ID" "$VERSION_STATUS" >"$HOME/promakers-prod-function-result.json" <<'PY'
import json
import sys
print(json.dumps({
    "function_id": sys.argv[1],
    "version_id": sys.argv[2],
    "status": sys.argv[3],
    "tag": "prod",
}, indent=2))
PY

cat "$HOME/promakers-prod-function-result.json"
if [[ "$VERSION_STATUS" != "ACTIVE" ]]; then
  echo "Function version is not ACTIVE" >&2
  exit 1
fi

echo "PROD_FUNCTION_READY"
