from datetime import datetime, timezone
from pathlib import Path
import hashlib
import logging
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile as StarletteUploadFile

from auth import AuthDependencyUnavailable, AuthManager
from camera_auth import CameraUploadAuthenticator
from config import load_backend_env, load_settings
from camera_storage import create_camera_storage
from database import (
    get_command_history,
    get_device_history,
    get_sensor_history,
    save_command,
)
from mqtt_client import send_command, start_mqtt, stop_mqtt
from scheduler import start_scheduler, stop_scheduler
from state_manager import get_sensors, get_status


load_backend_env()
SETTINGS = load_settings()
logger = logging.getLogger(__name__)


class CommandRequest(BaseModel):
    device: str
    action: str
    duration: int | None = None


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


app = FastAPI(
    title="Microgreen Cultivation System",
    description="Backend API for the IoT-based intelligent microgreen cultivation system",
    version="1.0.0",
    docs_url=None if SETTINGS["public_deployment"] else "/docs",
    redoc_url=None if SETTINGS["public_deployment"] else "/redoc",
    openapi_url=None if SETTINGS["public_deployment"] else "/openapi.json",
)
app.state.settings = SETTINGS
app.state.test_mode = False
app.state.camera_storage = create_camera_storage(SETTINGS)
app.state.camera_upload_auth = CameraUploadAuthenticator(
    token=SETTINGS["camera_upload_token"],
    max_attempts=SETTINGS["camera_upload_max_attempts"],
    window_seconds=SETTINGS["camera_upload_rate_window_seconds"],
)
app.state.auth_manager = AuthManager(
    username=SETTINGS["auth_username"],
    password_hash=SETTINGS["auth_password_hash"],
    role=SETTINGS["auth_role"],
    session_ttl_seconds=SETTINGS["auth_session_ttl_seconds"],
    max_login_attempts=SETTINGS["auth_max_login_attempts"],
    login_window_seconds=SETTINGS["auth_login_window_seconds"],
)
SESSION_COOKIE = "microgreen_session"
CSRF_COOKIE = "microgreen_csrf"
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
PUBLIC_FRONTEND_PATHS = {"/", "/style.css", "/app.js"}

@app.middleware("http")
async def authentication_middleware(request: Request, call_next):
    manager = request.app.state.auth_manager
    settings = request.app.state.settings
    path = request.url.path
    session_token = request.cookies.get(SESSION_COOKIE)
    session = manager.authenticate(session_token)
    request.state.auth_session = session
    request.state.session_token = session_token

    camera_upload = request.method == "POST" and path == "/camera/upload"
    if request.method == "OPTIONS" or path == "/health":
        response = await call_next(request)
    elif request.method in {"GET", "HEAD"} and path in PUBLIC_FRONTEND_PATHS:
        response = await call_next(request)
    elif not camera_upload and path not in {"/auth/csrf", "/auth/login", "/auth/session"} and session is None:
        response = JSONResponse(status_code=401, content={"detail": "Authentication required"})
        return _harden_response(response, settings)
    else:
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not camera_upload:
            origin = request.headers.get("origin", "")
            if not origin or origin not in settings["cors_origins"]:
                if path == "/auth/login":
                    logger.warning("auth_login_rejected stage=origin_check")
                response = JSONResponse(status_code=403, content={"detail": "Request origin is not allowed"})
                return _harden_response(response, settings)
            cookie_token = request.cookies.get(CSRF_COOKIE)
            header_token = request.headers.get("x-csrf-token")
            if path == "/auth/login":
                valid_csrf = manager.consume_preauth_csrf(cookie_token, header_token)
            else:
                valid_csrf = session is not None and manager.csrf_is_valid(session, cookie_token, header_token)
            if not valid_csrf:
                if path == "/auth/login":
                    logger.warning("auth_login_rejected stage=csrf_check")
                response = JSONResponse(status_code=403, content={"detail": "CSRF validation failed"})
                return _harden_response(response, settings)
        response = await call_next(request)

    if path == "/auth/login" and response.status_code == 422:
        logger.warning("auth_login_rejected stage=request_validation")

    if session is not None or path.startswith("/auth/"):
        response.headers["Cache-Control"] = "no-store"
    return _harden_response(response, settings)


def _harden_response(response, settings: dict):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if settings["public_deployment"]:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# CORS wraps authentication so browser clients can read safe 401/403 responses.
app.add_middleware(
    CORSMiddleware,
    allow_origins=SETTINGS["cors_origins"],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-CSRF-Token", "X-Camera-Upload-Token"],
)


