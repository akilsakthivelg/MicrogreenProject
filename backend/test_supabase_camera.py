import json
import unittest
from datetime import datetime, timezone
from urllib.parse import urlparse

from camera_metadata import SupabaseCaptureRepository
from camera_storage import SupabaseCameraStorage


CONFIG = {
    "url": "https://dummy-project.supabase.co",
    "service_role_key": "dummy-service-role-key",
    "bucket": "microgreen-images",
    "prefix": "camera",
    "timeout_seconds": 5,
}
REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"


class FakeResponse:
    def __init__(self, payload=b""):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


class SupabaseCameraTests(unittest.TestCase):
    def test_private_storage_uses_unique_date_path_and_authenticated_download(self):
        calls = []

        def fake_open(request, timeout):
            calls.append((request, timeout))
            return FakeResponse()

        storage = SupabaseCameraStorage(CONFIG, opener=fake_open)
        saved = storage.save(
            "capture-123.jpg", b"\xff\xd8\xff\x00\xff\xd9", REQUEST_ID,
            datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc),
        )
        self.assertEqual(saved.object_path, "camera/2026/01/02/capture-123.jpg")
        self.assertEqual(calls[0][0].method, "POST")
        self.assertIn("/storage/v1/object/microgreen-images/", calls[0][0].full_url)
        self.assertEqual(calls[0][0].get_header("X-upsert"), "false")
        self.assertNotIn(CONFIG["service_role_key"], calls[0][0].full_url)
        self.assertEqual(storage.read_path(saved.object_path), b"")
        self.assertIn("/object/authenticated/microgreen-images/", calls[1][0].full_url)
        self.assertEqual(calls[0][1], CONFIG["timeout_seconds"])

    def test_storage_rejects_arbitrary_paths_without_request(self):
        calls = []
        storage = SupabaseCameraStorage(CONFIG, opener=lambda *args, **kwargs: calls.append(args))
        for path in ("../outside.jpg", "/absolute.jpg", "camera\\escape.jpg", "camera/no.txt"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                storage.read_path(path)
        self.assertEqual(calls, [])

    def test_storage_errors_are_sanitized(self):
        from urllib.error import URLError

        storage = SupabaseCameraStorage(CONFIG, opener=lambda *_args, **_kwargs: (_ for _ in ()).throw(URLError("hidden detail")))
        with self.assertRaisesRegex(RuntimeError, "unavailable") as caught:
            storage.save("capture.jpg", b"jpeg")
        self.assertNotIn("hidden detail", str(caught.exception))

    def test_metadata_api_keeps_key_in_headers_and_uses_ordered_query(self):
        seen = []

        def fake_open(request, timeout):
            seen.append(request)
            return FakeResponse(json.dumps([{
                "capture_id": REQUEST_ID,
                "request_id": REQUEST_ID,
                "captured_at": "2026-01-01T00:00:00+00:00",
                "object_path": "camera/2026/01/01/image.jpg",
                "filename": "image.jpg",
                "camera_id": "esp32-cam-1",
                "upload_status": "uploaded",
            }]).encode())

        repository = SupabaseCaptureRepository(CONFIG, opener=fake_open)
        rows = repository.list_recent(12)
        self.assertEqual(rows[0]["request_id"], REQUEST_ID)
        parsed = urlparse(seen[0].full_url)
        self.assertIn("order=captured_at", parsed.query)
        self.assertNotIn(CONFIG["service_role_key"], seen[0].full_url)
        self.assertEqual(seen[0].get_header("Apikey"), CONFIG["service_role_key"])

    def test_correlated_upload_updates_requested_capture_record(self):
        seen = []
        existing = {"capture_id": REQUEST_ID, "request_id": REQUEST_ID}

        def fake_open(request, timeout):
            seen.append(request)
            payload = [existing]
            return FakeResponse(json.dumps(payload).encode())

        repository = SupabaseCaptureRepository(CONFIG, opener=fake_open)
        updated = repository.record_uploaded({
            "capture_id": "123e4567-e89b-42d3-a456-426614174001",
            "request_id": REQUEST_ID,
            "captured_at": "2026-01-01T00:00:00+00:00",
            "object_path": "camera/2026/01/01/image.jpg",
            "filename": "image.jpg",
            "camera_id": "esp32-cam-1",
            "upload_status": "uploaded",
        })
        self.assertEqual([request.method for request in seen], ["GET", "PATCH"])
        self.assertEqual(json.loads(seen[1].data)["capture_id"], REQUEST_ID)
        self.assertEqual(updated["request_id"], REQUEST_ID)

    def test_uploaded_metadata_contains_utc_time_and_optional_readings(self):
        from camera_metadata import capture_metadata

        record = capture_metadata(
            capture_id=REQUEST_ID,
            request_id=REQUEST_ID,
            object_path="camera/2026/01/01/image.jpg",
            camera_id="esp32-cam-1",
            captured_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            temperature=21.5,
        )
        self.assertEqual(record["captured_at"], "2026-01-01T00:00:00+00:00")
        self.assertEqual(record["upload_status"], "uploaded")
        self.assertEqual(record["temperature"], 21.5)
        self.assertIsNone(record["humidity"])

    def test_capture_metadata_migration_is_private_and_has_required_fields(self):
        from pathlib import Path

        sql = (Path(__file__).parent / "migrations" / "002_camera_captures.sql").read_text(encoding="utf-8").lower()
        for required in (
            "capture_id uuid primary key", "request_id uuid unique", "captured_at timestamptz",
            "object_path text unique", "camera_id text not null", "upload_status text not null",
            "temperature double precision", "humidity double precision", "moisture double precision",
            "enable row level security", "revoke all on public.camera_captures from anon, authenticated, public",
        ):
            with self.subTest(required=required):
                self.assertIn(required, sql)


if __name__ == "__main__":
    unittest.main()
