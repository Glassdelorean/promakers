from __future__ import annotations

import base64
import copy
import json
import unittest
import uuid
import unicodedata

from fakes import (
    Harness,
    ORIGIN,
    POLICY_SHA256,
    assert_no_external_calls,
    make_event,
    response_json,
    valid_payload,
)
from config import Config, parse_origins
from store import rate_subjects, request_hash
from validation import parse_request


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()

    def reject(self, event, status, code):
        response = self.h.app.handle(event)
        self.assertEqual(status, response["statusCode"], response)
        self.assertEqual(code, response_json(response)["code"])
        self.assertEqual("no-store", response["headers"]["Cache-Control"])
        assert_no_external_calls(self.h)
        return response

    def test_valid_request_normalizes_nfc_and_trims(self):
        event = make_event()
        payload = valid_payload()
        payload["fields"]["name"] = "  Ива\u0301н  "
        payload["fields"]["company"] = "  Company  "
        payload["fields"]["message"] = "  Первая строка\nВторая строка  "
        event["body"] = json.dumps(payload, ensure_ascii=False)
        response = self.h.app.handle(event)
        self.assertEqual(200, response["statusCode"], response)
        fields = self.h.lark.calls[0][0]
        self.assertEqual(unicodedata.normalize("NFC", "Ива\u0301н"), fields["name"])
        self.assertEqual("Company", fields["company"])
        self.assertEqual("Первая строка\nВторая строка", fields["message"])
        self.assertEqual("promakers.pro", fields["source"])
        self.assertEqual(POLICY_SHA256, fields["policy_sha256"])
        self.assertNotIn("accepted_at", fields)

    def test_base64_body_is_supported(self):
        event = make_event()
        event["body"] = base64.b64encode(event["body"].encode()).decode()
        event["isBase64Encoded"] = True
        self.assertEqual(200, self.h.app.handle(event)["statusCode"])

    def test_malformed_json_and_non_object_json(self):
        for body in ["{", "", "null", "[]", '"text"', b"\xff".decode("latin1")]:
            with self.subTest(body=body):
                event = make_event()
                event["body"] = body
                response = self.h.app.handle(event)
                self.assertIn(response["statusCode"], {400, 422})
                self.assertEqual([], self.h.captcha.calls)
                self.assertEqual([], self.h.lark.calls)

    def test_invalid_utf8_base64_and_non_finite_numbers(self):
        for raw in [b"\xff", b'{"x":NaN}']:
            with self.subTest(raw=raw):
                event = make_event()
                event["body"] = base64.b64encode(raw).decode()
                event["isBase64Encoded"] = True
                self.reject(event, 400, "invalid_json")

    def test_duplicate_json_members_are_rejected_at_every_level(self):
        bodies = [
            '{"fields":{},"fields":{},"captcha_token":"x","consent":{}}',
            '{"fields":{"name":"a","name":"b"},"captcha_token":"x","consent":{}}',
            '{"fields":{},"captcha_token":"x","consent":{"accepted":true,"accepted":true}}',
        ]
        for body in bodies:
            with self.subTest(body=body):
                event = make_event()
                event["body"] = body
                self.reject(event, 400, "invalid_json")

    def test_unknown_and_missing_top_level_members(self):
        for mutate in [
            lambda p: p.update(timestamp="client-time"),
            lambda p: p.update(fields={"name": "x"}),
            lambda p: p.pop("captcha_token"),
            lambda p: p.pop("consent"),
        ]:
            with self.subTest(mutate=mutate):
                payload = valid_payload()
                mutate(payload)
                event = make_event(payload)
                response = self.h.app.handle(event)
                self.assertIn(response["statusCode"], {400, 422})
                assert_no_external_calls(self.h)

    def test_fields_require_exact_allowlist(self):
        for fields in [
            {"name": "a"},
            {**valid_payload()["fields"], "source": "attacker"},
            {**valid_payload()["fields"], "consented_at": "attacker"},
        ]:
            with self.subTest(fields=fields):
                payload = valid_payload()
                payload["fields"] = fields
                self.reject(make_event(payload), 422, "invalid_fields")

    def test_all_fields_must_be_strings(self):
        for name, value in [("name", 1), ("email", None), ("phone", False), ("message", ["x"])]:
            with self.subTest(name=name):
                payload = valid_payload()
                payload["fields"][name] = value
                self.reject(make_event(payload), 422, "invalid_fields")

    def test_field_boundaries(self):
        cases = [("name", ""), ("name", "x" * 201), ("company", "x" * 301), ("message", ""), ("message", "x" * 4001)]
        for name, value in cases:
            with self.subTest(name=name, length=len(value)):
                payload = valid_payload()
                payload["fields"][name] = value
                self.reject(make_event(payload), 422, "invalid_fields")
        payload = valid_payload()
        payload["fields"].update(name="x" * 200, company="x" * 300, message="x" * 4000)
        self.assertEqual(200, self.h.app.handle(make_event(payload))["statusCode"])

    def test_control_characters_are_rejected(self):
        for name, value in [("name", "a\nb"), ("company", "a\u0000b"), ("message", "a\u0000b")]:
            with self.subTest(name=name):
                payload = valid_payload()
                payload["fields"][name] = value
                self.reject(make_event(payload), 422, "invalid_fields")

    def test_email_syntax_and_idna_domain(self):
        invalid = ["a", "a@@b.com", ".a@b.com", "a..b@c.com", "a@localhost", "a@-bad.com", "a@b.c", "a b@c.com"]
        for email in invalid:
            with self.subTest(email=email):
                payload = valid_payload()
                payload["fields"]["email"] = email
                self.reject(make_event(payload), 422, "invalid_fields")
        payload = valid_payload()
        payload["fields"]["email"] = "user@пример.рф"
        self.assertEqual(200, self.h.app.handle(make_event(payload))["statusCode"])

    def test_email_length_limits(self):
        payload = valid_payload()
        payload["fields"]["email"] = "a" * 65 + "@example.com"
        self.reject(make_event(payload), 422, "invalid_fields")

    def test_phone_charset_and_digits(self):
        for phone in ["abc", "+", "12", "++79991234567", "7+9991234567", "1" * 21]:
            with self.subTest(phone=phone):
                payload = valid_payload()
                payload["fields"]["phone"] = phone
                self.reject(make_event(payload), 422, "invalid_fields")
        for index, phone in enumerate(["", "+7 (999) 123-45-67", "123"]):
            payload = valid_payload()
            payload["fields"]["phone"] = phone
            payload["captcha_token"] = f"valid-phone-{index}"
            self.assertEqual(200, self.h.app.handle(make_event(payload))["statusCode"])

    def test_consent_is_exact_and_boolean_true(self):
        for accepted in [False, 1, "true", None]:
            with self.subTest(accepted=accepted):
                payload = valid_payload()
                payload["consent"]["accepted"] = accepted
                self.reject(make_event(payload), 422, "invalid_consent")

    def test_policy_version_locale_and_client_timestamp(self):
        for consent in [
            {"accepted": True, "policy_version": "old", "locale": "ru"},
            {"accepted": True, "policy_version": valid_payload()["consent"]["policy_version"], "locale": "de"},
            {**valid_payload()["consent"], "timestamp": "client"},
        ]:
            with self.subTest(consent=consent):
                payload = valid_payload()
                payload["consent"] = consent
                response = self.h.app.handle(make_event(payload))
                self.assertEqual(422, response["statusCode"])
                assert_no_external_calls(self.h)

    def test_captcha_token_shape(self):
        for token in ["", " token", "token ", "x" * 4097, "a\u0000b", 123]:
            with self.subTest(token=token):
                payload = valid_payload()
                payload["captcha_token"] = token
                self.reject(make_event(payload), 422, "invalid_captcha_token")

    def test_content_type_is_json_only(self):
        for value in [None, "text/plain", "application/x-www-form-urlencoded", "application/xml"]:
            with self.subTest(value=value):
                event = make_event()
                if value is None:
                    del event["headers"]["Content-Type"]
                else:
                    event["headers"]["Content-Type"] = value
                self.reject(event, 415, "unsupported_media_type")

    def test_origin_is_required_and_exact(self):
        for origin in [None, "https://attacker.example", "https://promakers.pro/", "HTTPS://promakers.pro"]:
            with self.subTest(origin=origin):
                event = make_event()
                if origin is None:
                    del event["headers"]["Origin"]
                else:
                    event["headers"]["Origin"] = origin
                response = self.reject(event, 403, "origin_forbidden")
                self.assertNotIn("Access-Control-Allow-Origin", response["headers"])

    def test_methods_and_preflight(self):
        event = make_event()
        event["requestContext"]["http"]["method"] = "GET"
        response = self.reject(event, 405, "method_not_allowed")
        self.assertEqual("POST, OPTIONS", response["headers"]["Allow"])
        event = make_event()
        event["requestContext"]["http"]["method"] = "OPTIONS"
        event["body"] = ""
        event["headers"].pop("Content-Type")
        event["headers"].pop("Idempotency-Key")
        response = self.h.app.handle(event)
        self.assertEqual(204, response["statusCode"])
        self.assertEqual("", response["body"])

    def test_idempotency_key_must_be_uuid4(self):
        for key in ["", "not-a-uuid", str(uuid.uuid1()), str(uuid.uuid4())[:-1], "{123e4567-e89b-42d3-a456-426614174000}"]:
            with self.subTest(key=key):
                event = make_event(key=key)
                if not key:
                    del event["headers"]["Idempotency-Key"]
                self.reject(event, 400, "invalid_idempotency_key")

    def test_uppercase_uuid4_is_canonicalized(self):
        key = str(uuid.uuid4()).upper()
        response = self.h.app.handle(make_event(key=key))
        self.assertEqual(200, response["statusCode"])
        self.assertIn(key.lower(), self.h.store.requests)

    def test_body_limit_plain_and_base64(self):
        for encoded in [False, True]:
            with self.subTest(encoded=encoded):
                event = make_event()
                raw = b" " * (32 * 1024 + 1)
                event["body"] = base64.b64encode(raw).decode() if encoded else raw.decode()
                event["isBase64Encoded"] = encoded
                self.reject(event, 413, "body_too_large")

    def test_invalid_base64_and_encoding_flag(self):
        event = make_event()
        event["body"] = "not base64!"
        event["isBase64Encoded"] = True
        self.reject(event, 400, "invalid_base64")
        event = make_event()
        event["isBase64Encoded"] = "false"
        self.reject(event, 400, "invalid_body_encoding")

    def test_source_ip_v1_v2_and_missing(self):
        for version in [1, 2]:
            with self.subTest(version=version):
                h = Harness()
                response = h.app.handle(make_event(version=version, source_ip="2001:db8::1234"))
                self.assertEqual(200, response["statusCode"])
                self.assertEqual("2001:db8::1234", h.captcha.calls[0][1])
        event = make_event()
        event["requestContext"] = {}
        event["httpMethod"] = "POST"
        self.reject(event, 400, "invalid_source_ip")

    def test_source_ip_must_be_literal_and_xff_is_ignored(self):
        for source_ip in ["not-ip", "203.0.113.1:443", ""]:
            with self.subTest(source_ip=source_ip):
                event = make_event(source_ip=source_ip)
                self.reject(event, 400, "invalid_source_ip")
        event = make_event(source_ip="198.51.100.8")
        event["headers"]["X-Forwarded-For"] = "203.0.113.99"
        self.assertEqual(200, self.h.app.handle(event)["statusCode"])
        self.assertEqual("198.51.100.8", self.h.captcha.calls[0][1])

    def test_request_hash_excludes_captcha_but_covers_consent_and_source(self):
        first = parse_request(make_event(), self.h.config)
        second_event = make_event()
        second_payload = valid_payload()
        second_payload["captcha_token"] = "different"
        second_event["body"] = json.dumps(second_payload)
        second = parse_request(second_event, self.h.config)
        self.assertEqual(request_hash(first), request_hash(second))
        third_event = make_event(origin="https://example.com")
        third = parse_request(third_event, self.h.config)
        self.assertNotEqual(request_hash(first), request_hash(third))

    def test_rate_subjects_are_hmac_only_and_ipv6_uses_64(self):
        request = parse_request(make_event(source_ip="2001:db8:1:2::123"), self.h.config)
        subjects = rate_subjects(request, self.h.config.rate_limit_pepper)
        self.assertEqual(5, len(subjects))
        self.assertNotIn("2001:db8:1:2::123", repr(subjects))
        same_network = parse_request(make_event(source_ip="2001:db8:1:2::ffff"), self.h.config)
        other = rate_subjects(same_network, self.h.config.rate_limit_pepper)
        self.assertEqual(subjects[2].subject_hash, other[2].subject_hash)
        ipv4 = rate_subjects(parse_request(make_event(), self.h.config), self.h.config.rate_limit_pepper)
        self.assertEqual(4, len(ipv4))

    def test_case_insensitive_duplicate_headers_are_rejected(self):
        event = make_event()
        event["headers"]["origin"] = ORIGIN
        self.reject(event, 400, "invalid_headers")

    def test_non_boolean_base64_flag_is_rejected(self):
        event = make_event()
        event["isBase64Encoded"] = 0
        self.reject(event, 400, "invalid_body_encoding")

    def test_config_validation(self):
        self.assertEqual({"https://example.com": "example.com"}, parse_origins("https://example.com"))
        for raw in ["", "example.com", "https://example.com/path", "https://user@example.com"]:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_origins(raw)
        env = {
            "ALLOWED_ORIGINS": ORIGIN,
            "POLICY_VERSION": "v1",
            "POLICY_SHA256": POLICY_SHA256.upper(),
            "RATE_LIMIT_PEPPER": "x" * 32,
        }
        self.assertEqual(POLICY_SHA256, Config.from_env(env).policy_sha256)
        env["RATE_LIMIT_PEPPER"] = "short"
        with self.assertRaises(ValueError):
            Config.from_env(env)


if __name__ == "__main__":
    unittest.main()