def _set_csrf_cookie(response: JSONResponse, token: str, settings: dict) -> None:
    response.set_cookie(
        CSRF_COOKIE,
        token,
        max_age=settings["auth_session_ttl_seconds"],
        httponly=True,
        secure=settings["public_deployment"],
        samesite=settings["auth_cookie_samesite"],
        path="/",
    )


@app.get("/auth/csrf")
def get_csrf_token(request: Request):
    manager = request.app.state.auth_manager
    settings = request.app.state.settings
    if request.state.auth_session is not None:
        token = request.state.auth_session.csrf_token
    else:
        token = manager.issue_preauth_csrf()
    response = JSONResponse({"csrf_token": token})
    _set_csrf_cookie(response, token, settings)
    return response


@app.post("/auth/login")
def login(credentials: LoginRequest, request: Request):
    manager = request.app.state.auth_manager
    settings = request.app.state.settings
    remote = request.client.host if request.client else "unknown"
    # This dashboard has one configured account, so throttle by client address;
    # including the submitted username would let attackers rotate names.
    identity = hashlib.sha256(remote.encode()).hexdigest()
    retry_after = manager.throttle.retry_after(identity)
    if retry_after is not None:
        logger.warning("auth_login_rejected stage=rate_limit")
        response = JSONResponse(status_code=429, content={"detail": "Too many login attempts"}, headers={"Retry-After": str(retry_after)})
        response.delete_cookie(CSRF_COOKIE, path="/", secure=settings["public_deployment"], samesite=settings["auth_cookie_samesite"])
        return response
    try:
        valid = manager.verify_credentials(credentials.username, credentials.password)
    except AuthDependencyUnavailable:
        logger.error("auth_login_unavailable stage=credential_verification")
        return JSONResponse(status_code=503, content={"detail": "Authentication is temporarily unavailable"})
    if not valid:
        logger.warning("auth_login_rejected stage=credential_verification")
        manager.throttle.failed(identity)
        response = JSONResponse(status_code=401, content={"detail": "Invalid username or password"})
        response.delete_cookie(CSRF_COOKIE, path="/", secure=settings["public_deployment"], samesite=settings["auth_cookie_samesite"])
        return response
    manager.throttle.succeeded(identity)
    session_token, session = manager.create_session(old_token=request.cookies.get(SESSION_COOKIE))
    logger.info("auth_login_succeeded stage=session_created")
    response = JSONResponse({
        "authenticated": True,
        "username": session.username,
        "role": session.role,
        "can_control": settings["enable_device_commands"] and session.role == "admin",
        "csrf_token": session.csrf_token,
    })
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=settings["auth_session_ttl_seconds"],
        httponly=True,
        secure=settings["public_deployment"],
        samesite=settings["auth_cookie_samesite"],
        path="/",
    )
    _set_csrf_cookie(response, session.csrf_token, settings)
    return response


@app.get("/auth/session")
def get_auth_session(request: Request):
    session = request.state.auth_session
    if session is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    settings = request.app.state.settings
    return {
        "authenticated": True,
        "username": session.username,
        "role": session.role,
        "can_control": settings["enable_device_commands"] and session.role == "admin",
        "csrf_token": session.csrf_token,
    }


@app.post("/auth/logout")
def logout(request: Request):
    manager = request.app.state.auth_manager
    settings = request.app.state.settings
    manager.revoke(request.state.session_token)
    response = JSONResponse({"success": True})
    response.delete_cookie(SESSION_COOKIE, path="/", secure=settings["public_deployment"], httponly=True, samesite=settings["auth_cookie_samesite"])
    response.delete_cookie(CSRF_COOKIE, path="/", secure=settings["public_deployment"], samesite=settings["auth_cookie_samesite"])
    return response


@app.on_event("startup")
def startup_event():
    if app.state.test_mode:
        return
    if app.state.settings["enable_mqtt_ingestion"]:
        start_mqtt()
    if app.state.settings["enable_scheduler"]:
        start_scheduler()


@app.on_event("shutdown")
def shutdown_event():
    if app.state.test_mode:
        return
    if app.state.settings["enable_scheduler"]:
        stop_scheduler()
    if app.state.settings["enable_mqtt_ingestion"]:
        stop_mqtt()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/")
def root():
    return FileResponse(FRONTEND_DIR / "index.html", media_type="text/html")


@app.get("/sensors")
def sensors():
    return get_sensors()


@app.get("/status")
def status():
    return get_status()


