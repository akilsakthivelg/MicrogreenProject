import unittest

from config import get_mqtt_config, get_mysql_config, load_settings

TEST_HASH = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdHNhbHQ$AAAAAAAAAAAAAAAAAAAAAA"


def private_settings(**extra):
    values = {
        "PUBLIC_DEPLOYMENT": "false",
        "AUTH_USERNAME": "test-admin",
        "AUTH_PASSWORD_HASH": TEST_HASH,
        "AUTH_ROLE": "viewer",
        "CORS_ORIGINS": "https://dashboard.example.invalid",
        "CAMERA_STORAGE_BACKEND": "local",
    }
    values.update(extra)
    return values


class ConfigLoadingTests(unittest.TestCase):
    def test_safe_defaults_need_no_service_credentials(self):
        settings = load_settings(private_settings())
        self.assertFalse(settings["enable_database"])
        self.assertFalse(settings["enable_mqtt_ingestion"])
        self.assertFalse(settings["enable_scheduler"])
        self.assertFalse(settings["enable_device_commands"])
        self.assertFalse(settings["enable_ai_command_approvals"])
        self.assertEqual(settings["ai_command_max_duration_seconds"], 0)
        self.assertFalse(settings["public_deployment"])
        self.assertEqual(settings["cors_origins"], ["https://dashboard.example.invalid"])

    def test_public_mode_rejects_missing_or_weak_auth_configuration(self):
        with self.assertRaisesRegex(RuntimeError, "AUTH_USERNAME, AUTH_PASSWORD_HASH"):
            load_settings({"PUBLIC_DEPLOYMENT": "true", "CORS_ORIGINS": "https://dashboard.example.invalid"})
        with self.assertRaisesRegex(RuntimeError, "Argon2id") as caught:
            load_settings(private_settings(AUTH_PASSWORD_HASH="plaintext-test-password"))
        self.assertNotIn("plaintext-test-password", str(caught.exception))

    def test_public_auth_configuration_uses_secure_cookie_defaults(self):
        settings = load_settings(private_settings(
            PUBLIC_DEPLOYMENT="true",
            AUTH_ROLE="viewer",
        ))
        self.assertTrue(settings["public_deployment"])
        self.assertEqual(settings["auth_cookie_samesite"], "strict")
        with self.assertRaisesRegex(RuntimeError, "CORS_ORIGINS or provide RAILWAY_PUBLIC_DOMAIN or RENDER_EXTERNAL_HOSTNAME"):
            load_settings(private_settings(PUBLIC_DEPLOYMENT="true", CORS_ORIGINS=""))
        with self.assertRaisesRegex(RuntimeError, "ENABLE_SCHEDULER"):
            load_settings(private_settings(PUBLIC_DEPLOYMENT="true", ENABLE_SCHEDULER="true"))
        with self.assertRaisesRegex(RuntimeError, "secure range"):
            load_settings(private_settings(AUTH_PASSWORD_HASH=TEST_HASH.replace("m=65536,t=3", "m=8192,t=1")))
        with self.assertRaisesRegex(RuntimeError, "only with secure public cookies"):
            load_settings(private_settings(AUTH_COOKIE_SAMESITE="none"))

    def test_railway_public_domain_adds_exact_https_same_origin(self):
        settings = load_settings(private_settings(
            PUBLIC_DEPLOYMENT="true",
            CORS_ORIGINS="",
            RAILWAY_PUBLIC_DOMAIN="greenhouse.example.invalid",
        ))
        self.assertEqual(settings["cors_origins"], ["https://greenhouse.example.invalid"])

    def test_railway_public_domain_preserves_explicit_frontend_origins(self):
        settings = load_settings(private_settings(
            PUBLIC_DEPLOYMENT="true",
            CORS_ORIGINS="https://dashboard.example.invalid",
            RAILWAY_PUBLIC_DOMAIN="greenhouse.example.invalid",
        ))
        self.assertEqual(settings["cors_origins"], [
            "https://dashboard.example.invalid",
            "https://greenhouse.example.invalid",
        ])

    def test_railway_public_domain_rejects_url_syntax(self):
        for value in (
            "https://greenhouse.example.invalid",
            "greenhouse.example.invalid/path",
            "user@greenhouse.example.invalid",
        ):
            with self.subTest(value=value), self.assertRaisesRegex(RuntimeError, "RAILWAY_PUBLIC_DOMAIN"):
                load_settings(private_settings(PUBLIC_DEPLOYMENT="true", RAILWAY_PUBLIC_DOMAIN=value))

    def test_render_hostname_adds_https_origin_and_allows_web_only_public_mode(self):
        settings = load_settings(private_settings(
            PUBLIC_DEPLOYMENT="true",
            CORS_ORIGINS="",
            RENDER_EXTERNAL_HOSTNAME="greenhouse.onrender.com",
        ))
        self.assertEqual(settings["cors_origins"], ["https://greenhouse.onrender.com"])
        self.assertFalse(settings["enable_database"])
        self.assertFalse(settings["enable_mqtt_ingestion"])
        self.assertFalse(settings["enable_scheduler"])
        self.assertFalse(settings["enable_device_commands"])

    def test_render_hostname_does_not_duplicate_an_explicit_origin(self):
        settings = load_settings(private_settings(
            PUBLIC_DEPLOYMENT="true",
            CORS_ORIGINS="https://greenhouse.onrender.com",
            RENDER_EXTERNAL_HOSTNAME="greenhouse.onrender.com",
        ))
        self.assertEqual(settings["cors_origins"], ["https://greenhouse.onrender.com"])

    def test_render_hostname_rejects_scheme_port_path_query_fragment_and_credentials(self):
        malformed_values = (
            "https://greenhouse.onrender.com",
            "greenhouse.onrender.com:443",
            "greenhouse.onrender.com/path",
            "greenhouse.onrender.com?x=y",
            "greenhouse.onrender.com#fragment",
            "user@greenhouse.onrender.com",
            "bad host.onrender.com",
            "_bad.onrender.com",
            "-bad.onrender.com",
            "bad..onrender.com",
        )
        for value in malformed_values:
            with self.subTest(value=value), self.assertRaisesRegex(RuntimeError, "RENDER_EXTERNAL_HOSTNAME"):
                load_settings(private_settings(PUBLIC_DEPLOYMENT="true", RENDER_EXTERNAL_HOSTNAME=value))

    def test_enabled_mqtt_reports_missing_names_without_values(self):
        with self.assertRaisesRegex(RuntimeError, "MQTT_HOST, MQTT_PORT"):
            load_settings(private_settings(ENABLE_MQTT_INGESTION="true"))

    def test_service_configs_accept_dummy_values(self):
        mqtt_config = get_mqtt_config({
            "MQTT_HOST": "broker.example.invalid", "MQTT_PORT": "8883",
            "MQTT_USERNAME": "dummy-user", "MQTT_PASSWORD": "dummy-password",
        })
        mysql_config = get_mysql_config({
            "MYSQL_HOST": "db.example.invalid", "MYSQL_PORT": "3306",
            "MYSQL_DATABASE": "dummy-db", "MYSQL_USER": "dummy-user",
            "MYSQL_PASSWORD": "dummy-password",
        })
        self.assertEqual(mqtt_config["port"], 8883)
        self.assertEqual(mysql_config["port"], 3306)

    def test_commands_require_dependencies_and_admin_authorization(self):
        with self.assertRaisesRegex(RuntimeError, "ENABLE_DEVICE_COMMANDS requires"):
            load_settings(private_settings(ENABLE_DEVICE_COMMANDS="true"))
        with self.assertRaisesRegex(RuntimeError, "AUTH_ROLE=admin"):
            load_settings(private_settings(**{
                "ENABLE_DATABASE": "true",
                "MYSQL_HOST": "db.invalid", "MYSQL_PORT": "3306",
                "MYSQL_DATABASE": "db", "MYSQL_USER": "user", "MYSQL_PASSWORD": "dummy",
                "ENABLE_MQTT_INGESTION": "true", "MQTT_HOST": "mqtt.invalid",
                "MQTT_PORT": "8883", "MQTT_USERNAME": "user", "MQTT_PASSWORD": "dummy",
                "ENABLE_DEVICE_COMMANDS": "true",
            }))

    def test_ai_command_approvals_fail_closed_without_analysis_control_or_duration_cap(self):
        with self.assertRaisesRegex(RuntimeError, "requires ENABLE_AI_ANALYSIS"):
            load_settings(private_settings(ENABLE_AI_COMMAND_APPROVALS="true"))
        with self.assertRaisesRegex(RuntimeError, "requires ENABLE_DEVICE_COMMANDS"):
            load_settings(private_settings(
                ENABLE_AI_ANALYSIS="true",
                ENABLE_AI_COMMAND_APPROVALS="true",
                MODEL_API_KEY="dummy-test-key",
            ))
        with self.assertRaisesRegex(RuntimeError, "AI_COMMAND_MAX_DURATION_SECONDS"):
            load_settings(private_settings(
                ENABLE_AI_ANALYSIS="true",
                ENABLE_DEVICE_COMMANDS="true",
                ENABLE_AI_COMMAND_APPROVALS="true",
                AUTH_ROLE="admin",
            ))

    def test_cors_wildcard_and_invalid_upload_limit_are_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "CORS_ORIGINS"):
            load_settings(private_settings(CORS_ORIGINS="*"))
        with self.assertRaisesRegex(RuntimeError, "CAMERA_UPLOAD_MAX_BYTES"):
            load_settings(private_settings(CAMERA_UPLOAD_MAX_BYTES="0"))
        with self.assertRaisesRegex(RuntimeError, "CAMERA_UPLOAD_TOKEN"):
            load_settings(private_settings(CAMERA_UPLOAD_TOKEN="too-short"))
        settings = load_settings(private_settings())
        self.assertIsNone(settings["camera_upload_token"])
        self.assertEqual(settings["camera_upload_max_attempts"], 30)

    def test_s3_configuration_uses_dummy_values_and_requires_private_tls_endpoint(self):
        settings = load_settings(private_settings(
            CAMERA_STORAGE_BACKEND="s3",
            S3_ENDPOINT_URL="https://objects.example.invalid",
            S3_BUCKET="dummy-private-bucket",
            S3_REGION="test-region-1",
            S3_ACCESS_KEY_ID="dummy-access-key",
            S3_SECRET_ACCESS_KEY="dummy-secret-key",
        ))
        self.assertEqual(settings["camera_storage_backend"], "s3")
        self.assertEqual(settings["s3"]["bucket"], "dummy-private-bucket")
        with self.assertRaisesRegex(RuntimeError, "must use HTTPS"):
            load_settings(private_settings(
                PUBLIC_DEPLOYMENT="true", CAMERA_STORAGE_BACKEND="s3", S3_ENDPOINT_URL="http://objects.example.invalid",
                S3_BUCKET="dummy-bucket", S3_REGION="test-region-1",
            ))

    def test_supabase_configuration_requires_key_without_showing_values(self):
        with self.assertRaisesRegex(RuntimeError, "SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY") as caught:
            load_settings(private_settings(CAMERA_STORAGE_BACKEND="supabase"))
        self.assertNotIn("dummy", str(caught.exception))

    def test_supabase_configuration_uses_private_bucket_default(self):
        settings = load_settings(private_settings(
            CAMERA_STORAGE_BACKEND="supabase",
            SUPABASE_URL="https://example-project.supabase.co",
            SUPABASE_SERVICE_ROLE_KEY="dummy-service-role-key",
        ))
        self.assertEqual(settings["supabase"]["bucket"], "microgreen-images")
        self.assertEqual(settings["supabase"]["url"], "https://example-project.supabase.co")

    def test_supabase_configuration_rejects_non_https_and_invalid_project_url(self):
        for invalid_url in ("http://example-project.supabase.co", "https://supabase.co/path"):
            with self.subTest(url=invalid_url), self.assertRaisesRegex(RuntimeError, "SUPABASE_URL"):
                load_settings(private_settings(
                    CAMERA_STORAGE_BACKEND="supabase",
                    SUPABASE_URL=invalid_url,
                    SUPABASE_SERVICE_ROLE_KEY="dummy-service-role-key",
                ))

    def test_existing_r2_adapter_configuration_remains_supported(self):
        settings = load_settings(private_settings(
            CAMERA_STORAGE_BACKEND="r2",
            R2_ACCOUNT_ID="a" * 32,
            R2_ACCESS_KEY_ID="dummy-access-key",
            R2_SECRET_ACCESS_KEY="dummy-secret-key",
            R2_BUCKET_NAME="dummy-bucket",
        ))
        self.assertEqual(settings["r2"]["region"], "auto")
        self.assertEqual(settings["r2"]["endpoint_url"], f"https://{'a' * 32}.r2.cloudflarestorage.com")

    def test_camera_storage_backend_must_be_explicit(self):
        with self.assertRaisesRegex(RuntimeError, "CAMERA_STORAGE_BACKEND explicitly"):
            load_settings(private_settings(CAMERA_STORAGE_BACKEND=""))


if __name__ == "__main__":
    unittest.main()
