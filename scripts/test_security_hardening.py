"""
Security hardening tests for NamVibe.
Tests password hashing, rate limiting, brute force protection, and secret key validation.
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import unittest
from services.password_service import hash_password, verify_password, is_bcrypt_hash, is_sha256_hash
from services.rate_limit_service import rate_check, rate_check_ip, increment_login_attempts, \
    reset_login_attempts, is_login_locked, apply_login_lock


class TestPasswordHashing(unittest.TestCase):

    def test_hash_and_verify(self):
        pw = "SecureP@ss123!"
        h = hash_password(pw)
        self.assertTrue(h.startswith("$2b$"), "Hash should start with bcrypt prefix")
        self.assertTrue(is_bcrypt_hash(h), "is_bcrypt_hash should detect bcrypt hash")
        self.assertTrue(verify_password(pw, h), "Correct password should verify")
        self.assertFalse(verify_password("WrongPassword", h), "Wrong password should not verify")

    def test_verify_legacy_sha256(self):
        import hashlib
        pw = "OldPassword123"
        sha_hash = hashlib.sha256(pw.encode()).hexdigest()
        self.assertTrue(is_sha256_hash(sha_hash), "is_sha256_hash should detect SHA-256 hash")
        self.assertTrue(verify_password(pw, sha_hash), "Legacy SHA-256 password should verify")
        self.assertFalse(verify_password("WrongPassword", sha_hash), "Wrong SHA-256 password should not verify")
        self.assertFalse(is_bcrypt_hash(sha_hash), "SHA-256 hash should not be detected as bcrypt")

    def test_is_bcrypt_hash_edge_cases(self):
        self.assertFalse(is_bcrypt_hash(""), "Empty string is not bcrypt")
        self.assertFalse(is_bcrypt_hash("abc123"), "Short string is not bcrypt")
        self.assertFalse(is_bcrypt_hash(None), "None is not bcrypt")

    def test_is_sha256_hash_edge_cases(self):
        self.assertFalse(is_sha256_hash(""), "Empty string is not SHA-256")
        self.assertFalse(is_sha256_hash("abc"), "Short string is not SHA-256")
        self.assertFalse(is_sha256_hash("ZZZZ" + "0" * 60), "Non-hex chars not SHA-256")
        self.assertFalse(is_sha256_hash(None), "None is not SHA-256")

    def test_upgrade_path(self):
        import hashlib
        pw = "UpgradeMe!"
        sha_hash = hashlib.sha256(pw.encode()).hexdigest()
        self.assertTrue(verify_password(pw, sha_hash), "SHA-256 verify works")
        bcrypt_hash = hash_password(pw)
        self.assertTrue(verify_password(pw, bcrypt_hash), "bcrypt verify works")
        self.assertTrue(is_bcrypt_hash(bcrypt_hash), "New hash is bcrypt")
        self.assertTrue(is_sha256_hash(sha_hash), "Old hash is SHA-256")


class TestRateLimiting(unittest.TestCase):

    def test_rate_check_allows_within_limit(self):
        key = f"test:{os.urandom(4).hex()}"
        for _ in range(5):
            self.assertTrue(rate_check(key, 10, 60), "Should allow within limit")

    def test_rate_check_blocks_over_limit(self):
        key = f"test:{os.urandom(4).hex()}"
        for _ in range(5):
            rate_check(key, 5, 60)
        self.assertFalse(rate_check(key, 5, 60), "Should block over limit")

    def test_rate_check_ip(self):
        ip = f"192.168.{os.urandom(1).hex()}.1"
        for _ in range(3):
            self.assertTrue(rate_check_ip(ip, "test_action", 3, 60))
        self.assertFalse(rate_check_ip(ip, "test_action", 3, 60), "IP rate check should block over limit")


class TestLoginLockout(unittest.TestCase):

    def setUp(self):
        self.identifier = f"testuser_{os.urandom(4).hex()}@example.com"
        reset_login_attempts(self.identifier)

    def test_increment_and_reset(self):
        self.assertEqual(increment_login_attempts(self.identifier), 1)
        self.assertEqual(increment_login_attempts(self.identifier), 2)
        reset_login_attempts(self.identifier)
        locked, _, _ = is_login_locked(self.identifier)
        self.assertFalse(locked, "After reset, should not be locked")

    def test_lock_after_5_attempts(self):
        for i in range(5):
            increment_login_attempts(self.identifier)
        apply_login_lock(self.identifier, 5)
        locked, remaining, attempts = is_login_locked(self.identifier)
        self.assertTrue(locked, "Should be locked after 5 attempts")
        self.assertGreater(remaining, 0, "Lock should have remaining time")
        self.assertGreaterEqual(attempts, 5, "Should track 5+ attempts")

    def test_no_lock_below_threshold(self):
        for i in range(3):
            increment_login_attempts(self.identifier)
        apply_login_lock(self.identifier, 3)
        locked, _, _ = is_login_locked(self.identifier)
        self.assertFalse(locked, "3 attempts should not trigger lock")

    def test_lock_after_10_attempts_longer(self):
        for i in range(10):
            increment_login_attempts(self.identifier)
        apply_login_lock(self.identifier, 10)
        locked, remaining, attempts = is_login_locked(self.identifier)
        self.assertTrue(locked, "Should be locked after 10 attempts")
        self.assertGreaterEqual(remaining, 1800, "10+ attempts should lock for >=30min")
        self.assertGreaterEqual(attempts, 10, "Should track 10+ attempts")


class TestSecretKeyValidation(unittest.TestCase):

    def test_module_importable(self):
        try:
            import app
            self.assertTrue(hasattr(app, "app"), "app module should have Flask app instance")
        except Exception:
            try:
                from dotenv import load_dotenv
                from pathlib import Path
                load_dotenv(dotenv_path=Path(__file__).resolve().parent.parent / ".env")
                import app
                self.assertTrue(hasattr(app, "app"), "app module should have Flask app instance")
            except Exception as e:
                self.fail(f"app module import failed: {e}")

    def test_secret_key_env_var(self):
        from dotenv import load_dotenv
        from pathlib import Path
        load_dotenv(dotenv_path=Path(__file__).resolve().parent.parent / ".env")
        key = os.getenv("SECRET_KEY", "")
        self.assertTrue(len(key) >= 32, "SECRET_KEY should be at least 32 chars")


if __name__ == "__main__":
    unittest.main()
