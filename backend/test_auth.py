import unittest

from auth import AuthManager, LoginThrottle


class AuthManagerTests(unittest.TestCase):
    def manager(self):
        return AuthManager(
            username="dummy-user",
            password_hash="$argon2id$dummy-test-hash",
            role="viewer",
            session_ttl_seconds=300,
            max_login_attempts=3,
            login_window_seconds=60,
            password_verifier=lambda encoded, password: password == "dummy-password",
        )

    def test_preauth_csrf_token_is_single_use(self):
        manager = self.manager()
        token = manager.issue_preauth_csrf()
        self.assertTrue(manager.consume_preauth_csrf(token, token))
        self.assertFalse(manager.consume_preauth_csrf(token, token))
        self.assertFalse(manager.consume_preauth_csrf(token, "different-token"))

    def test_session_id_is_rotated_revocable_and_expires(self):
        manager = self.manager()
        original_token, _ = manager.create_session(now=100.0)
        rotated_token, session = manager.create_session(old_token=original_token, now=110.0)
        self.assertNotEqual(original_token, rotated_token)
        self.assertIsNone(manager.authenticate(original_token, now=111.0))
        self.assertIs(manager.authenticate(rotated_token, now=111.0), session)
        self.assertIsNone(manager.authenticate(rotated_token, now=411.0))

    def test_throttle_locks_after_configured_failed_attempts(self):
        throttle = LoginThrottle(max_attempts=3, window_seconds=60)
        self.assertIsNone(throttle.retry_after("dummy-client", now=100.0))
        throttle.failed("dummy-client", now=100.0)
        throttle.failed("dummy-client", now=101.0)
        self.assertIsNone(throttle.retry_after("dummy-client", now=102.0))
        throttle.failed("dummy-client", now=102.0)
        self.assertIsNotNone(throttle.retry_after("dummy-client", now=103.0))
        throttle.succeeded("dummy-client")
        self.assertIsNone(throttle.retry_after("dummy-client", now=104.0))


if __name__ == "__main__":
    unittest.main()
