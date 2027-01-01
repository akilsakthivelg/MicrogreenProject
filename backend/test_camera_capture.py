import unittest

from camera_capture import CaptureInProgress, CaptureRegistry, normalize_request_id


REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"


class CameraCaptureTests(unittest.TestCase):
    def test_request_progresses_to_uploaded_only_after_upload_confirmation(self):
        registry = CaptureRegistry(timeout_seconds=60)
        created = registry.create()
        request_id = created["request_id"]
        self.assertEqual(created["status"], "requested")
        registry.handle_status({"request_id": request_id, "status": "capturing"})
        self.assertEqual(registry.get(request_id)["status"], "capturing")
        registry.mark_uploaded(request_id)
        self.assertEqual(registry.get(request_id)["status"], "uploaded")

    def test_device_failure_is_recorded_without_using_device_diagnostic_text(self):
        registry = CaptureRegistry(timeout_seconds=60)
        request = registry.create()
        registry.handle_status({
            "request_id": request["request_id"],
            "status": "failed",
            "error": "untrusted diagnostic text",
        })
        failed = registry.get(request["request_id"])
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"], "Camera capture failed")

    def test_timeout_changes_pending_request_to_failed(self):
        registry = CaptureRegistry(timeout_seconds=0)
        request = registry.create()
        failed = registry.get(request["request_id"])
        self.assertEqual(failed["status"], "failed")
        self.assertIn("timed out", failed["error"])
        registry.mark_uploaded(request["request_id"])
        self.assertEqual(registry.get(request["request_id"])["status"], "uploaded")

    def test_only_one_unexpired_capture_can_be_pending(self):
        registry = CaptureRegistry(timeout_seconds=60)
        first = registry.create()
        with self.assertRaises(CaptureInProgress) as caught:
            registry.create()
        self.assertEqual(caught.exception.capture["request_id"], first["request_id"])
        registry.mark_failed(first["request_id"])
        second = registry.create()
        self.assertNotEqual(second["request_id"], first["request_id"])

    def test_timed_out_capture_does_not_block_a_new_request(self):
        registry = CaptureRegistry(timeout_seconds=0)
        first = registry.create()
        second = registry.create()
        self.assertEqual(registry.get(first["request_id"])["status"], "failed")
        self.assertEqual(second["status"], "requested")

    def test_request_ids_must_be_uuid_values(self):
        self.assertEqual(normalize_request_id(REQUEST_ID), REQUEST_ID)
        with self.assertRaisesRegex(ValueError, "Invalid camera request ID"):
            normalize_request_id("../not-a-request-id")
        registry = CaptureRegistry()
        with self.assertRaisesRegex(ValueError, "Invalid camera request ID"):
            registry.get("invalid")


if __name__ == "__main__":
    unittest.main()
