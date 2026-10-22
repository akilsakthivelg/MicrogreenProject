import json
import unittest
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from config import load_settings
from sensor_history import SupabaseSensorHistory


class FakeResponse:
    def __init__(self, payload=b""):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


SUPABASE = {
    "url": "https://dummy-project.supabase.co",
    "service_role_key": "dummy-server-key",
    "bucket": "private-images",
    "timeout_seconds": 5,
}


class SupabaseSensorHistoryTests(unittest.TestCase):
    def test_save_posts_only_reading_fields_with_server_auth_header(self):
        seen = []

        def fake_open(request, timeout):
            seen.append((request, timeout))
            return FakeResponse()

        repo = SupabaseSensorHistory(SUPABASE, opener=fake_open)
        repo.save(22.1, 55.0, 41.2)
        request, timeout = seen[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(json.loads(request.data), {
            "temperature": 22.1, "humidity": 55.0, "moisture": 41.2,
        })
        self.assertEqual(request.get_header("Apikey"), SUPABASE["service_role_key"])
        self.assertEqual(timeout, 5)
        self.assertNotIn(SUPABASE["service_role_key"], request.full_url)

    def test_recent_requests_descending_rows_and_limit(self):
        expected = [{"id": 3, "timestamp": "2026-10-22T12:00:00+00:00", "temperature": 22.1,
                     "humidity": 55.0, "moisture": 41.2}]
        seen = []

        def fake_open(request, timeout):
            seen.append(request)
            return FakeResponse(json.dumps(expected).encode())

        rows = SupabaseSensorHistory(SUPABASE, opener=fake_open).recent(10)
        query = parse_qs(urlparse(seen[0].full_url).query)
        self.assertEqual(rows, expected)
        self.assertEqual(query["limit"], ["10"])
        self.assertEqual(query["order"], ["timestamp.desc"])

    def test_safe_config_switch_requires_supabase_and_mqtt(self):
        base = {
            "PUBLIC_DEPLOYMENT": "false",
            "AUTH_USERNAME": "test-user",
            "AUTH_PASSWORD_HASH": "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$AAAAAAAAAAAAAAAAAAAAAA",
            "AUTH_ROLE": "viewer",
            "CAMERA_STORAGE_BACKEND": "supabase",
            "ENABLE_SUPABASE_SENSOR_HISTORY": "true",
            "SUPABASE_URL": SUPABASE["url"],
            "SUPABASE_SERVICE_ROLE_KEY": SUPABASE["service_role_key"],
        }
        with self.assertRaisesRegex(RuntimeError, "ENABLE_MQTT_INGESTION"):
            load_settings(base)
        mqtt_enabled = dict(base, ENABLE_MQTT_INGESTION="true", MQTT_HOST="mqtt.invalid",
                            MQTT_PORT="8883", MQTT_USERNAME="dummy", MQTT_PASSWORD="dummy")
        self.assertTrue(load_settings(mqtt_enabled)["enable_supabase_sensor_history"])

    def test_migration_keeps_table_private_and_service_role_only(self):
        sql = (Path(__file__).parent / "migrations" / "003_sensor_history_supabase.sql").read_text().lower()
        self.assertIn("timestamp timestamptz not null default now()", sql)
        self.assertIn("temperature double precision", sql)
        self.assertIn("on public.sensor_history (timestamp desc)", sql)
        self.assertIn("enable row level security", sql)
        self.assertIn("grant select, insert on public.sensor_history to service_role", sql)
        self.assertIn("revoke all on public.sensor_history from anon, authenticated, public", sql)


if __name__ == "__main__":
    unittest.main()