@app.post("/commands")
def command(request: CommandRequest, http_request: Request):
    settings = http_request.app.state.settings
    session = http_request.state.auth_session
    if http_request.app.state.test_mode or not settings["enable_device_commands"]:
        raise HTTPException(status_code=503, detail="Device commands are disabled")
    if session is None or session.role != "admin":
        raise HTTPException(status_code=403, detail="Device-control permission is required")
    valid_devices = {"fan", "ventilation_fan", "peltier", "pump", "humidifier", "grow_light"}
    if request.device not in valid_devices:
        raise HTTPException(status_code=400, detail="Invalid device")
    if request.action not in {"ON", "OFF"}:
        raise HTTPException(status_code=400, detail="Invalid action")
    if request.duration is not None and request.duration <= 0:
        raise HTTPException(status_code=400, detail="Duration must be greater than 0")
    command_data = send_command(request.device, request.action, request.duration)
    if settings["enable_database"]:
        save_command(request.device, request.action, request.duration, "manual")
    return {"success": True, "message": "Command sent successfully", "command": command_data}


@app.get("/history/sensors")
def sensor_history(limit: int = 100):
    if not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 1000")
    if not app.state.settings["enable_database"]:
        return []
    return get_sensor_history(limit)


@app.get("/history/devices")
def device_history(limit: int = 100):
    if not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 1000")
    if not app.state.settings["enable_database"]:
        return []
    return get_device_history(limit)


@app.get("/history/commands")
def command_history(limit: int = 100):
    if not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 1000")
    if not app.state.settings["enable_database"]:
        return []
    return get_command_history(limit)


@app.post("/camera/upload")
async def upload_camera_image(request: Request):
    settings = request.app.state.settings
    remote = request.client.host if request.client else "unknown"
    auth_result, retry_after = request.app.state.camera_upload_auth.authenticate(
        remote, request.headers.get("x-camera-upload-token")
    )
    if auth_result == "unconfigured":
        raise HTTPException(status_code=503, detail="Camera upload authentication is not configured")
    if auth_result == "limited":
        raise HTTPException(
            status_code=429,
            detail="Too many camera upload attempts",
            headers={"Retry-After": str(retry_after)},
        )
    if auth_result != "valid":
        raise HTTPException(status_code=401, detail="Camera upload authentication failed")

    upload_limit = settings["camera_upload_max_bytes"]
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > upload_limit + 65536:
                raise HTTPException(status_code=413, detail="Image exceeds the configured upload size limit")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header") from None

    async with request.form(max_files=1, max_fields=0, max_part_size=upload_limit) as form:
        file = form.get("file")
        if not isinstance(file, StarletteUploadFile):
            raise HTTPException(status_code=400, detail="A JPEG file is required")
        if file.content_type not in {"image/jpeg", "image/jpg"}:
            raise HTTPException(status_code=400, detail="Only JPEG images are allowed")
        image_data = await file.read(upload_limit + 1)
        if len(image_data) > upload_limit:
            raise HTTPException(status_code=413, detail="Image exceeds the configured upload size limit")
        if len(image_data) < 4 or not image_data.startswith(b"\xff\xd8\xff") or not image_data.endswith(b"\xff\xd9"):
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid JPEG image")
    filename = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex}.jpg"
    try:
        request.app.state.camera_storage.save(filename, image_data)
    except Exception as error:
        print("Camera storage failed; error type:", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    return {"success": True, "filename": filename}


@app.get("/camera/latest")
async def get_latest_camera_image(request: Request):
    storage = request.app.state.camera_storage
    try:
        images = storage.list_images()
    except Exception as error:
        print("Camera storage failed; error type:", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    if not images:
        raise HTTPException(status_code=404, detail="No camera images available")
    try:
        data = storage.read(images[0].filename)
    except Exception as error:
        print("Camera storage failed; error type:", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@app.get("/camera/history")
async def get_camera_history(request: Request):
    try:
        images = request.app.state.camera_storage.list_images()
    except Exception as error:
        print("Camera storage failed; error type:", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    return {"count": len(images), "images": [{"filename": image.filename, "url": f"/camera/images/{image.filename}"} for image in images]}


@app.get("/camera/images/{filename}")
async def get_camera_image(filename: str, request: Request):
    if Path(filename).name != filename or not filename.lower().endswith(".jpg"):
        raise HTTPException(status_code=404, detail="Image not found")
    try:
        data = request.app.state.camera_storage.read(filename)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Image not found")
    except Exception as error:
        print("Camera storage failed; error type:", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


app.mount("/", StaticFiles(directory=FRONTEND_DIR), name="frontend-assets")
