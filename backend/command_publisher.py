"""Explicit command CLI; importing this module never connects or publishes."""

import argparse

from config import load_backend_env, load_settings
from mqtt_client import send_command, start_mqtt, stop_mqtt


def main():
    load_backend_env()
    settings = load_settings()
    if not settings["enable_device_commands"]:
        raise SystemExit("Device commands are disabled; set ENABLE_DEVICE_COMMANDS=true to enable them.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("device", choices=("fan", "ventilation_fan", "peltier", "pump", "humidifier", "grow_light"))
    parser.add_argument("action", choices=("ON", "OFF"))
    parser.add_argument("--duration", type=int)
    args = parser.parse_args()
    if args.duration is not None and args.duration <= 0:
        raise SystemExit("--duration must be greater than zero.")
    start_mqtt()
    try:
        send_command(args.device, args.action, args.duration)
    finally:
        stop_mqtt()


if __name__ == "__main__":
    main()
