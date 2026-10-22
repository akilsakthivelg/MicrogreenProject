import json
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from config import load_settings
from supabase_command_history import SupabaseCommandHistory


CONFIG = {
    "url": "https://dummy-project.supabase.co",
    "service_role_key": "dummy-server-key",
    "timeout_seconds": 5,
}


class FakeResponse:
    def __init__(self, payload=b""):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


class SupabaseCommandHistoryTests(unittest.TestCase):
    def test_save_posts_command_record_without_exposing_key_in_url(self):
        seen = []

        def fake_open(request, timeout):
            seen.append(request)
            return FakeResponse()

        repo = SupabaseCommandHistory(CONFIG, opener=fake_open)
        repo.save("pump", "ON", 5, "manual")
        self.assertEqual(seen[0].method, "POST")
        self.assertEqual(json.loads(seen[0].data), {
            "device": "pump", "action": "ON", "duration": 5, "source": "manual",
        })
        self.assertEqual(seen[0].get_header("Apikey"), CONFIG["service_role_key"])
        self.assertNotIn(CONFIG["service_role_key"], seen[0].full_url)

    def test_recent_returns_expected_fields_in_newest_first_order(self):
        rows = [{"id": 1, "timestamp": "2026-10-22T00:00:00+00:00", "device": "pump",
                 "action": "ON", "duration": 5, "source": "manual"}]
        seen = []

        def fake_open(request, timeout):
            seen.append(request)
            return FakeResponse(json.dumps(rows).encode())

        result = SupabaseCommandHistory(CONFIG, opener=fake_open).recent(10)
        query = parse_qs(urlparse(seen[0].full_url).query)
        self.assertEqual(result, rows)
        self.assertEqual(query["order"], ["timestamp.desc"])
        self.assertEqual(query["limit"], ["10"])

    def test_device_commands_can_use_supabase_history_but_stay_explicitly_gated(self):
        values = {
            "PUBLIC_DEPLOYMENT": "false",
            "AUTH_USERNAME": "test-admin",
            "AUTH_PASSWORD_HASH": "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$AAAAAAAAAAAAAAAAAAAAAA",
            "AUTH_ROLE": "admin",
            "CAMERA_STORAGE_BACKEND": "supabase",
            "SUPABASE_URL": CONFIG["url"],
            "SUPABASE_SERVICE_ROLE_KEY": CONFIG["service_role_key"],
            "ENABLE_MQTT_INGESTION": "true",
            "MQTT_HOST": "mqtt.invalid",
            "MQTT_PORT": "8883",
            "MQTT_USERNAME": "dummy-user",
            "MQTT_PASSWORD": "dummy-password",
            "ENABLE_SUPABASE_COMMAND_HISTORY": "true",
            "ENABLE_DEVICE_COMMANDS": "true",
        }
        settings = load_settings(values)
        self.assertTrue(settings["enable_supabase_command_history"])
        self.assertTrue(settings["enable_device_commands"])
        self.assertFalse(settings["enable_scheduler"])

    def test_migration_is_private_and_grants_only_service_role(self):
        sql = (Path(__file__).parent / "migrations" / "004_command_history_supabase.sql").read_text().lower()
        self.assertIn("device varchar(64) not null", sql)
        self.assertIn("action varchar(16) not null", sql)
        self.assertIn("duration integer", sql)
        self.assertIn("source varchar(32) not null", sql)
        self.assertIn("enable row level security", sql)
        self.assertIn("revoke all on public.command_history from anon, authenticated, public", sql)
        self.assertIn("grant select, insert on public.command_history to service_role", sql)


if __name__ == "__main__":
    unittest.main()
