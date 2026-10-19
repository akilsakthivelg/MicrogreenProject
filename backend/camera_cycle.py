import asyncio
import uuid

from mqtt_client import send_command


async def run_camera_cycle():

    request_id = str(uuid.uuid4())

    print("Starting camera cycle:", request_id)

    # 1. Turn grow light ON for maximum 15 seconds
    send_command(
        "grow_light",
        "ON",
        duration=15
    )

    # 2. Give the light time to stabilize
    await asyncio.sleep(3)

    # 3. Tell camera to capture
    # We will add this function to mqtt_client.py
    send_camera_capture(request_id)

    print("Camera capture requested:", request_id)