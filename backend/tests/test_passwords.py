import unittest

from backend.app.identity.passwords import hash_password, verify_password


class PasswordHashingTests(unittest.TestCase):
    def test_password_round_trip(self):
        encoded = hash_password("correct horse battery staple")
        self.assertTrue(verify_password("correct horse battery staple", encoded))
        self.assertFalse(verify_password("incorrect password", encoded))

    def test_salts_make_hashes_unique(self):
        first = hash_password("same password")
        second = hash_password("same password")
        self.assertNotEqual(first, second)
        self.assertTrue(verify_password("same password", first))
        self.assertTrue(verify_password("same password", second))

    def test_malformed_or_unsupported_verifiers_fail_closed(self):
        for encoded in ("", "plaintext", "bcrypt$bad", None, "scrypt$999999999$8$1$AA$AA"):
            self.assertFalse(verify_password("password", encoded))

    def test_empty_and_oversized_passwords_are_rejected(self):
        with self.assertRaises(ValueError):
            hash_password("")
        with self.assertRaises(ValueError):
            hash_password("x" * 1025)
        self.assertFalse(verify_password("x" * 1025, "not-a-verifier"))


if __name__ == "__main__":
    unittest.main()
