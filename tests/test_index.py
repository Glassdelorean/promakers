from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch

from fakes import FUNCTION, Harness, ORIGIN, make_event  # noqa: F401
import index as entrypoint
from models import StoreUnavailable


class FunctionEntrypointTests(unittest.TestCase):
    def setUp(self):
        self.event = make_event()

    def test_store_initialization_failure_is_sanitized_503(self):
        config = Harness().config
        with (
            patch.object(entrypoint, "get_application", side_effect=StoreUnavailable()),
            patch.object(entrypoint.Config, "from_env", return_value=config),
            patch.object(entrypoint, "technical_exception") as log_error,
        ):
            response = entrypoint.handler(self.event, None)
        body = json.loads(response["body"])
        self.assertEqual(503, response["statusCode"])
        self.assertFalse(body["ok"])
        self.assertEqual("store_unavailable", body["code"])
        self.assertTrue(body["requestId"])
        self.assertEqual("5", response["headers"]["Retry-After"])
        self.assertEqual(ORIGIN, response["headers"]["Access-Control-Allow-Origin"])
        serialized = json.dumps(response)
        self.assertNotIn("stackTrace", serialized)
        self.assertNotIn("errorType", serialized)
        log_error.assert_called_once()

    def test_unexpected_initialization_failure_hides_exception_details(self):
        secret_error = "sensitive provider details and stack must not escape"
        with (
            patch.object(entrypoint, "get_application", side_effect=ValueError(secret_error)),
            patch.object(entrypoint.Config, "from_env", side_effect=ValueError(secret_error)),
            patch.object(entrypoint, "technical_exception") as log_error,
        ):
            response = entrypoint.handler(self.event, None)
        body = json.loads(response["body"])
        self.assertEqual(500, response["statusCode"])
        self.assertEqual("internal_error", body["code"])
        self.assertTrue(body["requestId"])
        serialized = json.dumps(response)
        self.assertNotIn(secret_error, serialized)
        self.assertNotIn("stackTrace", serialized)
        self.assertNotIn("errorType", serialized)
        self.assertNotIn("Access-Control-Allow-Origin", response["headers"])
        log_error.assert_called_once()

    def test_initialized_application_delegates_unchanged(self):
        application = Mock()
        application.handle.return_value = {"statusCode": 204, "headers": {}, "body": ""}
        with patch.object(entrypoint, "get_application", return_value=application):
            response = entrypoint.handler(self.event, None)
        self.assertEqual(204, response["statusCode"])
        application.handle.assert_called_once_with(self.event, None)


if __name__ == "__main__":
    unittest.main()
