"""YDB Query API adapter. Imported lazily; offline tests do not require ydb."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import ydb

from diagnostics import technical_exception
from models import ClaimResult, RateLimited, RateSubject, RequestData, StoreUnavailable
from store import RECEIPT_RETENTION_SECONDS, REQUEST_RETENTION_SECONDS


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _as_datetime(value: datetime | int | float) -> datetime:
    """YDB SDK Timestamp rows are integer microseconds since Unix epoch."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, int) and not isinstance(value, bool):
        return _EPOCH + timedelta(microseconds=value)
    if isinstance(value, float):
        return datetime.fromtimestamp(value, timezone.utc)
    raise TypeError("unsupported Timestamp value")


def _timestamp(value: datetime | int | float) -> tuple[datetime, Any]:
    """Every Timestamp parameter is explicitly typed, including SDK int rows."""
    return (_as_datetime(value), ydb.PrimitiveType.Timestamp)


def _expired(value: datetime | int | float, now: float) -> bool:
    return _as_datetime(value).timestamp() <= now


def _retry_after(now: float, end_ms: int) -> int:
    return max(1, math.ceil(end_ms / 1000 - now))


class YDBStore:
    def __init__(self, endpoint: str, database: str, credentials: Any = None):
        if credentials is None:
            credentials = ydb.credentials_from_env_variables()
        if credentials is None and hasattr(ydb, "yc"):
            credentials = ydb.yc.MetadataCredentials()
        config = ydb.DriverConfig(
            endpoint,
            database,
            credentials=credentials,
            root_certificates=ydb.load_ydb_root_certificate(),
        )
        self.driver = ydb.Driver(config)
        try:
            self.driver.wait(timeout=5)
        except Exception as error:
            technical_exception("ydb_driver_wait_failed", error)
            try:
                self.driver.stop()
            except Exception as stop_error:
                technical_exception("ydb_driver_stop_failed", stop_error)
            raise StoreUnavailable() from None
        self.pool = ydb.QuerySessionPool(self.driver)

    def close(self) -> None:
        self.pool.stop()
        self.driver.stop()

    @staticmethod
    def _rows(tx: Any, query: str, parameters: dict[str, Any]) -> list[Any]:
        with tx.execute(query, parameters) as result_sets:
            return [row for result_set in result_sets for row in result_set.rows]

    def _run(self, operation: Callable[[Any], Any]) -> Any:
        def callee(session: Any) -> Any:
            tx = session.transaction(ydb.QuerySerializableReadWrite()).begin()
            try:
                result = operation(tx)
            except Exception:
                try:
                    tx.rollback()
                except Exception as rollback_error:
                    technical_exception("ydb_rollback_failed", rollback_error)
                raise
            tx.commit()
            return result

        try:
            return self.pool.retry_operation_sync(callee)
        except RateLimited:
            raise
        except StoreUnavailable:
            raise
        except Exception as error:
            technical_exception("ydb_operation_failed", error)
            raise StoreUnavailable() from None

    @staticmethod
    def _get_request(tx: Any, key: str) -> Any | None:
        rows = YDBStore._rows(
            tx,
            """
            DECLARE $key AS Utf8;
            SELECT idempotency_key, request_hash, status, lease_expires_at_ms,
                   attempt_count, fencing_token, captcha_token_hash, captcha_valid,
                   lead_id, lark_client_token, record_id, response_json,
                   error_status, error_code, created_at, expire_at
            FROM `form_idempotency` WHERE idempotency_key = $key;
            """,
            {"$key": key},
        )
        return rows[0] if rows else None

    @staticmethod
    def _get_receipt(tx: Any, captcha_hash: str) -> Any | None:
        rows = YDBStore._rows(
            tx,
            """
            DECLARE $hash AS Utf8;
            SELECT token_hash, owner_key, owner_fencing_token, status,
                   lease_expires_at_ms, created_at, expire_at
            FROM `form_captcha_receipts` WHERE token_hash = $hash;
            """,
            {"$hash": captcha_hash},
        )
        return rows[0] if rows else None

    @staticmethod
    def _upsert_request(tx: Any, values: dict[str, Any]) -> None:
        YDBStore._rows(
            tx,
            """
            DECLARE $key AS Utf8; DECLARE $hash AS Utf8; DECLARE $status AS Utf8;
            DECLARE $lease AS Int64; DECLARE $attempts AS Int64; DECLARE $fencing AS Int64;
            DECLARE $captcha_hash AS Utf8; DECLARE $captcha_valid AS Bool;
            DECLARE $lead_id AS Utf8; DECLARE $client_token AS Utf8;
            DECLARE $record_id AS Utf8; DECLARE $response AS Utf8;
            DECLARE $error_status AS Int64; DECLARE $error_code AS Utf8;
            DECLARE $created AS Timestamp; DECLARE $updated AS Timestamp;
            DECLARE $expire AS Timestamp;
            UPSERT INTO `form_idempotency` (
                idempotency_key, request_hash, status, lease_expires_at_ms,
                attempt_count, fencing_token, captcha_token_hash, captcha_valid,
                lead_id, lark_client_token, record_id, response_json, error_status,
                error_code, created_at, updated_at, expire_at
            ) VALUES (
                $key, $hash, $status, $lease, $attempts, $fencing, $captcha_hash,
                $captcha_valid, $lead_id, $client_token, $record_id, $response,
                $error_status, $error_code, $created, $updated, $expire
            );
            """,
            values,
        )

    def _charge_counters(self, tx: Any, subjects: list[RateSubject], now: float) -> None:
        pending = []
        for subject in subjects:
            window_start = int(now // subject.window_seconds) * subject.window_seconds
            window_end = window_start + subject.window_seconds
            rows = self._rows(
                tx,
                """
                DECLARE $scope AS Utf8; DECLARE $window AS Int64;
                DECLARE $subject AS Utf8; DECLARE $start AS Int64;
                SELECT `count`, expire_at FROM `form_rate_counters`
                WHERE scope = $scope AND window_seconds = $window
                  AND subject_hash = $subject AND window_start = $start;
                """,
                {
                    "$scope": subject.scope,
                    "$window": subject.window_seconds,
                    "$subject": subject.subject_hash,
                    "$start": window_start,
                },
            )
            count = int(rows[0].count) if rows and not _expired(rows[0].expire_at, now) else 0
            if count >= subject.limit:
                raise RateLimited(max(1, math.ceil(window_end - now)))
            pending.append((subject, window_start, window_end, count + 1))
        for subject, window_start, window_end, count in pending:
            self._rows(
                tx,
                """
                DECLARE $scope AS Utf8; DECLARE $window AS Int64;
                DECLARE $subject AS Utf8; DECLARE $start AS Int64;
                DECLARE $count AS Int64; DECLARE $expire AS Timestamp;
                UPSERT INTO `form_rate_counters`
                    (scope, window_seconds, subject_hash, window_start, `count`, expire_at)
                VALUES ($scope, $window, $subject, $start, $count, $expire);
                """,
                {
                    "$scope": subject.scope,
                    "$window": subject.window_seconds,
                    "$subject": subject.subject_hash,
                    "$start": window_start,
                    "$count": count,
                    # window_end is Unix seconds; SDK row integers below are microseconds.
                    "$expire": _timestamp(datetime.fromtimestamp(window_end, timezone.utc)),
                },
            )

    def claim(
        self,
        request: RequestData,
        request_hash: str,
        captcha_hash: str,
        lead_id: str,
        subjects: list[RateSubject],
        now: float,
        lease_seconds: int,
        captcha_lease_seconds: int,
        max_attempts: int,
    ) -> ClaimResult:
        def operation(tx: Any) -> ClaimResult:
            row = self._get_request(tx, request.idempotency_key)
            now_ms = int(now * 1000)
            if row is not None:
                if row.request_hash != request_hash:
                    return ClaimResult("conflict")
                # Strict token binding precedes every replay/terminal/lease response.
                if row.captcha_token_hash != captcha_hash:
                    return ClaimResult("conflict")
                if _expired(row.expire_at, now):
                    return ClaimResult("request_expired")
                if row.status == "completed":
                    return ClaimResult("completed", response_json=row.response_json)
                if row.status == "failed":
                    return ClaimResult(
                        "failed", error_status=int(row.error_status), error_code=row.error_code
                    )
                if row.status == "processing" and int(row.lease_expires_at_ms) > now_ms:
                    return ClaimResult(
                        "processing", retry_after=_retry_after(now, int(row.lease_expires_at_ms))
                    )
                if int(row.attempt_count) >= max_attempts:
                    return ClaimResult("attempts_exceeded", retry_after=60)

            receipt = self._get_receipt(tx, captcha_hash)
            if receipt is not None:
                if receipt.owner_key != request.idempotency_key:
                    return ClaimResult("captcha_replayed")
                if _expired(receipt.expire_at, now):
                    return ClaimResult("captcha_expired")
                if receipt.status == "failed":
                    return ClaimResult("failed", error_status=403, error_code="captcha_failed")
            captcha_valid = receipt is not None and receipt.status == "valid"

            # Request, receipt reservation and every counter commit in this one tx.
            self._charge_counters(tx, subjects, now)
            attempts = int(row.attempt_count) + 1 if row is not None else 1
            fencing = int(row.fencing_token) + 1 if row is not None else 1
            if not captcha_valid:
                self._rows(
                    tx,
                    """
                    DECLARE $hash AS Utf8; DECLARE $owner AS Utf8; DECLARE $fencing AS Int64;
                    DECLARE $status AS Utf8; DECLARE $lease AS Int64;
                    DECLARE $created AS Timestamp; DECLARE $updated AS Timestamp;
                    DECLARE $expire AS Timestamp;
                    UPSERT INTO `form_captcha_receipts` (
                        token_hash, owner_key, owner_fencing_token, status,
                        lease_expires_at_ms, created_at, updated_at, expire_at
                    ) VALUES ($hash, $owner, $fencing, $status, $lease,
                              $created, $updated, $expire);
                    """,
                    {
                        "$hash": captcha_hash,
                        "$owner": request.idempotency_key,
                        "$fencing": fencing,
                        "$status": "validating",
                        "$lease": now_ms + captcha_lease_seconds * 1000,
                        "$created": _timestamp(receipt.created_at if receipt is not None else now),
                        "$updated": _timestamp(now),
                        "$expire": _timestamp(
                            receipt.expire_at if receipt is not None else now + RECEIPT_RETENTION_SECONDS
                        ),
                    },
                )
            self._upsert_request(
                tx,
                {
                    "$key": request.idempotency_key,
                    "$hash": request_hash,
                    "$status": "processing",
                    "$lease": now_ms + lease_seconds * 1000,
                    "$attempts": attempts,
                    "$fencing": fencing,
                    "$captcha_hash": captcha_hash,
                    "$captcha_valid": captcha_valid,
                    "$lead_id": row.lead_id if row is not None else lead_id,
                    "$client_token": row.lark_client_token if row is not None else request.idempotency_key,
                    "$record_id": row.record_id if row is not None else "",
                    "$response": row.response_json if row is not None else "",
                    "$error_status": 0,
                    "$error_code": "",
                    "$created": _timestamp(row.created_at if row is not None else now),
                    "$updated": _timestamp(now),
                    "$expire": _timestamp(
                        row.expire_at if row is not None else now + REQUEST_RETENTION_SECONDS
                    ),
                },
            )
            return ClaimResult(
                "acquired",
                attempt_count=attempts,
                fencing_token=fencing,
                lead_id=row.lead_id if row is not None else lead_id,
                lark_client_token=row.lark_client_token if row is not None else request.idempotency_key,
                captcha_token_hash=captcha_hash,
                captcha_valid=captcha_valid,
            )

        return self._run(operation)

    @staticmethod
    def _current_request(
        row: Any,
        request_hash: str,
        fencing_token: int,
        now: float,
    ) -> bool:
        return bool(
            row is not None
            and row.request_hash == request_hash
            and row.status == "processing"
            and int(row.fencing_token) == fencing_token
            and int(row.lease_expires_at_ms) > int(now * 1000)
            and not _expired(row.expire_at, now)
        )

    def finish_captcha(
        self,
        idempotency_key: str,
        request_hash: str,
        captcha_hash: str,
        fencing_token: int,
        status: str,
        now: float,
    ) -> bool:
        def operation(tx: Any) -> bool:
            request = self._get_request(tx, idempotency_key)
            receipt = self._get_receipt(tx, captcha_hash)
            if not self._current_request(request, request_hash, fencing_token, now):
                return False
            if not bool(
                receipt is not None
                and receipt.owner_key == idempotency_key
                and int(receipt.owner_fencing_token) == fencing_token
                and receipt.status == "validating"
                and int(receipt.lease_expires_at_ms) > int(now * 1000)
                and not _expired(receipt.expire_at, now)
            ):
                return False
            now_ms = int(now * 1000)
            self._rows(
                tx,
                """
                DECLARE $hash AS Utf8; DECLARE $owner AS Utf8; DECLARE $fencing AS Int64;
                DECLARE $status AS Utf8; DECLARE $updated AS Timestamp;
                DECLARE $now_ms AS Int64; DECLARE $now_ts AS Timestamp;
                UPDATE `form_captcha_receipts`
                SET status = $status, lease_expires_at_ms = 0, updated_at = $updated
                WHERE token_hash = $hash AND owner_key = $owner
                  AND owner_fencing_token = $fencing AND status = 'validating'
                  AND lease_expires_at_ms > $now_ms AND expire_at > $now_ts;
                """,
                {
                    "$hash": captcha_hash,
                    "$owner": idempotency_key,
                    "$fencing": fencing_token,
                    "$status": status,
                    "$updated": _timestamp(now),
                    "$now_ms": now_ms,
                    "$now_ts": _timestamp(now),
                },
            )
            self._rows(
                tx,
                """
                DECLARE $key AS Utf8; DECLARE $hash AS Utf8; DECLARE $fencing AS Int64;
                DECLARE $captcha_hash AS Utf8; DECLARE $valid AS Bool;
                DECLARE $updated AS Timestamp; DECLARE $now_ms AS Int64;
                DECLARE $now_ts AS Timestamp;
                UPDATE `form_idempotency`
                SET captcha_valid = $valid, updated_at = $updated
                WHERE idempotency_key = $key AND request_hash = $hash
                  AND status = 'processing' AND fencing_token = $fencing
                  AND captcha_token_hash = $captcha_hash
                  AND lease_expires_at_ms > $now_ms AND expire_at > $now_ts;
                """,
                {
                    "$key": idempotency_key,
                    "$hash": request_hash,
                    "$fencing": fencing_token,
                    "$captcha_hash": captcha_hash,
                    "$valid": status == "valid",
                    "$updated": _timestamp(now),
                    "$now_ms": now_ms,
                    "$now_ts": _timestamp(now),
                },
            )
            return True

        return self._run(operation)

    def fail_request(
        self,
        idempotency_key: str,
        request_hash: str,
        fencing_token: int,
        status: str,
        error_status: int,
        error_code: str,
        now: float,
    ) -> bool:
        def operation(tx: Any) -> bool:
            row = self._get_request(tx, idempotency_key)
            if not self._current_request(row, request_hash, fencing_token, now):
                return False
            self._rows(
                tx,
                """
                DECLARE $key AS Utf8; DECLARE $hash AS Utf8; DECLARE $fencing AS Int64;
                DECLARE $status AS Utf8; DECLARE $error_status AS Int64;
                DECLARE $error_code AS Utf8; DECLARE $updated AS Timestamp;
                DECLARE $now_ms AS Int64; DECLARE $now_ts AS Timestamp;
                UPDATE `form_idempotency`
                SET status = $status, lease_expires_at_ms = 0,
                    error_status = $error_status, error_code = $error_code,
                    updated_at = $updated
                WHERE idempotency_key = $key AND request_hash = $hash
                  AND status = 'processing' AND fencing_token = $fencing
                  AND lease_expires_at_ms > $now_ms AND expire_at > $now_ts;
                """,
                {
                    "$key": idempotency_key,
                    "$hash": request_hash,
                    "$fencing": fencing_token,
                    "$status": status,
                    "$error_status": error_status,
                    "$error_code": error_code,
                    "$updated": _timestamp(now),
                    "$now_ms": int(now * 1000),
                    "$now_ts": _timestamp(now),
                },
            )
            return True

        return self._run(operation)

    def complete_request(
        self,
        idempotency_key: str,
        request_hash: str,
        fencing_token: int,
        record_id: str,
        response_json: str,
        now: float,
    ) -> bool:
        def operation(tx: Any) -> bool:
            row = self._get_request(tx, idempotency_key)
            if not self._current_request(row, request_hash, fencing_token, now):
                return False
            self._rows(
                tx,
                """
                DECLARE $key AS Utf8; DECLARE $hash AS Utf8; DECLARE $fencing AS Int64;
                DECLARE $record_id AS Utf8; DECLARE $response AS Utf8;
                DECLARE $updated AS Timestamp; DECLARE $now_ms AS Int64;
                DECLARE $now_ts AS Timestamp;
                UPDATE `form_idempotency`
                SET status = 'completed', lease_expires_at_ms = 0,
                    record_id = $record_id, response_json = $response,
                    error_status = 0, error_code = '', updated_at = $updated
                WHERE idempotency_key = $key AND request_hash = $hash
                  AND status = 'processing' AND fencing_token = $fencing
                  AND lease_expires_at_ms > $now_ms AND expire_at > $now_ts;
                """,
                {
                    "$key": idempotency_key,
                    "$hash": request_hash,
                    "$fencing": fencing_token,
                    "$record_id": record_id,
                    "$response": response_json,
                    "$updated": _timestamp(now),
                    "$now_ms": int(now * 1000),
                    "$now_ts": _timestamp(now),
                },
            )
            return True

        return self._run(operation)
