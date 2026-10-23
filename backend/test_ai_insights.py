import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_insights import AIInsightService, SupabaseAIInsightRepository
from ai_scheduler import start_ai_scheduler, scheduler
from config import load_settings


class FakeResponse:
    def __init__(self, payload=b""):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


class FakeClient:
    def __init__(self, result="Advisory suggestion: check the readings."):
        self.result = result
        self.kwargs = None
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create_completion)
        )

    def create_completion(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.result))]
        )


class FakeHistory:
    def recent(self, limit):
        return [{"timestamp": "2026-10-23T00:00:00+00:00", "temperature": 22.0,
                 "humidity": 55.0, "moisture": 42.0}][:limit]


class FakeMetadata:
    def __init__(self):
        self.record = None

    def create_requested(self, record):
        self.record = dict(record)

    def update_status(self, capture_id, status):
        self.record["upload_status"] = status

    def get_by_request_id(self, request_id):
        return self.record


class FakeStorage:
    def read_path(self, _path):
        return b"\xff\xd8\xff\xd9"


class FakeInsights:
    def __init__(self):
        self.saved = []

    def save(self, **record):
        self.saved.append(record)

    def recent(self, limit):
        return self.saved[-limit:]


def make_client(result="Advisory suggestion: check the readings."):
    return FakeClient(result)


class AIInsightTests(unittest.TestCase):
    def setUp(self):
        self.client = make_client()
        self.insights = FakeInsights()
        self.metadata = FakeMetadata()
        self.service = AIInsightService(
            {"api_key": "dummy-api-key", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
             "model": "gemini-test", "capture_timeout_seconds": 1, "camera_device_id": "dummy-camera"},
            FakeHistory(), self.metadata, FakeStorage(), self.insights,
            retrieve_fn=lambda _query, top_k: [{"source_file": "crop-notes.md", "text": "Example advice."}],
            client_factory=lambda **_kwargs: self.client,
        )

    def test_sensor_analysis_uses_retrieved_sources_and_persists_advisory_result(self):
        result = self.service.analyze_sensors()
        self.assertEqual(result, "Advisory suggestion: check the readings.")
        self.assertEqual(self.insights.saved[0]["analysis_type"], "sensor")
        self.assertEqual(self.insights.saved[0]["sources"], ["crop-notes.md"])
        self.assertIn("never issue", self.client.kwargs["messages"][0]["content"].lower())

    def test_image_capture_analysis_uses_mqtt_camera_only_and_embeds_jpeg(self):
        def send_capture(request_id):
            self.metadata.record.update({
                "request_id": request_id, "upload_status": "uploaded",
                "capture_id": "capture-dummy", "object_path": "camera/dummy.jpg",
                "filename": "dummy.jpg", "captured_at": "2026-10-23T00:00:00+00:00",
            })

        self.service._capture_sender = send_capture
        self.service.analyze_fresh_image()
        self.assertEqual(self.metadata.record["camera_id"], "dummy-camera")
        self.assertEqual(self.insights.saved[0]["analysis_type"], "image")
        message = self.client.kwargs["messages"][1]["content"]
        self.assertEqual(message[1]["type"], "image_url")
        self.assertTrue(message[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_supabase_repository_keeps_key_in_headers_and_reads_recent_results(self):
        import json
        from urllib.parse import parse_qs, urlparse

        seen = []

        def fake_open(request, timeout):
            seen.append(request)
            return FakeResponse(json.dumps([{"analysis_type": "sensor"}]).encode())

        repository = SupabaseAIInsightRepository({
            "url": "https://dummy-project.supabase.co", "service_role_key": "dummy-key", "timeout_seconds": 5,
        }, opener=fake_open)
        rows = repository.recent(10)
        query = parse_qs(urlparse(seen[0].full_url).query)
        self.assertEqual(rows, [{"analysis_type": "sensor"}])
        self.assertEqual(query["order"], ["created_at.desc"])
        self.assertEqual(seen[0].get_header("Apikey"), "dummy-key")
        self.assertNotIn("dummy-key", seen[0].full_url)

    def test_ai_flags_fail_closed_and_require_model_key(self):
        base = {
            "PUBLIC_DEPLOYMENT": "false", "AUTH_USERNAME": "test-user",
            "AUTH_PASSWORD_HASH": "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$AAAAAAAAAAAAAAAAAAAAAA",
            "AUTH_ROLE": "viewer", "CAMERA_STORAGE_BACKEND": "local",
        }
        settings = load_settings(base)
        self.assertFalse(settings["enable_ai_analysis"])
        self.assertFalse(settings["enable_ai_scheduler"])
        with self.assertRaisesRegex(RuntimeError, "MODEL_API_KEY"):
            load_settings(dict(base, ENABLE_AI_ANALYSIS="true"))

    def test_ai_migration_keeps_insights_private(self):
        sql = (Path(__file__).parent / "migrations" / "005_ai_insights.sql").read_text().lower()
        self.assertIn("analysis_type text not null", sql)
        self.assertIn("result text not null", sql)
        self.assertIn("enable row level security", sql)
        self.assertIn("revoke all on public.ai_insights from anon, authenticated, public", sql)
        self.assertIn("grant select, insert on public.ai_insights to service_role", sql)

    def test_ai_scheduler_is_distinct_opt_in_and_uses_requested_intervals(self):
        with patch.object(scheduler, "add_job") as add_job, patch.object(scheduler, "start") as start:
            start_ai_scheduler(self.service, {"enable_ai_scheduler": False})
            add_job.assert_not_called()
            start.assert_not_called()
            start_ai_scheduler(self.service, {"enable_ai_scheduler": True})
        self.assertEqual(add_job.call_count, 2)
        intervals = [call.kwargs["hours"] for call in add_job.call_args_list]
        self.assertEqual(intervals, [3, 8])
        start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
