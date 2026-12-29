from __future__ import annotations

import base64
import json
import unittest

from cloudflare.src.access import (
    AccessIdentityError,
    owner_key,
    parse_jwt,
    validate_claims,
)


def b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


class AccessIdentityTests(unittest.TestCase):
    def test_parse_jwt_requires_rs256(self):
        header = b64(json.dumps({"alg": "HS256", "kid": "k1"}).encode())
        payload = b64(json.dumps({"email": "owner@example.com"}).encode())
        token = header + "." + payload + "." + b64(b"signature")
        with self.assertRaises(AccessIdentityError):
            parse_jwt(token)

    def test_parse_jwt_returns_header_payload_and_signing_input(self):
        header_json = json.dumps({"alg": "RS256", "kid": "key-1"}).encode()
        payload_json = json.dumps({"email": "owner@example.com"}).encode()
        first, second = b64(header_json), b64(payload_json)
        token = first + "." + second + "." + b64(b"signature")
        header, payload, signature, signing_input = parse_jwt(token)
        self.assertEqual(header["kid"], "key-1")
        self.assertEqual(payload["email"], "owner@example.com")
        self.assertEqual(signature, b"signature")
        self.assertEqual(signing_input, (first + "." + second).encode("ascii"))

    def test_claims_accept_expected_issuer_audience_and_time(self):
        email = validate_claims(
            {"iss": "https://team.example.cloudflareaccess.com",
             "aud": ["expected-aud"], "exp": 2000, "nbf": 1000,
             "email": "Owner@Example.com"},
            issuer="https://team.example.cloudflareaccess.com",
            audience="expected-aud",
            now=1500,
        )
        self.assertEqual(email, "owner@example.com")

    def test_claims_reject_wrong_audience_and_expired_tokens(self):
        claims = {"iss": "https://team.example.cloudflareaccess.com",
                  "aud": "wrong", "exp": 2000, "email": "owner@example.com"}
        with self.assertRaises(AccessIdentityError):
            validate_claims(claims, issuer=claims["iss"], audience="expected", now=1500)
        claims["aud"] = "expected"
        with self.assertRaises(AccessIdentityError):
            validate_claims(claims, issuer=claims["iss"], audience="expected", now=2000)

    def test_claims_accept_string_audience_and_normalize_email(self):
        claims = {"iss": "https://team.example.cloudflareaccess.com", "aud": "expected-aud",
                  "exp": 2000, "nbf": 1000, "email": " OWNER@Example.com "}
        self.assertEqual(validate_claims(claims, issuer=claims["iss"],
                         audience="expected-aud", now=1500), "owner@example.com")

    def test_owner_key_is_stable_and_case_insensitive(self):
        self.assertEqual(owner_key("Owner@Example.com"), owner_key("owner@example.com"))
        self.assertNotEqual(owner_key("owner@example.com"), owner_key("other@example.com"))


if __name__ == "__main__":
    unittest.main()
