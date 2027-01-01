import unittest

from supabase_auth import api_key_headers


class SupabaseApiKeyHeaderTests(unittest.TestCase):
    def test_new_secret_key_is_sent_only_as_api_key(self):
        headers = api_key_headers("sb_secret_dummy-test-key")
        self.assertEqual(headers, {"apikey": "sb_secret_dummy-test-key"})

    def test_legacy_service_key_is_sent_as_api_key_and_bearer_jwt(self):
        key = "eyJdummy.legacy.test-signature"
        self.assertEqual(
            api_key_headers(key),
            {"apikey": key, "Authorization": "Bearer " + key},
        )


if __name__ == "__main__":
    unittest.main()
