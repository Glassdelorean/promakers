"""Sanitized technical diagnostics: no messages, arguments, SQL or payload."""

from __future__ import annotations

import logging


logger = logging.getLogger("promakers.form")


def technical_exception(event: str, error: BaseException, request_id: str = "") -> None:
    """Log only fixed event names and exception types, never exception text."""
    logger.error(
        "event=%s request_id=%s exception_type=%s",
        event,
        request_id or "none",
        type(error).__name__,
    )
