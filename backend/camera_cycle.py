import uuid

from mqtt_client import send_camera_capture


async def run_camera_cycle():
    request_id = str(uuid.uuid4())
    send_camera_capture(request_id)
    print("Camera capture requested:", request_id)
    return request_id
