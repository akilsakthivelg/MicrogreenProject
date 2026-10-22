import json
import unittest
from unittest.mock import patch

import mqtt_client
from camera_capture import capture_registry


REQUEST_ID = "123e4567-e89b-42d3-a456-426614174000"


class FakePublishResult:
    rc = mqtt_client.mqtt.MQTT_ERR_SUCCESS

    def __init__(self):
        self.wait_timeout = None

    def wait_for_publish(self, timeout=None):
        self.wait_timeout = timeout

    def is_published(self):
        return True


class FakeMqttClient:
    def __init__(self):
        self.published = []
        self.result = FakePublishResult()

    def publish(self, topic, payload, qos):
        self.published.append((topic, json.loads(payload), qos))
        return self.result


class CameraMqttTests(unittest.TestCase):
    def test_camera_capture_uses_existing_topic_and_command_protocol(self):
        fake_client = FakeMqttClient()
        with patch.object(mqtt_client, "client", fake_client), patch.object(
            mqtt_client, "load_backend_env"
        ), patch.object(mqtt_client, "load_settings", return_value={"enable_mqtt_ingestion": True}):
            result = mqtt_client.send_camera_capture(REQUEST_ID)
        self.assertEqual(result, REQUEST_ID)
        self.assertEqual(fake_client.published, [(
            "microgreen/box1/camera/commands",
            {"action": "CAPTURE", "request_id": REQUEST_ID},
            1,
        )])
        self.assertEqual(fake_client.result.wait_timeout, 10)

    def test_camera_capture_refuses_when_mqtt_ingestion_is_disabled(self):
        fake_client = FakeMqttClient()
        with patch.object(mqtt_client, "client", fake_client), patch.object(
            mqtt_client, "load_backend_env"
        ), patch.object(mqtt_client, "load_settings", return_value={"enable_mqtt_ingestion": False}):
            with self.assertRaisesRegex(RuntimeError, "requires MQTT ingestion"):
                mqtt_client.send_camera_capture(REQUEST_ID)
        self.assertEqual(fake_client.published, [])

    def test_camera_status_topic_is_subscribed_when_mqtt_connects(self):
        fake_client = FakeMqttClient()
        subscribed = []
        fake_client.subscribe = subscribed.append
        with patch("builtins.print"):
            mqtt_client.on_connect(fake_client, None, None, 0, None)
        self.assertIn("microgreen/box1/camera/status", subscribed)

    def test_camera_status_message_updates_only_correlated_request(self):
        request = capture_registry.create()

        class Message:
            topic = "microgreen/box1/camera/status"
            payload = json.dumps({
                "request_id": request["request_id"],
                "status": "capturing",
            }).encode()

        with patch.object(mqtt_client, "load_settings", return_value={"enable_database": False}):
            mqtt_client.on_message(None, None, Message())
        self.assertEqual(capture_registry.get(request["request_id"])["status"], "capturing")


if __name__ == "__main__":
    unittest.main()
