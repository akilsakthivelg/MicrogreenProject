import argparse
import json
import ssl
import uuid

import paho.mqtt.client as mqtt

from config import get_mqtt_config, load_backend_env


TOPIC = "microgreen/box1/camera/commands"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Send a camera capture request.")
    parser.add_argument("action", choices=("capture",))
    args = parser.parse_args(argv)

    # Configuration is loaded only after an explicit action is requested.
    load_backend_env()
    mqtt_config = get_mqtt_config()

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="microgreen-camera-test",
    )
    client.username_pw_set(mqtt_config["username"], mqtt_config["password"])
    client.tls_set(cert_reqs=ssl.CERT_REQUIRED)

    try:
        client.connect(mqtt_config["host"], mqtt_config["port"], 60)
        print("MQTT connection succeeded.")
        client.loop_start()

        payload = {
            "action": "CAPTURE",
            "request_id": str(uuid.uuid4()),
        }
        result = client.publish(TOPIC, json.dumps(payload), qos=1)
        result.wait_for_publish(timeout=10)
        if not result.is_published():
            print("Camera capture request was not confirmed by MQTT.")
            return 1
        print("Capture command sent.")
    except Exception as exc:
        # Avoid printing exception details, which can contain connection data.
        print(f"Camera capture request failed ({type(exc).__name__}).")
        return 1
    finally:
        try:
            client.loop_stop()
            client.disconnect()
        except Exception:
            pass

    print("Disconnected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
