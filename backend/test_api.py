import os
import unittest
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

# Tests use dummy settings and never load the developer's backend/.env.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["PUBLIC_DEPLOYMENT"] = "false"
os.environ["AUTH_USERNAME"] = "dashboard-admin"
os.environ["AUTH_PASSWORD_HASH"] = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$AAAAAAAAAAAAAAAAAAAAAA"
os.environ["AUTH_ROLE"] = "viewer"
os.environ["ENABLE_DATABASE"] = "false"
os.environ["ENABLE_MQTT_INGESTION"] = "false"
os.environ["ENABLE_SCHEDULER"] = "false"
os.environ["ENABLE_DEVICE_COMMANDS"] = "false"
os.environ["CAMERA_UPLOAD_MAX_BYTES"] = "32"
CAMERA_TOKEN = "A" * 43  # Test-only placeholder; never a deployment credential.
os.environ["CAMERA_UPLOAD_TOKEN"] = CAMERA_TOKEN
os.environ["CAMERA_STORAGE_BACKEND"] = "local"
os.environ["CAMERA_CAPTURE_TIMEOUT_SECONDS"] = "30"
os.environ["CORS_ORIGINS"] = "https://dashboard.example.invalid"

from fastapi.testclient import TestClient

from auth import LoginThrottle
from camera_auth import CameraUploadAuthenticator
from camera_metadata import MemoryCaptureRepository
from camera_storage import LocalCameraStorage, StoredImage
from config import load_settings
from main import app
from scheduler import scheduler as camera_scheduler, start_scheduler as scheduler_start


ORIGIN = "https://dashboard.example.invalid"
TEST_REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"


class MemoryCameraStorage:
    def __init__(self, images=None):
        self.images = list(images or [])
        self.data = {}

    def save(self, filename, data, request_id=None, captured_at=None):
        image = StoredImage(filename, datetime.now(timezone.utc), request_id)
        self.images.append(image)
        self.data[filename] = data
        return image

    def list_images(self, limit=None):
        images = sorted(self.images, key=lambda image: image.modified_at, reverse=True)
        return images[:limit] if limit is not None else images

    def read(self, filename):
        return self.data[filename]


@contextmanager
def test_client(test_mode=True, base_url="https://api.example.invalid"):
    previous_mode = app.state.test_mode
    old_throttle = app.state.auth_manager.throttle
    old_camera_auth = app.state.camera_upload_auth
    old_camera_metadata = app.state.camera_metadata
    app.state.test_mode = test_mode
    app.state.auth_manager.throttle = LoginThrottle(
        app.state.settings["auth_max_login_attempts"],
        app.state.settings["auth_login_window_seconds"],
    )
    app.state.camera_upload_auth = CameraUploadAuthenticator(
        CAMERA_TOKEN,
        app.state.settings["camera_upload_max_attempts"],
        app.state.settings["camera_upload_rate_window_seconds"],
    )
    app.state.camera_metadata = MemoryCaptureRepository()
    try:
        with TestClient(app, base_url=base_url) as client:
            yield client
    finally:
        app.state.test_mode = previous_mode
        app.state.auth_manager.throttle = old_throttle
        app.state.camera_upload_auth = old_camera_auth
        app.state.camera_metadata = old_camera_metadata


def fetch_csrf(client):
    response = client.get("/auth/csrf", headers={"Origin": ORIGIN})
    return response.json()["csrf_token"]


def submit_login(client, password="correct-dummy-password", username="dashboard-admin"):
    csrf = fetch_csrf(client)
    return client.post(
        "/auth/login",
        json={"username": username, "password": password},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )


def allow_dummy_password(manager):
    return patch.object(
        manager,
        "verify_credentials",
        side_effect=lambda username, password: username == "dashboard-admin" and password == "correct-dummy-password",
    )


