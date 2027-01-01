import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_insights import AIInsightService, SupabaseAIInsightRepository
from ai_scheduler import start_ai_scheduler, scheduler
from camera_capture import CaptureRegistry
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
    def __init__(self, result=None):
        if result is None:
            result = (
                '{"summary":"Advisory suggestion: check the readings.","recommendations":['
                '{"device":"fan","action":"ON","duration_seconds":12,"confidence":0.8,'
                '"rationale":"Dummy test proposal."}]}'
            )
        self.result = result
        self.finish_reason = "stop"
        self.kwargs = None
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create_completion)
        )

    def create_completion(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content=self.result), finish_reason=self.finish_reason
            )]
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

    def get(self, _insight_id):
        return self.saved[-1] if self.saved else None

    def claim_execution(self, **kwargs):
        self.claimed = kwargs
        return "dummy-execution-id"

    def finish_execution(self, execution_id, status):
        self.finished = (execution_id, status)


def make_client(result=None):
    return FakeClient(result)


class AIInsightTests(unittest.TestCase):
    def setUp(self):
        self.client = make_client()
        self.insights = FakeInsights()
        self.metadata = FakeMetadata()
        self.registry = CaptureRegistry(timeout_seconds=60)
        self.service = AIInsightService(
            {"api_key": "dummy-api-key", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
             "model": "gemini-test", "capture_timeout_seconds": 1, "camera_device_id": "dummy-camera"},
            FakeHistory(), self.metadata, FakeStorage(), self.insights,
            retrieve_fn=lambda _query, top_k: [{"source_file": "crop-notes.md", "text": "Example advice."}],
            client_factory=lambda **_kwargs: self.client,
            capture_registry=self.registry,
        )

    def test_sensor_analysis_uses_retrieved_sources_and_persists_advisory_result(self):
        result = self.service.analyze_sensors()
        self.assertEqual(result, "Advisory suggestion: check the readings.")
        self.assertEqual(self.insights.saved[0]["analysis_type"], "sensor")
        self.assertEqual(self.insights.saved[0]["sources"], ["crop-notes.md"])
        self.assertEqual(self.insights.saved[0]["recommendations"][0]["device"], "fan")
        self.assertIn("return one json object", self.client.kwargs["messages"][0]["content"].lower())
        self.assertEqual(self.client.kwargs["response_format"], {"type": "json_object"})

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
        self.assertEqual(self.registry.get(self.metadata.record["request_id"])["status"], "uploaded")
        self.assertEqual(self.insights.saved[0]["analysis_type"], "image")
        message = self.client.kwargs["messages"][1]["content"]
        self.assertEqual(message[1]["type"], "image_url")
        self.assertTrue(message[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_camera_failure_status_stops_image_wait_without_provider_call(self):
        self.service._wait_seconds = 0

        def send_capture(request_id):
            self.registry.handle_status({"request_id": request_id, "status": "failed"})

        self.service._capture_sender = send_capture
        with self.assertRaises(RuntimeError) as caught:
            self.service.analyze_fresh_image()
        self.assertEqual(caught.exception.stage, "camera_upload")
        self.assertEqual(self.insights.saved, [])
        self.assertEqual(self.client.kwargs, None)

    def test_model_recommendations_are_reduced_to_allowlisted_bounded_fields(self):
        raw = '{"summary":"Check canopy.","recommendations":[' \
              '{"device":"pump","action":"ON","duration_seconds":15,"confidence":0.7,"rationale":"Valid."},' \
              '{"device":"shell","action":"ON","duration_seconds":15,"confidence":0.9,"rationale":"Invalid device."},' \
              '{"device":"fan","action":"ON","duration_seconds":3601,"confidence":0.9,"rationale":"Too long."}]}'
        summary, accepted = self.service._parse_result(raw)
        self.assertEqual(summary, "Check canopy.")
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["device"], "pump")

    def test_invalid_model_json_remains_text_and_has_no_commands(self):
        summary, accepted = self.service._parse_result("not valid JSON")
        self.assertEqual(summary, "not valid JSON")
        self.assertEqual(accepted, [])

    def test_markdown_fenced_html_escaped_json_is_parsed(self):
        raw = "```json\n{\n&#x20; \"summary\": \"Static sensor readings; verify the probe.\",\n" \
              "&#x20; \"recommendations\": [{\"device\": \"fan\", \"action\": \"ON\", " \
              "\"duration_seconds\": 10, \"confidence\": 0.6, \"rationale\": \"Test proposal.\"}]\n}```"
        summary, accepted = self.service._parse_result(raw)
        self.assertEqual(summary, "Static sensor readings; verify the probe.")
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["device"], "fan")

    def test_truncated_fenced_json_is_rejected_instead_of_persisted_as_insight(self):
        self.client.result = '```json\n{"summary":"Observations: temperature at'
        with self.assertRaises(RuntimeError) as caught:
            self.service.analyze_sensors()
        self.assertEqual(caught.exception.stage, "output_validation")
        self.assertEqual(self.insights.saved, [])

    def test_provider_token_limit_response_is_not_persisted(self):
        self.client.finish_reason = "length"
        with self.assertRaises(RuntimeError) as caught:
            self.service.analyze_sensors()
        self.assertEqual(caught.exception.stage, "provider_response")
        self.assertEqual(caught.exception.cause_type, "truncated")
        self.assertEqual(self.insights.saved, [])

    def test_provider_failure_exposes_safe_stage_and_status_only(self):
        class ProviderFailure(Exception):
            status_code = 429

        def fail_request(**_kwargs):
            raise ProviderFailure("dummy-sensitive-provider-detail")

        self.client.chat.completions.create = fail_request
        with self.assertRaises(RuntimeError) as caught:
            self.service.analyze_sensors()
        self.assertEqual(caught.exception.stage, "provider")
        self.assertEqual(caught.exception.provider_status, 429)
        self.assertNotIn("dummy-sensitive-provider-detail", str(caught.exception))
        self.assertEqual(self.insights.saved, [])

    def test_primary_503_uses_configured_fallback_model(self):
        calls = []

        def complete(**kwargs):
            calls.append(kwargs["model"])
            if len(calls) == 1:
                failure = RuntimeError("dummy transient provider detail")
                failure.status_code = 503
                raise failure
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content='{"summary":"Fallback succeeded.","recommendations":[]}'),
                finish_reason="stop",
            )])

        self.client.chat.completions.create = complete
        self.service.config["fallback_model"] = "gemini-test-lite"
        self.assertEqual(self.service.analyze_sensors(), "Fallback succeeded.")
        self.assertEqual(calls, ["gemini-test", "gemini-test-lite"])

    def test_non_503_provider_failure_does_not_use_fallback(self):
        calls = []

        def fail_request(**kwargs):
            calls.append(kwargs["model"])
            failure = RuntimeError("dummy provider detail")
            failure.status_code = 429
            raise failure

        self.client.chat.completions.create = fail_request
        self.service.config["fallback_model"] = "gemini-test-lite"
        with self.assertRaises(RuntimeError) as caught:
            self.service.analyze_sensors()
        self.assertEqual(caught.exception.provider_status, 429)
        self.assertEqual(calls, ["gemini-test"])

    def test_provider_client_uses_bounded_retry_settings(self):
        created = {}

        def factory(**kwargs):
            created.update(kwargs)
            return self.client

        self.service._client_factory = factory
        self.service.analyze_sensors()
        self.assertEqual(created["timeout"], 30)
        self.assertEqual(created["max_retries"], 2)

    def test_rag_failure_reports_retrieval_stage_without_details(self):
        def fail_retrieval(_query, top_k):
            raise RuntimeError("dummy-private-retrieval-detail")

        self.service._retrieve_fn = fail_retrieval
        with self.assertRaises(RuntimeError) as caught:
            self.service.analyze_sensors()
        self.assertEqual(caught.exception.stage, "rag_retrieval")
        self.assertNotIn("dummy-private-retrieval-detail", str(caught.exception))

    def test_recommendation_execution_is_claimed_once(self):
        self.service.analyze_sensors()
        recommendation = self.service.recommendation("dummy-insight", 0)
        self.assertEqual(recommendation["device"], "fan")
        execution_id = self.service.claim_recommendation(
            "dummy-insight", 0, recommendation, "dummy-admin"
        )
        self.service.finish_recommendation(execution_id, "sent")
        self.assertEqual(self.insights.claimed["recommendation_index"], 0)
        self.assertEqual(self.insights.finished, ("dummy-execution-id", "sent"))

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

    def test_execution_claims_use_private_execution_table(self):
        import json
        seen = []

        def fake_open(request, timeout):
            seen.append(request)
            return FakeResponse(json.dumps([{"id": "dummy-execution-id"}]).encode())

        repository = SupabaseAIInsightRepository({
            "url": "https://dummy-project.supabase.co", "service_role_key": "dummy-key", "timeout_seconds": 5,
        }, opener=fake_open)
        execution_id = repository.claim_execution(
            insight_id="dummy-insight-id", recommendation_index=0,
            recommendation={"device": "pump", "action": "ON", "duration_seconds": 5},
            username="dummy-admin",
        )
        repository.finish_execution(execution_id, "sent")
        self.assertTrue(all("/rest/v1/ai_command_executions" in request.full_url for request in seen))
        self.assertEqual([request.method for request in seen], ["POST", "PATCH"])

    def test_duplicate_execution_claim_is_reported_without_retrying_publish(self):
        from urllib.error import HTTPError
        from ai_insights import AIRecommendationAlreadyHandled

        def duplicate_open(_request, timeout):
            raise HTTPError("https://dummy-project.supabase.co", 409, "Conflict", {}, None)

        repository = SupabaseAIInsightRepository({
            "url": "https://dummy-project.supabase.co", "service_role_key": "dummy-key", "timeout_seconds": 5,
        }, opener=duplicate_open)
        with self.assertRaises(AIRecommendationAlreadyHandled):
            repository.claim_execution(
                insight_id="dummy-insight-id", recommendation_index=0,
                recommendation={"device": "pump", "action": "ON", "duration_seconds": 5},
                username="dummy-admin",
            )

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

    def test_fallback_model_is_configurable_and_can_be_disabled(self):
        values = {
            "PUBLIC_DEPLOYMENT": "false", "AUTH_USERNAME": "test-user",
            "AUTH_PASSWORD_HASH": "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$AAAAAAAAAAAAAAAAAAAAAA",
            "AUTH_ROLE": "viewer", "CAMERA_STORAGE_BACKEND": "supabase",
            "ENABLE_AI_ANALYSIS": "true", "ENABLE_MQTT_INGESTION": "true",
            "ENABLE_SUPABASE_SENSOR_HISTORY": "true", "MODEL_API_KEY": "dummy-api-key",
            "MQTT_HOST": "dummy.mqtt.example", "MQTT_PORT": "8883",
            "MQTT_USERNAME": "dummy-user", "MQTT_PASSWORD": "dummy-password",
            "SUPABASE_URL": "https://dummy-project.supabase.co",
            "SUPABASE_SERVICE_ROLE_KEY": "dummy-service-role-key",
            "SUPABASE_STORAGE_BUCKET": "dummy-bucket",
        }
        settings = load_settings(dict(values, AI_FALLBACK_MODEL="gemini-test-lite"))
        self.assertEqual(settings["ai"]["fallback_model"], "gemini-test-lite")
        settings = load_settings(dict(values, AI_FALLBACK_MODEL=""))
        self.assertIsNone(settings["ai"]["fallback_model"])

    def test_ai_migration_keeps_insights_private(self):
        sql = (Path(__file__).parent / "migrations" / "005_ai_insights.sql").read_text().lower()
        self.assertIn("analysis_type text not null", sql)
        self.assertIn("result text not null", sql)
        self.assertIn("enable row level security", sql)
        self.assertIn("revoke all on public.ai_insights from anon, authenticated, public", sql)
        self.assertIn("grant select, insert on public.ai_insights to service_role", sql)

    def test_ai_command_approval_migration_is_private_and_one_time(self):
        sql = (Path(__file__).parent / "migrations" / "006_ai_command_approvals.sql").read_text().lower()
        self.assertIn("add column if not exists recommendations jsonb", sql)
        self.assertIn("unique (insight_id, recommendation_index)", sql)
        self.assertIn("enable row level security", sql)
        self.assertIn("revoke all on public.ai_command_executions from anon, authenticated, public", sql)
        self.assertIn("grant select, insert, update on public.ai_command_executions to service_role", sql)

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
