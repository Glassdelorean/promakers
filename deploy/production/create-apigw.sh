#!/usr/bin/env bash
set -euo pipefail

FOLDER_ID="b1gp1j6el2mrbuet4pea"
GATEWAY_NAME="promakers-prod-leads"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RENDERED_SPEC="$HOME/promakers-prod-apigw-openapi.json"

if [[ $# -ne 1 || ! "$1" =~ ^[a-z0-9]{15,30}$ ]]; then
  echo "Usage: bash deploy/production/create-apigw.sh <PRODUCTION_SWS_SECURITY_PROFILE_ID>" >&2
  exit 2
fi
SWS_ID="$1"

python3.12 "$REPO_ROOT/deploy/production/validate-apigw.py"

sws_json="$(yc smartwebsecurity security-profile get --id "$SWS_ID" --format json)"
python3.12 -c '
import json
import sys
profile = json.load(sys.stdin)
assert profile["folder_id"] == sys.argv[1], "SWS profile is outside the production folder"
assert profile.get("status", "ACTIVE") == "ACTIVE"
' "$FOLDER_ID" <<<"$sws_json"

if gateway_json="$(yc serverless api-gateway get --name "$GATEWAY_NAME" --folder-id "$FOLDER_ID" --format json 2>/dev/null)"; then
  echo "Using existing production API Gateway"
else
  python3.12 - "$REPO_ROOT/deploy/production/apigw-openapi.json" "$RENDERED_SPEC" "$SWS_ID" <<'PY'
from pathlib import Path
import sys
source = Path(sys.argv[1]).read_text(encoding="utf-8")
placeholder = "__PROD_SWS_SECURITY_PROFILE_ID__"
assert source.count(placeholder) == 1
rendered = source.replace(placeholder, sys.argv[3])
assert "__PROD_" not in rendered and "__TEST_" not in rendered
Path(sys.argv[2]).write_text(rendered, encoding="utf-8", newline="\n")
PY
  gateway_json="$(yc serverless api-gateway create \
    --name "$GATEWAY_NAME" \
    --folder-id "$FOLDER_ID" \
    --openapi-spec "$RENDERED_SPEC" \
    --format json)"
fi

GATEWAY_ID="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["id"])' <<<"$gateway_json")"
DOMAIN="$(python3.12 -c 'import json,sys; print(json.load(sys.stdin)["domain"])' <<<"$gateway_json")"
python3.12 - "$GATEWAY_ID" "$DOMAIN" >"$HOME/promakers-prod-apigw-result.json" <<'PY'
import json
import sys
print(json.dumps({
    "gateway_id": sys.argv[1],
    "domain": sys.argv[2],
    "leads_endpoint": f"https://{sys.argv[2]}/v1/leads",
    "status": "PROD_APIGW_READY",
}, indent=2))
PY
cat "$HOME/promakers-prod-apigw-result.json"