class AuthenticationApiTests(unittest.TestCase):
    def test_public_dashboard_shell_and_assets_keep_api_data_protected(self):
        with test_client() as client:
            page = client.get("/")
            stylesheet = client.get("/style.css")
            script = client.get("/app.js")
            protected = client.get("/sensors")

        self.assertEqual(page.status_code, 200)
        self.assertIn("text/html", page.headers["content-type"])
        self.assertIn('id="loginPanel"', page.text)
        self.assertEqual(stylesheet.status_code, 200)
        self.assertIn("text/css", stylesheet.headers["content-type"])
        self.assertEqual(script.status_code, 200)
        self.assertIn("javascript", script.headers["content-type"])
        self.assertEqual(protected.status_code, 401)

    def test_health_is_minimal_and_all_data_routes_require_authentication(self):
        with test_client() as client:
            self.assertEqual(client.get("/health").json(), {"status": "ok"})
            for path in (
                "/sensors", "/status", "/history/sensors", "/history/devices",
                "/history/commands", "/camera/latest", "/camera/history",
                "/camera/images/missing.jpg", "/auth/session", "/docs",
                f"/camera/captures/{TEST_REQUEST_ID}",
            ):
                with self.subTest(path=path):
                    self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.post("/commands", json={"device": "pump", "action": "ON"}).status_code, 401)
            self.assertEqual(client.post("/camera/upload", files={"file": ("a.jpg", b"x", "image/jpeg")}).status_code, 401)
            token_headers = {"X-Camera-Upload-Token": CAMERA_TOKEN}
            self.assertEqual(client.get("/sensors", headers=token_headers).status_code, 401)
            self.assertEqual(client.get("/camera/latest", headers=token_headers).status_code, 401)
            self.assertEqual(client.post("/commands", json={"device": "pump", "action": "ON"}, headers=token_headers).status_code, 401)

    def test_camera_upload_authentication_is_separate_from_dashboard_session(self):
        with test_client() as client:
            missing = client.post("/camera/upload", files={"file": ("a.jpg", b"x", "image/jpeg")})
            invalid = client.post(
                "/camera/upload", files={"file": ("a.jpg", b"x", "image/jpeg")},
                headers={"X-Camera-Upload-Token": "wrong-camera-token"},
            )
            valid_but_invalid_jpeg = client.post(
                "/camera/upload", files={"file": ("a.jpg", b"not-jpeg", "image/jpeg")},
                headers={"X-Camera-Upload-Token": CAMERA_TOKEN},
            )
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(valid_but_invalid_jpeg.status_code, 400)

    def test_valid_camera_credential_uploads_without_dashboard_session(self):
        jpeg = b"\xff\xd8\xff\x00\xff\xd9"
        with patch.object(app.state.camera_storage, "save") as save, test_client() as client:
            response = client.post(
                "/camera/upload", files={"file": ("camera.jpg", jpeg, "image/jpeg")},
                headers={"X-Camera-Upload-Token": CAMERA_TOKEN},
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        save.assert_called_once()

    def test_camera_upload_correlates_request_id_and_gallery_metadata(self):
        jpeg = b"\xff\xd8\xff\x00\xff\xd9"
        previous_storage = app.state.camera_storage
        app.state.camera_storage = MemoryCameraStorage()
        try:
            with allow_dummy_password(app.state.auth_manager), test_client() as client:
                response = client.post(
                    "/camera/upload",
                    data={"request_id": TEST_REQUEST_ID},
                    files={"file": ("camera.jpg", jpeg, "image/jpeg")},
                    headers={"X-Camera-Upload-Token": CAMERA_TOKEN},
                )
                self.assertEqual(submit_login(client).status_code, 200)
                history = client.get("/camera/history")
                status = client.get(f"/camera/captures/{TEST_REQUEST_ID}")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["request_id"], TEST_REQUEST_ID)
            self.assertEqual(history.status_code, 200)
            self.assertEqual(history.json()["images"][0]["request_id"], TEST_REQUEST_ID)
            self.assertIn("captured_at", history.json()["images"][0])
            for private_setting in ("R2_BUCKET_NAME", "R2_ENDPOINT_URL", "R2_ACCESS_KEY_ID"):
                self.assertNotIn(private_setting, str(history.json()))
            self.assertEqual(status.json()["status"], "uploaded")
        finally:
            app.state.camera_storage = previous_storage

    def test_camera_upload_rejects_invalid_request_id_before_storage(self):
        with patch.object(app.state.camera_storage, "save") as save, test_client() as client:
            response = client.post(
                "/camera/upload",
                data={"request_id": "../invalid"},
                files={"file": ("camera.jpg", b"\xff\xd8\xff\x00\xff\xd9", "image/jpeg")},
                headers={"X-Camera-Upload-Token": CAMERA_TOKEN},
            )
        self.assertEqual(response.status_code, 400)
        save.assert_not_called()

    def test_camera_gallery_returns_newest_first_and_honors_limit(self):
        older = StoredImage("older.jpg", datetime(2025, 1, 1, tzinfo=timezone.utc))
        newer = StoredImage("newer.jpg", datetime(2025, 1, 2, tzinfo=timezone.utc))
        previous_storage = app.state.camera_storage
        app.state.camera_storage = MemoryCameraStorage([older, newer])
        try:
            with allow_dummy_password(app.state.auth_manager), test_client() as client:
                self.assertEqual(submit_login(client).status_code, 200)
                response = client.get("/camera/history?limit=1")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["count"], 1)
            self.assertEqual(response.json()["images"][0]["filename"], "newer.jpg")
        finally:
            app.state.camera_storage = previous_storage

    def test_camera_storage_failure_does_not_report_success_or_internal_details(self):
        class FailingStorage:
            def save(self, filename, data, request_id=None, captured_at=None):
                raise RuntimeError("dummy storage failure")

        previous_storage = app.state.camera_storage
        app.state.camera_storage = FailingStorage()
        try:
            with test_client() as client:
                response = client.post(
                    "/camera/upload",
                    files={"file": ("camera.jpg", b"\xff\xd8\xff\x00\xff\xd9", "image/jpeg")},
                    headers={"X-Camera-Upload-Token": CAMERA_TOKEN},
                )
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json(), {"detail": "Camera storage is unavailable"})
            self.assertNotIn("dummy storage failure", response.text)
        finally:
            app.state.camera_storage = previous_storage

    def test_metadata_failure_does_not_claim_success_or_delete_uploaded_object(self):
        previous_storage = app.state.camera_storage
        previous_metadata = app.state.camera_metadata
        storage = MemoryCameraStorage()

        class FailingMetadata:
            def record_uploaded(self, record):
                raise RuntimeError("dummy metadata failure")

        app.state.camera_storage = storage
        try:
            with test_client() as client:
                app.state.camera_metadata = FailingMetadata()
                response = client.post(
                    "/camera/upload",
                    files={"file": ("camera.jpg", b"\xff\xd8\xff\x00\xff\xd9", "image/jpeg")},
                    headers={"X-Camera-Upload-Token": CAMERA_TOKEN},
                )
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("success", response.json())
            self.assertEqual(len(storage.data), 1)  # Kept for later reconciliation; never silently deleted.
            self.assertNotIn("dummy metadata failure", response.text)
        finally:
            app.state.camera_storage = previous_storage
            app.state.camera_metadata = previous_metadata

    def test_camera_upload_fails_closed_when_credential_is_unconfigured(self):
        previous_auth = app.state.camera_upload_auth
        app.state.camera_upload_auth = CameraUploadAuthenticator(
            None,
            app.state.settings["camera_upload_max_attempts"],
            app.state.settings["camera_upload_rate_window_seconds"],
        )
        try:
            with test_client() as client:
                app.state.camera_upload_auth = CameraUploadAuthenticator(
                    None,
                    app.state.settings["camera_upload_max_attempts"],
                    app.state.settings["camera_upload_rate_window_seconds"],
                )
                response = client.post(
                    "/camera/upload", files={"file": ("a.jpg", b"x", "image/jpeg")},
                    headers={"X-Camera-Upload-Token": CAMERA_TOKEN},
                )
            self.assertEqual(response.status_code, 503)
            self.assertNotIn(CAMERA_TOKEN, response.text)
        finally:
            app.state.camera_upload_auth = previous_auth

    def test_camera_upload_attempts_are_rate_limited(self):
        with test_client() as client:
            app.state.camera_upload_auth = CameraUploadAuthenticator(CAMERA_TOKEN, 1, 60)
            headers = {"X-Camera-Upload-Token": "invalid-camera-token"}
            first = client.post("/camera/upload", files={"file": ("a.jpg", b"x", "image/jpeg")}, headers=headers)
            second = client.post("/camera/upload", files={"file": ("a.jpg", b"x", "image/jpeg")}, headers=headers)
        self.assertEqual(first.status_code, 401)
        self.assertEqual(second.status_code, 429)

    def test_invalid_credentials_are_generic_and_do_not_create_session(self):
        manager = app.state.auth_manager
        with self.assertLogs("main", level="WARNING") as logs:
            with allow_dummy_password(manager), test_client() as client:
                response = submit_login(client, password="wrong-dummy-password")
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json(), {"detail": "Invalid username or password"})
                self.assertIsNone(client.cookies.get("microgreen_session"))
                self.assertEqual(client.get("/auth/session").status_code, 401)
        self.assertTrue(any("stage=credential_verification" in entry for entry in logs.output))
        self.assertNotIn("wrong-dummy-password", "\n".join(logs.output))

    def test_csrf_and_origin_are_required_for_login(self):
        manager = app.state.auth_manager
        with patch.object(manager, "verify_credentials") as verify:
            with self.assertLogs("main", level="WARNING") as logs, test_client() as client:
                missing_csrf = client.post(
                    "/auth/login", json={"username": "dashboard-admin", "password": "dummy"},
                    headers={"Origin": ORIGIN},
                )
                csrf = fetch_csrf(client)
                invalid_csrf = client.post(
                    "/auth/login", json={"username": "dashboard-admin", "password": "dummy"},
                    headers={"Origin": ORIGIN, "X-CSRF-Token": "incorrect-dummy-csrf"},
                )
                csrf = fetch_csrf(client)
                bad_origin = client.post(
                    "/auth/login", json={"username": "dashboard-admin", "password": "dummy"},
                    headers={"Origin": "https://attacker.example.invalid", "X-CSRF-Token": csrf},
                )
            self.assertEqual(missing_csrf.status_code, 403)
            self.assertEqual(invalid_csrf.status_code, 403)
            self.assertEqual(bad_origin.status_code, 403)
            self.assertEqual(missing_csrf.json()["detail"], "CSRF validation failed")
            self.assertEqual(invalid_csrf.json()["detail"], "CSRF validation failed")
            self.assertEqual(bad_origin.json()["detail"], "Request origin is not allowed")
            verify.assert_not_called()
        entries = "\n".join(logs.output)
        self.assertIn("stage=csrf_check", entries)
        self.assertIn("stage=origin_check", entries)
        self.assertNotIn("incorrect-dummy-csrf", entries)

    def test_railway_same_origin_login_is_allowed_but_untrusted_origin_is_rejected(self):
        previous_settings = app.state.settings
        railway_domain = "greenhouse.example.invalid"
        railway_origin = f"https://{railway_domain}"
        test_settings = dict(os.environ)
        test_settings.update({
            "PUBLIC_DEPLOYMENT": "true",
            "CORS_ORIGINS": "",
            "RAILWAY_PUBLIC_DOMAIN": railway_domain,
        })
        app.state.settings = load_settings(test_settings)
        try:
            with allow_dummy_password(app.state.auth_manager), test_client(base_url=railway_origin) as client:
                csrf_response = client.get("/auth/csrf", headers={"Origin": railway_origin})
                self.assertEqual(csrf_response.status_code, 200)
                csrf = csrf_response.json()["csrf_token"]
                accepted = client.post(
                    "/auth/login",
                    json={"username": "dashboard-admin", "password": "correct-dummy-password"},
                    headers={"Origin": railway_origin, "X-CSRF-Token": csrf},
                )
                self.assertEqual(accepted.status_code, 200)

                # A valid authenticated session must not make a different Origin trusted.
                csrf = client.get("/auth/session").json()["csrf_token"]
                rejected = client.post(
                    "/auth/logout",
                    headers={
                        "Origin": "https://attacker.example.invalid",
                        "X-CSRF-Token": csrf,
                    },
                )
                self.assertEqual(rejected.status_code, 403)
                self.assertEqual(rejected.json()["detail"], "Request origin is not allowed")
                self.assertEqual(client.get("/auth/session").status_code, 200)
        finally:
            app.state.settings = previous_settings

    def test_manual_capture_is_authenticated_and_pending_until_upload(self):
        previous_storage = app.state.camera_storage
        app.state.camera_storage = MemoryCameraStorage()
        try:
            with allow_dummy_password(app.state.auth_manager), patch("main.send_camera_capture") as publish, test_client(test_mode=False) as client:
                # Enable the branch only after TestClient startup; the publisher is mocked.
                with patch.dict(app.state.settings, {"enable_mqtt_ingestion": True}):
                    self.assertEqual(submit_login(client).status_code, 200)
                    csrf = client.get("/auth/session").json()["csrf_token"]
                    response = client.post(
                        "/camera/capture", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}
                    )
                    self.assertEqual(response.status_code, 202)
                    capture = response.json()
                    request_id = capture["request_id"]
                    self.assertEqual(capture["status"], "requested")
                    self.assertIn("waiting", capture["message"])
                    publish.assert_called_once_with(request_id)
                    self.assertEqual(client.get(f"/camera/captures/{request_id}").json()["status"], "requested")

                    upload = client.post(
                        "/camera/upload",
                        data={"request_id": request_id},
                        files={"file": ("camera.jpg", b"\xff\xd8\xff\x00\xff\xd9", "image/jpeg")},
                        headers={"X-Camera-Upload-Token": CAMERA_TOKEN},
                    )
                    self.assertEqual(upload.status_code, 200, upload.text)
                    confirmed = client.get(f"/camera/captures/{request_id}")
                    self.assertEqual(confirmed.status_code, 200)
                    self.assertEqual(confirmed.json()["status"], "uploaded")
                retrieved = client.get(f"/camera/images/{upload.json()['filename']}")
                self.assertEqual(retrieved.status_code, 200)
                self.assertEqual(retrieved.content, b"\xff\xd8\xff\x00\xff\xd9")
        finally:
            app.state.camera_storage = previous_storage

    def test_manual_capture_is_disabled_without_mqtt(self):
        manager = app.state.auth_manager
        with allow_dummy_password(manager), test_client(test_mode=False) as client:
            self.assertEqual(submit_login(client).status_code, 200)
            csrf = client.get("/auth/session").json()["csrf_token"]
            with patch("main.send_camera_capture") as publish:
                response = client.post(
                    "/camera/capture", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}
                )
        self.assertEqual(response.status_code, 503)
        publish.assert_not_called()

    def test_manual_capture_publish_failure_is_reported_without_success(self):
        manager = app.state.auth_manager
        with allow_dummy_password(manager), test_client(test_mode=False) as client:
            self.assertEqual(submit_login(client).status_code, 200)
            csrf = client.get("/auth/session").json()["csrf_token"]
            with patch.dict(app.state.settings, {"enable_mqtt_ingestion": True}), patch(
                "main.send_camera_capture", side_effect=RuntimeError("dummy failure")
            ), patch("main.capture_registry.create", return_value={
                "request_id": TEST_REQUEST_ID,
                "status": "requested",
                "created_at": "2026-01-01T00:00:00+00:00",
                "updated_at": "2026-01-01T00:00:00+00:00",
                "error": None,
            }) as create, patch("main.capture_registry.mark_failed") as mark_failed:
                response = client.post(
                    "/camera/capture", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf}
                )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("success", response.json())
        mark_failed.assert_called_once_with(TEST_REQUEST_ID, "Camera request could not be sent")

    def test_malformed_login_content_type_is_422_not_authentication_403(self):
        with self.assertLogs("main", level="WARNING") as logs, test_client() as client:
            csrf = fetch_csrf(client)
            response = client.post(
                "/auth/login",
                content='{"username":"dashboard-admin","password":"dummy"}',
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "Content-Type": "text/plain"},
            )
        self.assertEqual(response.status_code, 422)
        self.assertTrue(any("stage=request_validation" in entry for entry in logs.output))

    def test_login_rotates_session_id_session_works_and_logout_revokes_it(self):
        manager = app.state.auth_manager
        with self.assertLogs("main", level="INFO") as logs:
            with allow_dummy_password(manager), test_client() as client:
                client.cookies.set("microgreen_session", "fixed-attacker-chosen-value", domain="api.example.invalid", path="/")
                response = submit_login(client)
                self.assertEqual(response.status_code, 200)
                session_id = client.cookies.get("microgreen_session")
                self.assertNotEqual(session_id, "fixed-attacker-chosen-value")
                self.assertTrue(response.json()["authenticated"])
                self.assertFalse(response.json()["can_control"])

                session_response = client.get("/auth/session")
                self.assertEqual(session_response.status_code, 200)
                self.assertEqual(client.get("/sensors").status_code, 200)

                csrf = session_response.json()["csrf_token"]
                no_csrf = client.post("/auth/logout", headers={"Origin": ORIGIN})
                self.assertEqual(no_csrf.status_code, 403)
                logout = client.post("/auth/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": csrf})
                self.assertEqual(logout.status_code, 200)
                self.assertEqual(client.get("/auth/session").status_code, 401)
        self.assertTrue(any("auth_login_succeeded stage=session_created" in entry for entry in logs.output))
        self.assertNotIn("correct-dummy-password", "\n".join(logs.output))

    def test_public_session_cookies_are_secure_httponly_and_strict(self):
        manager = app.state.auth_manager
        public_mode = app.state.settings["public_deployment"]
        app.state.settings["public_deployment"] = True
        try:
            with allow_dummy_password(manager), test_client(base_url="https://api.example.invalid") as client:
                response = submit_login(client)
                self.assertEqual(response.status_code, 200)
                cookie_headers = response.headers.get_list("set-cookie")
                session_cookie = next(value for value in cookie_headers if value.startswith("microgreen_session="))
                self.assertIn("httponly", session_cookie.lower())
                self.assertIn("secure", session_cookie.lower())
                self.assertIn("samesite=strict", session_cookie.lower())
                self.assertIn("max-age=28800", session_cookie.lower())
        finally:
            app.state.settings["public_deployment"] = public_mode

    def test_authenticated_user_still_cannot_control_devices_when_disabled(self):
        manager = app.state.auth_manager
        previous_role = manager.role
        manager.role = "admin"
        try:
            with allow_dummy_password(manager), test_client(test_mode=False) as client:
                self.assertEqual(submit_login(client).status_code, 200)
                csrf = client.get("/auth/session").json()["csrf_token"]
                self.assertFalse(client.get("/auth/session").json()["can_control"])
                with patch("main.send_command") as publish, patch("main.save_command") as save:
                    response = client.post(
                        "/commands", json={"device": "pump", "action": "ON"},
                        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
                    )
                self.assertEqual(response.status_code, 503)
                publish.assert_not_called()
                save.assert_not_called()
        finally:
            manager.role = previous_role

    def test_viewer_role_is_separate_from_device_control_flag(self):
        manager = app.state.auth_manager
        with allow_dummy_password(manager), test_client(test_mode=False) as client:
            self.assertEqual(submit_login(client).status_code, 200)
            csrf = client.get("/auth/session").json()["csrf_token"]
            with patch.dict(app.state.settings, {"enable_device_commands": True}), patch("main.send_command") as publish:
                response = client.post(
                    "/commands", json={"device": "pump", "action": "ON"},
                    headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
                )
            self.assertEqual(response.status_code, 403)
            publish.assert_not_called()

    def test_ai_recommendation_requires_explicit_gate_and_admin_approval(self):
        manager = app.state.auth_manager
        previous_role = manager.role
        previous_service = app.state.ai_service
        manager.role = "admin"

        class FakeAIService:
            def __init__(self, recommendation):
                self.recommendation_value = recommendation
                self.claimed = None
                self.finished = None

            def recommendation(self, _insight_id, _index):
                return self.recommendation_value

            def claim_recommendation(self, *args):
                self.claimed = args
                return "dummy-execution-id"

            def finish_recommendation(self, execution_id, status):
                self.finished = (execution_id, status)

        try:
            with allow_dummy_password(manager), test_client(test_mode=False) as client:
                self.assertEqual(submit_login(client).status_code, 200)
                csrf = client.get("/auth/session").json()["csrf_token"]
                path = f"/ai/insights/{TEST_REQUEST_ID}/recommendations/0/approve"
                headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
                with patch.dict(app.state.settings, {
                    "enable_device_commands": True,
                    "enable_ai_command_approvals": False,
                    "ai_command_max_duration_seconds": 30,
                }), patch("main.send_command") as publish:
                    response = client.post(path, headers=headers)
                self.assertEqual(response.status_code, 503)
                publish.assert_not_called()

                fake_service = FakeAIService({
                    "device": "pump", "action": "ON", "duration_seconds": 8,
                    "confidence": 0.9, "rationale": "Dummy test recommendation.",
                })
                app.state.ai_service = fake_service
                with patch.dict(app.state.settings, {
                    "enable_device_commands": True,
                    "enable_ai_command_approvals": True,
                    "ai_command_max_duration_seconds": 30,
                }), patch("main.send_command", return_value={"device": "pump", "action": "ON", "duration": 8}) as publish, patch(
                    "main._record_command_history"
                ) as history:
                    response = client.post(path, headers=headers)
                self.assertEqual(response.status_code, 200)
                publish.assert_called_once_with("pump", "ON", 8)
                history.assert_called_once()
                self.assertEqual(history.call_args.args[1:], ("pump", "ON", 8, "ai_approved"))
                self.assertEqual(fake_service.finished, ("dummy-execution-id", "sent"))

                fake_service.recommendation_value["duration_seconds"] = 31
                with patch.dict(app.state.settings, {
                    "enable_device_commands": True,
                    "enable_ai_command_approvals": True,
                    "ai_command_max_duration_seconds": 30,
                }), patch("main.send_command") as publish:
                    response = client.post(path, headers=headers)
                self.assertEqual(response.status_code, 422)
                publish.assert_not_called()
        finally:
            manager.role = previous_role
            app.state.ai_service = previous_service

    def test_admin_can_run_manual_ai_analysis_with_scheduler_left_off(self):
        manager = app.state.auth_manager
        previous_role = manager.role
        previous_service = app.state.ai_service

        class FakeAIService:
            def __init__(self):
                self.calls = []

            def analyze_sensors(self):
                self.calls.append("sensor")
                return "Dummy sensor analysis."

            def analyze_fresh_image(self):
                self.calls.append("image")
                return "Dummy image analysis."

        service = FakeAIService()
        manager.role = "admin"
        app.state.ai_service = service
        try:
            with allow_dummy_password(manager), test_client(test_mode=False) as client:
                self.assertEqual(submit_login(client).status_code, 200)
                csrf = client.get("/auth/session").json()["csrf_token"]
                headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
                with patch.dict(app.state.settings, {
                    "enable_ai_analysis": True,
                    "enable_ai_scheduler": False,
                }):
                    sensor = client.post("/ai/analyze/sensor", headers=headers)
                    image = client.post("/ai/analyze/image", headers=headers)
                self.assertEqual(sensor.status_code, 200)
                self.assertEqual(image.status_code, 200)
                self.assertEqual(service.calls, ["sensor", "image"])
        finally:
            manager.role = previous_role
            app.state.ai_service = previous_service

    def test_login_brute_force_limit(self):
        manager = app.state.auth_manager
        with patch.object(manager, "verify_credentials", return_value=False) as verify, test_client() as client:
            for _ in range(app.state.settings["auth_max_login_attempts"]):
                self.assertEqual(submit_login(client, password="wrong").status_code, 401)
            blocked = submit_login(client, password="wrong")
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(verify.call_count, app.state.settings["auth_max_login_attempts"])

    def test_login_throttle_cannot_be_bypassed_by_changing_username(self):
        manager = app.state.auth_manager
        with patch.object(manager, "verify_credentials", return_value=False) as verify, test_client() as client:
            for attempt in range(app.state.settings["auth_max_login_attempts"]):
                self.assertEqual(submit_login(client, password="wrong", username=f"guess-{attempt}").status_code, 401)
            self.assertEqual(submit_login(client, password="wrong", username="another-guess").status_code, 429)
            self.assertEqual(verify.call_count, app.state.settings["auth_max_login_attempts"])

    def test_authenticated_history_uses_mocked_database_helpers_only(self):
        manager = app.state.auth_manager
        with allow_dummy_password(manager), test_client() as client:
            self.assertEqual(submit_login(client).status_code, 200)
            with (
                patch.dict(app.state.settings, {"enable_database": True}),
                patch("main.get_sensor_history", return_value=[]) as sensor_history,
                patch("main.get_device_history", return_value=[]) as device_history,
                patch("main.get_command_history", return_value=[]) as command_history,
            ):
                self.assertEqual(client.get("/history/sensors").json(), [])
                self.assertEqual(client.get("/history/devices").json(), [])
                self.assertEqual(client.get("/history/commands").json(), [])
            sensor_history.assert_called_once_with(100)
            device_history.assert_called_once_with(100)
            command_history.assert_called_once_with(100)

    def test_authenticated_camera_upload_validation_does_not_write_files(self):
        manager = app.state.auth_manager
        previous_storage = app.state.camera_storage
        test_dir = Path(__file__).resolve().parent / "uploads" / ".auth-upload-test-storage"
        self.assertFalse(test_dir.exists())
        app.state.camera_storage = LocalCameraStorage(test_dir)
        try:
            with allow_dummy_password(manager), test_client() as client:
                self.assertEqual(submit_login(client).status_code, 200)
                csrf = client.get("/auth/session").json()["csrf_token"]
                headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf, "X-Camera-Upload-Token": CAMERA_TOKEN}
                invalid = client.post("/camera/upload", files={"file": ("bad.jpg", b"not-jpeg", "image/jpeg")}, headers=headers)
                oversized = client.post("/camera/upload", files={"file": ("large.jpg", b"\xff\xd8\xff" + b"x" * 32 + b"\xff\xd9", "image/jpeg")}, headers=headers)
            self.assertEqual(invalid.status_code, 400)
            self.assertEqual(oversized.status_code, 413)
            self.assertFalse(test_dir.exists())
        finally:
            app.state.camera_storage = previous_storage

    def test_scheduler_remains_disabled(self):
        self.assertFalse(camera_scheduler.running)
        with patch.object(camera_scheduler, "add_job") as add_job, patch.object(camera_scheduler, "start") as start_call:
            scheduler_start()
        add_job.assert_not_called()
        start_call.assert_not_called()
        self.assertFalse(camera_scheduler.running)


if __name__ == "__main__":
    unittest.main()
