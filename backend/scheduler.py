from apscheduler.schedulers.background import BackgroundScheduler
from datetime import datetime
import uuid

from mqtt_client import send_command, send_camera_capture
from config import load_backend_env, load_settings


scheduler = BackgroundScheduler()


def camera_capture_cycle():
    print()
    print("======================================")
    print("AUTOMATIC CAMERA CYCLE STARTED")
    print("Time:", datetime.now())
    print("======================================")

    request_id = str(uuid.uuid4())

    # 1. Turn grow light ON for maximum 15 seconds
    print("Turning grow light ON...")

    send_command(
        device="grow_light",
        action="ON",
        duration=15
    )

    # 2. Give the light time to reach stable brightness
    import time
    time.sleep(3)

    # 3. Ask ESP32-CAM to capture
    print("Sending camera capture command...")

    send_camera_capture(request_id)

    print("Camera capture command sent.")
    print("Request ID:", request_id)


def start_scheduler():

    load_backend_env()
    if not load_settings()["enable_scheduler"]:
        print("Camera scheduler is disabled.")
        return
    if scheduler.running:
        return

    # TEST MODE:
    # Run every 8 hours.
    scheduler.add_job(
        camera_capture_cycle,
        "interval",
        # hours=8,
        minutes=1,
        id="camera_capture_job",
        replace_existing=True
    )

    scheduler.start()

    print("======================================")
    print("CAMERA SCHEDULER STARTED")
    print("Interval: 8 hours")
    print("Interval: 1 minute (TEST MODE)")
    print("======================================")


def stop_scheduler():

    if scheduler.running:
        scheduler.shutdown()

        print("Camera scheduler stopped.")
