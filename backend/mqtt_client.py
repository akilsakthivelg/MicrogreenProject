"""MQTT lifecycle and message handlers. No connection occurs on import."""

import json
import ssl
import uuid

import paho.mqtt.client as mqtt

from config import load_backend_env, load_settings
from state_manager import update_sensors, update_status
from database import save_sensor_data, save_device_status


TOPIC_COMMANDS = "microgreen/box1/commands"
TOPIC_SENSORS = "microgreen/box1/sensors"
TOPIC_STATUS = "microgreen/box1/status"
TOPIC_EVENTS = "microgreen/box1/events"
CAMERA_COMMAND_TOPIC = "microgreen/box1/camera/commands"
client = None


def on_connect(client_instance, userdata, flags, reason_code, properties):
    if reason_code == 0:
        client_instance.subscribe(TOPIC_SENSORS)
        client_instance.subscribe(TOPIC_STATUS)
        client_instance.subscribe(TOPIC_EVENTS)
        print("Connected to HiveMQ and subscribed to telemetry topics.")
    else:
        print("MQTT connection failed; broker returned a non-success result.")


def on_message(client_instance, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode())
        settings = load_settings()
        if msg.topic == TOPIC_SENSORS:
            update_sensors(payload)
            if settings["enable_database"]:
                save_sensor_data(payload.get("temperature"), payload.get("humidity"), payload.get("moisture"))
        elif msg.topic == TOPIC_STATUS:
            update_status(payload)
            if settings["enable_database"]:
                save_device_status(
                    online=payload.get("online", False),
                    fan=payload.get("fan", False),
                    ventilation_fan=payload.get("ventilation_fan", False),
                    peltier=payload.get("peltier", False),
                    pump=payload.get("pump", False),
                    humidifier=payload.get("humidifier", False),
                    grow_light=payload.get("grow_light", False),
                )
    except (json.JSONDecodeError, UnicodeDecodeError):
        print("Invalid MQTT JSON payload received.")


def start_mqtt():
    global client
    load_backend_env()
    settings = load_settings()
    if not settings["enable_mqtt_ingestion"]:
        print("MQTT ingestion is disabled.")
        return
    if client is not None:
        return
    mqtt_config = settings["mqtt"]
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id="microgreen-python-backend",
    )
    client.username_pw_set(mqtt_config["username"], mqtt_config["password"])
    client.tls_set(cert_reqs=ssl.CERT_REQUIRED)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(mqtt_config["host"], mqtt_config["port"], 60)
    client.loop_start()


def stop_mqtt():
    global client
    if client is None:
        return
    client.loop_stop()
    client.disconnect()
    client = None


def _publish(topic, payload):
    if client is None:
        raise RuntimeError("MQTT client is not connected.")
    result = client.publish(topic, json.dumps(payload), qos=1)
    result.wait_for_publish()


def send_command(device, action, duration=None):
    load_backend_env()
    if not load_settings()["enable_device_commands"]:
        raise RuntimeError("Device commands are disabled.")
    command = {"device": device, "action": action}
    if duration is not None:
        command["duration"] = duration
    _publish(TOPIC_COMMANDS, command)
    return command


def send_camera_capture(request_id=None):
    if request_id is None:
        request_id = str(uuid.uuid4())
    _publish(CAMERA_COMMAND_TOPIC, {"action": "CAPTURE", "request_id": request_id})
    return request_id
