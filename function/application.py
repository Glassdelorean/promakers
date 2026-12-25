"""Request orchestration; all durable coordination is delegated to Store."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from config import Config
from diagnostics import technical_exception
from models import APIError, Preflight, RateLimited, RequestData, StoreUnavailable
from providers import CaptchaUnavailable, CaptchaValidationFailed, IndeterminateLarkError, LarkError
from store import rate_subjects, request_hash, token_hash
from validation import parse_request


def allowed_origin(event: Any, origins: dict[str, str]) -> str:
    if not isinstance(event, dict) or not isinstance(event.get("headers"), dict):
        return ""
    for key, value in event["headers"].items():
        if isinstance(key, str) and key.lower() == "origin" and value in origins:
            return value
    return ""


class Application:
    def __init__(
        self,
        config: Config,
        store: Any,
        captcha: Any,
        lark: Any,
        notifier: Any,
        clock: Callable[[], float] = time.time,
    ):
        self.config = config
        self.store = store
        self.captcha = captcha
        self.lark = lark
        self.notifier = notifier
        self.clock = clock

    def _allowed_origin(self, event: Any) -> str:
        return allowed_origin(event, self.config.origins)

    @staticmethod
    def _response(
        status: int,
        body: dict[str, Any] | None,
        origin: str = "",
        retry_after: int | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Cache-Control": "no-store",
            "Content-Type": "application/json; charset=utf-8",
            "X-Content-Type-Options": "nosniff",
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Idempotency-Key",
            "Vary": "Origin",
        }
        if origin:
            headers["Access-Control-Allow-Origin"] = origin
        if retry_after is not None:
            headers["Retry-After"] = str(max(1, retry_after))
        if status == 405:
            headers["Allow"] = "POST, OPTIONS"
        return {
            "statusCode": status,
            "headers": headers,
            "body": "" if body is None else json.dumps(body, ensure_ascii=False, separators=(",", ":")),
        }

    def _error(self, error: APIError, request_id: str, origin: str) -> dict[str, Any]:
        return self._response(
            error.status,
            {"ok": False, "code": error.code, "requestId": request_id},
            origin,
            error.retry_after,
        )

    @staticmethod
    def _now_utc(now: float) -> str:
        return datetime.fromtimestamp(now, timezone.utc).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _require_current(applied: bool) -> None:
        if not applied:
            raise APIError(409, "stale_attempt")

    def _process(self, request: RequestData, request_id: str) -> dict[str, Any]:
        req_hash = request_hash(request)
        captcha_hash = token_hash(request.captcha_token)
        claim = self.store.claim(
            request=request,
            request_hash=req_hash,
            captcha_hash=captcha_hash,
            lead_id=str(uuid.uuid4()),
            subjects=rate_subjects(request, self.config.rate_limit_pepper),
            now=self.clock(),
            lease_seconds=self.config.processing_lease_seconds,
            captcha_lease_seconds=self.config.captcha_lease_seconds,
            max_attempts=self.config.max_attempts,
        )
        if claim.action == "completed":
            return self._response(200, json.loads(claim.response_json), request.origin)
        if claim.action == "processing":
            return self._response(
                202,
                {"ok": False, "code": "processing", "requestId": request_id},
                request.origin,
                claim.retry_after,
            )
        if claim.action == "conflict":
            raise APIError(409, "idempotency_conflict")
        if claim.action == "captcha_replayed":
            raise APIError(409, "captcha_replayed")
        if claim.action == "request_expired":
            raise APIError(409, "idempotency_expired")
        if claim.action == "captcha_expired":
            raise APIError(403, "captcha_expired")
        if claim.action == "attempts_exceeded":
            raise APIError(429, "attempts_exceeded", claim.retry_after)
        if claim.action == "failed":
            raise APIError(claim.error_status or 409, claim.error_code or "request_failed")
        if claim.action != "acquired":
            raise StoreUnavailable()

        if not claim.captcha_valid:
            try:
                self.captcha.validate(request.captcha_token, request.source_ip)
            except CaptchaValidationFailed:
                failed_at = self.clock()
                applied = self.store.finish_captcha(
                    request.idempotency_key,
                    req_hash,
                    captcha_hash,
                    claim.fencing_token,
                    "failed",
                    failed_at,
                )
                self._require_current(applied)
                applied = self.store.fail_request(
                    request.idempotency_key,
                    req_hash,
                    claim.fencing_token,
                    "failed",
                    403,
                    "captcha_failed",
                    failed_at,
                )
                self._require_current(applied)
                raise APIError(403, "captcha_failed") from None
            except CaptchaUnavailable:
                failed_at = self.clock()
                applied = self.store.finish_captcha(
                    request.idempotency_key,
                    req_hash,
                    captcha_hash,
                    claim.fencing_token,
                    "pending",
                    failed_at,
                )
                self._require_current(applied)
                applied = self.store.fail_request(
                    request.idempotency_key,
                    req_hash,
                    claim.fencing_token,
                    "retryable",
                    503,
                    "captcha_unavailable",
                    failed_at,
                )
                self._require_current(applied)
                raise APIError(503, "captcha_unavailable", 5) from None
            applied = self.store.finish_captcha(
                request.idempotency_key,
                req_hash,
                captcha_hash,
                claim.fencing_token,
                "valid",
                self.clock(),
            )
            self._require_current(applied)

        consented_at = self._now_utc(self.clock())
        lark_fields = {
            "name": request.fields["name"],
            "company": request.fields["company"],
            "email": request.fields["email"],
            "phone": request.fields["phone"],
            "message": request.fields["message"],
            "lead_id": claim.lead_id,
            "policy_version": self.config.policy_version,
            "policy_sha256": self.config.policy_sha256,
            "consented_at_utc": consented_at,
            "locale": request.locale,
            "source": request.source,
        }
        try:
            record_id = self.lark.create_record(lark_fields, claim.lark_client_token)
        except IndeterminateLarkError:
            applied = self.store.fail_request(
                request.idempotency_key,
                req_hash,
                claim.fencing_token,
                "retryable",
                503,
                "lark_outcome_unknown",
                self.clock(),
            )
            self._require_current(applied)
            raise APIError(503, "lark_outcome_unknown", 5) from None
        except LarkError:
            applied = self.store.fail_request(
                request.idempotency_key,
                req_hash,
                claim.fencing_token,
                "failed",
                502,
                "lark_rejected",
                self.clock(),
            )
            self._require_current(applied)
            raise APIError(502, "lark_rejected") from None

        response_body = {
            "ok": True,
            "leadId": claim.lead_id,
            "recordId": record_id,
            "requestId": request_id,
        }
        response_json = json.dumps(response_body, ensure_ascii=False, separators=(",", ":"))
        completed = self.store.complete_request(
            request.idempotency_key,
            req_hash,
            claim.fencing_token,
            record_id,
            response_json,
            self.clock(),
        )
        self._require_current(completed)
        try:
            self.notifier.notify(
                {"lead_id": claim.lead_id, "source": request.source, "created_at_utc": consented_at}
            )
        except Exception as error:
            technical_exception("notification_failed", error, request_id)
        return self._response(200, response_body, request.origin)

    def handle(self, event: dict[str, Any], context: Any = None) -> dict[str, Any]:
        request_id = str(uuid.uuid4())
        origin = self._allowed_origin(event)
        try:
            parsed = parse_request(event, self.config)
            if isinstance(parsed, Preflight):
                return self._response(204, None, parsed.origin)
            return self._process(parsed, request_id)
        except APIError as error:
            return self._error(error, request_id, origin)
        except RateLimited as error:
            return self._error(APIError(429, "rate_limited", error.retry_after), request_id, origin)
        except StoreUnavailable:
            return self._error(APIError(503, "store_unavailable", 5), request_id, origin)
        except Exception as error:
            technical_exception("unhandled_application_error", error, request_id)
            return self._error(APIError(500, "internal_error"), request_id, origin)
