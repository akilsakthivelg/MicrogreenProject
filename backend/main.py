from datetime import datetime, timezone
from pathlib import Path
import hashlib
import logging
import math
import re
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.concurrency import run_in_threadpool

from auth import AuthDependencyUnavailable, AuthManager
from camera_capture import CaptureInProgress, capture_registry, normalize_request_id
from camera_auth import CameraUploadAuthenticator
from config import load_backend_env, load_settings
from camera_storage import create_camera_storage
from camera_metadata import capture_metadata, create_capture_repository
from sensor_history import create_sensor_history
from supabase_command_history import create_command_history
from ai_insights import AIAnalysisStageError, AIRecommendationAlreadyHandled, create_ai_service
from ai_scheduler import start_ai_scheduler, stop_ai_scheduler
from database import (
    get_command_history,
    get_device_history,
    get_sensor_history,
    save_command,
)
from mqtt_client import send_camera_capture, send_command, start_mqtt, stop_mqtt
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
app.state.camera_metadata = create_capture_repository(SETTINGS)
app.state.sensor_history = create_sensor_history(SETTINGS)
app.state.command_history = create_command_history(SETTINGS)
app.state.ai_service = create_ai_service(
    SETTINGS, app.state.sensor_history, app.state.camera_metadata, app.state.camera_storage,
    capture_registry=capture_registry,
)
app.state.camera_upload_auth = CameraUploadAuthenticator(
    token=SETTINGS["camera_upload_token"],
    max_attempts=SETTINGS["camera_upload_max_attempts"],
    window_seconds=SETTINGS["camera_upload_rate_window_seconds"],
)
capture_registry.timeout_seconds = SETTINGS["camera_capture_timeout_seconds"]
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
        "can_run_ai": settings.get("enable_ai_analysis", False) and session.role == "admin",
        "can_approve_ai": settings.get("enable_ai_command_approvals", False) and session.role == "admin",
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
        "can_run_ai": settings.get("enable_ai_analysis", False) and session.role == "admin",
        "can_approve_ai": settings.get("enable_ai_command_approvals", False) and session.role == "admin",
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
    if app.state.settings.get("enable_ai_scheduler"):
        start_ai_scheduler(app.state.ai_service, app.state.settings)


@app.on_event("shutdown")
def shutdown_event():
    if app.state.test_mode:
        return
    if app.state.settings["enable_scheduler"]:
        stop_scheduler()
    if app.state.settings.get("enable_ai_scheduler"):
        stop_ai_scheduler()
    if app.state.settings["enable_mqtt_ingestion"]:
        stop_mqtt()


@app.get("/health")
def health():
    return {"status": "ok"}


def _optional_sensor_value(value, field_name: str, lower: float, upper: float):
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"Invalid {field_name} value") from None
    if not math.isfinite(parsed) or not lower <= parsed <= upper:
        raise HTTPException(status_code=400, detail=f"Invalid {field_name} value")
    return parsed


def _camera_records(request: Request, limit: int):
    repository = request.app.state.camera_metadata
    records = repository.list_recent(limit)
    if request.app.state.settings["camera_storage_backend"] != "supabase":
        known = {record.get("filename") for record in records}
        for image in request.app.state.camera_storage.list_images(limit=limit):
            if image.filename not in known:
                records.append({
                    "capture_id": None,
                    "request_id": image.request_id,
                    "captured_at": image.modified_at.isoformat(),
                    "object_path": image.object_path or image.filename,
                    "filename": image.filename,
                    "camera_id": request.app.state.settings["camera_device_id"],
                    "upload_status": "uploaded",
                    "temperature": None,
                    "humidity": None,
                    "moisture": None,
                })
        records.sort(key=lambda row: row["captured_at"], reverse=True)
    return records[:limit]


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
    _record_command_history(http_request, request.device, request.action, request.duration, "manual")
    return {"success": True, "message": "Command sent successfully", "command": command_data}


def _record_command_history(http_request: Request, device: str, action: str, duration: int | None, source: str):
    settings = http_request.app.state.settings
    if settings.get("enable_supabase_command_history"):
        http_request.app.state.command_history.save(device, action, duration, source)
    elif settings["enable_database"]:
        save_command(device, action, duration, source)


@app.post("/ai/insights/{insight_id}/recommendations/{recommendation_index}/approve")
def approve_ai_recommendation(
    insight_id: str, recommendation_index: int, request: Request
):
    settings = request.app.state.settings
    session = request.state.auth_session
    if request.app.state.test_mode or not settings.get("enable_ai_command_approvals"):
        raise HTTPException(status_code=503, detail="AI command approvals are disabled")
    if not settings["enable_device_commands"]:
        raise HTTPException(status_code=503, detail="Device commands are disabled")
    if session is None or session.role != "admin":
        raise HTTPException(status_code=403, detail="Device-control permission is required")
    try:
        insight_id = str(uuid.UUID(insight_id))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=404, detail="AI recommendation not found") from None
    service = request.app.state.ai_service
    if service is None:
        raise HTTPException(status_code=503, detail="AI recommendations are unavailable")
    try:
        recommendation = service.recommendation(insight_id, recommendation_index)
    except RuntimeError:
        raise HTTPException(status_code=503, detail="AI recommendations are unavailable") from None
    if not isinstance(recommendation, dict):
        raise HTTPException(status_code=404, detail="AI recommendation not found")
    device = recommendation.get("device")
    action = recommendation.get("action")
    duration = recommendation.get("duration_seconds")
    allowed_devices = {"fan", "ventilation_fan", "peltier", "pump", "humidifier", "grow_light"}
    if not isinstance(device, str) or not isinstance(action, str):
        raise HTTPException(status_code=422, detail="AI recommendation is invalid")
    if device not in allowed_devices or action not in {"ON", "OFF"}:
        raise HTTPException(status_code=422, detail="AI recommendation is invalid")
    if action == "ON" and (
        not isinstance(duration, int)
        or isinstance(duration, bool)
        or not 1 <= duration <= settings["ai_command_max_duration_seconds"]
    ):
        raise HTTPException(status_code=422, detail="AI recommendation exceeds the configured duration limit")
    if action == "OFF" and duration is not None:
        raise HTTPException(status_code=422, detail="AI recommendation is invalid")

    try:
        execution_id = service.claim_recommendation(
            insight_id, recommendation_index, recommendation, session.username
        )
    except AIRecommendationAlreadyHandled:
        raise HTTPException(status_code=409, detail="This AI recommendation was already handled") from None
    except RuntimeError:
        raise HTTPException(status_code=503, detail="AI recommendation storage is unavailable") from None

    try:
        command_data = send_command(device, action, duration)
    except Exception:
        try:
            service.finish_recommendation(execution_id, "failed")
        except RuntimeError:
            pass
        raise HTTPException(status_code=503, detail="The approved command could not be sent") from None
    try:
        _record_command_history(request, device, action, duration, "ai_approved")
        service.finish_recommendation(execution_id, "sent")
    except RuntimeError:
        logger.warning("ai_approved_command_audit_failed")
        raise HTTPException(status_code=503, detail="Command was sent but its audit record needs review") from None
    return {"success": True, "message": "Approved command sent", "command": command_data}


@app.get("/history/sensors")
def sensor_history(limit: int = 100):
    if not 1 <= limit <= 1000:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 1000")
    if app.state.settings.get("enable_supabase_sensor_history"):
        return app.state.sensor_history.recent(limit)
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
    if app.state.settings.get("enable_supabase_command_history"):
        return app.state.command_history.recent(limit)
    if not app.state.settings["enable_database"]:
        return []
    return get_command_history(limit)


@app.get("/ai/insights")
def ai_insights(request: Request, limit: int = 10):
    if not 1 <= limit <= 50:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 50")
    service = request.app.state.ai_service
    if service is None:
        return []
    try:
        return service.recent(limit)
    except RuntimeError:
        raise HTTPException(status_code=503, detail="AI insights are temporarily unavailable") from None


@app.post("/ai/analyze/{analysis_type}")
def run_ai_analysis(analysis_type: str, request: Request):
    if analysis_type not in {"sensor", "image"}:
        raise HTTPException(status_code=404, detail="AI analysis type not found")
    if request.app.state.test_mode:
        raise HTTPException(status_code=503, detail="AI analysis is unavailable in test mode")
    settings = request.app.state.settings
    session = request.state.auth_session
    if session is None or session.role != "admin":
        raise HTTPException(status_code=403, detail="Administrator permission is required")
    if not settings.get("enable_ai_analysis"):
        raise HTTPException(status_code=503, detail="AI analysis is disabled")
    service = request.app.state.ai_service
    if service is None:
        raise HTTPException(status_code=503, detail="AI analysis is unavailable")
    try:
        if analysis_type == "sensor":
            service.analyze_sensors()
        else:
            service.analyze_fresh_image()
    except CaptureInProgress:
        raise HTTPException(status_code=409, detail="A camera capture is already pending") from None
    except Exception as error:
        if isinstance(error, AIAnalysisStageError):
            logger.warning(
                "manual_ai_analysis_failed analysis_type=%s stage=%s error_type=%s provider_status=%s",
                analysis_type,
                error.stage,
                error.cause_type,
                error.provider_status if error.provider_status is not None else "none",
            )
        else:
            logger.warning(
                "manual_ai_analysis_failed analysis_type=%s stage=unknown error_type=%s",
                analysis_type,
                type(error).__name__,
            )
        raise HTTPException(status_code=503, detail="AI analysis could not be completed") from None
    return {"success": True, "analysis_type": analysis_type}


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

    # Multipart scalar metadata is bounded separately; JPEG bytes are limited below while read.
    async with request.form(max_files=1, max_fields=6, max_part_size=1024) as form:
        allowed_fields = {"file", "request_id", "captured_at", "camera_id", "temperature", "humidity", "moisture"}
        if any(field not in allowed_fields for field in form.keys()):
            raise HTTPException(status_code=400, detail="Unexpected multipart field")
        file = form.get("file")
        request_id = form.get("request_id")
        if not isinstance(file, StarletteUploadFile):
            raise HTTPException(status_code=400, detail="A JPEG file is required")
        if request_id is not None:
            if not isinstance(request_id, str):
                raise HTTPException(status_code=400, detail="Invalid camera request ID")
            try:
                request_id = normalize_request_id(request_id)
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid camera request ID") from None
        camera_id = form.get("camera_id", settings["camera_device_id"])
        if not isinstance(camera_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", camera_id):
            raise HTTPException(status_code=400, detail="Invalid camera identifier")
        captured_at_value = form.get("captured_at")
        captured_at = datetime.now(timezone.utc)
        if captured_at_value:
            try:
                captured_at = datetime.fromisoformat(str(captured_at_value).replace("Z", "+00:00"))
                if captured_at.tzinfo is None:
                    raise ValueError
                captured_at = captured_at.astimezone(timezone.utc)
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid capture timestamp") from None
        temperature = _optional_sensor_value(form.get("temperature"), "temperature", -50, 100)
        humidity = _optional_sensor_value(form.get("humidity"), "humidity", 0, 100)
        moisture = _optional_sensor_value(form.get("moisture"), "moisture", 0, 100)
        if file.content_type not in {"image/jpeg", "image/jpg"}:
            raise HTTPException(status_code=400, detail="Only JPEG images are allowed")
        image_data = await file.read(upload_limit + 1)
        if len(image_data) > upload_limit:
            raise HTTPException(status_code=413, detail="Image exceeds the configured upload size limit")
        if len(image_data) < 4 or not image_data.startswith(b"\xff\xd8\xff") or not image_data.endswith(b"\xff\xd9"):
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid JPEG image")
    if request_id is not None:
        try:
            existing = await run_in_threadpool(request.app.state.camera_metadata.get_by_request_id, request_id)
        except Exception as error:
            logger.warning("camera_metadata_lookup_failed error_type=%s", type(error).__name__)
            raise HTTPException(status_code=503, detail="Camera metadata service is unavailable") from None
        if existing and existing.get("upload_status") == "uploaded":
            return {
                "success": True,
                "filename": existing["filename"],
                "capture_id": existing["capture_id"],
                "request_id": request_id,
            }
    capture_id = str(uuid.uuid4())
    filename = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{capture_id.replace('-', '')}.jpg"
    object_stored = False
    persistence_stage = "storage"
    try:
        stored = await run_in_threadpool(
            request.app.state.camera_storage.save, filename, image_data, request_id, captured_at
        )
        object_stored = True
        persistence_stage = "metadata"
        record = capture_metadata(
            capture_id=capture_id,
            request_id=request_id,
            object_path=stored.object_path or filename,
            camera_id=camera_id,
            captured_at=captured_at,
            temperature=temperature,
            humidity=humidity,
            moisture=moisture,
        )
        uploaded_record = await run_in_threadpool(request.app.state.camera_metadata.record_uploaded, record)
    except Exception as error:
        logger.warning(
            "camera_upload_persistence_failed stage=%s error_type=%s",
            persistence_stage,
            type(error).__name__,
        )
        if request_id is not None:
            capture_registry.mark_failed(request_id, "Image or metadata could not be saved")
        detail = "Camera storage is unavailable" if not object_stored else "Camera image could not be fully recorded"
        raise HTTPException(status_code=503, detail=detail) from None
    if request_id is not None:
        capture_registry.mark_uploaded(request_id)
    response = {"success": True, "filename": filename, "capture_id": uploaded_record["capture_id"]}
    if request_id is not None:
        response["request_id"] = request_id
    return response


@app.get("/camera/latest")
async def get_latest_camera_image(request: Request):
    try:
        images = await run_in_threadpool(_camera_records, request, 1)
    except Exception as error:
        logger.warning("camera_history_lookup_failed error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    if not images:
        raise HTTPException(status_code=404, detail="No camera images available")
    try:
        data = await run_in_threadpool(_read_camera_record, request, images[0])
    except Exception as error:
        logger.warning("camera_image_read_failed error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@app.get("/camera/history")
async def get_camera_history(request: Request, limit: int = 20):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 100")
    try:
        images = await run_in_threadpool(_camera_records, request, limit)
    except Exception as error:
        logger.warning("camera_history_lookup_failed error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    return {
        "count": len(images),
        "images": [
            {
                "capture_id": image.get("capture_id"),
                "filename": image["filename"],
                "url": f"/camera/images/{image['filename']}",
                "captured_at": image["captured_at"],
                "request_id": image.get("request_id"),
                "camera_id": image.get("camera_id"),
                "temperature": image.get("temperature"),
                "humidity": image.get("humidity"),
                "moisture": image.get("moisture"),
            }
            for image in images
        ],
    }


@app.post("/camera/capture", status_code=202)
def request_camera_capture():
    if not app.state.settings["enable_mqtt_ingestion"]:
        raise HTTPException(status_code=503, detail="Camera capture is unavailable because MQTT ingestion is disabled")
    try:
        capture = capture_registry.create()
    except CaptureInProgress:
        raise HTTPException(status_code=409, detail="A camera capture is already pending") from None
    metadata_request = {
        "capture_id": str(uuid.uuid4()),
        "request_id": capture["request_id"],
        "captured_at": None,
        "object_path": None,
        "filename": None,
        "camera_id": app.state.settings["camera_device_id"],
        "upload_status": "requested",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "temperature": None,
        "humidity": None,
        "moisture": None,
    }
    try:
        app.state.camera_metadata.create_requested(metadata_request)
    except Exception as error:
        capture_registry.mark_failed(capture["request_id"], "Capture metadata could not be saved")
        logger.warning("camera_capture_metadata_create_failed error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Capture metadata service is unavailable") from None
    try:
        send_camera_capture(capture["request_id"])
    except Exception as error:
        capture_registry.mark_failed(capture["request_id"], "Camera request could not be sent")
        try:
            app.state.camera_metadata.update_status(metadata_request["capture_id"], "failed")
        except Exception:
            pass
        logger.warning("camera_capture_request_failed error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera is offline or the capture request could not be sent") from None
    return {
        **capture,
        "capture_id": metadata_request["capture_id"],
        "timeout_seconds": app.state.settings["camera_capture_timeout_seconds"],
        "message": "Capture request sent; waiting for the camera image upload",
    }


@app.get("/camera/captures/{request_id}")
def get_camera_capture_status(request_id: str, request: Request):
    try:
        request_id = normalize_request_id(request_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid camera request ID") from None
    capture = capture_registry.get(request_id)
    try:
        stored = request.app.state.camera_metadata.get_by_request_id(request_id)
    except Exception as error:
        logger.warning("camera_metadata_lookup_failed error_type=%s", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera status is unavailable") from None
    if stored and stored.get("upload_status") == "uploaded":
        return {
            "capture_id": stored["capture_id"],
            "request_id": request_id,
            "status": "uploaded",
            "created_at": stored.get("created_at"),
            "updated_at": stored.get("captured_at"),
            "error": None,
            "image_url": f"/camera/images/{stored['filename']}",
        }
    if capture is not None and capture["status"] in {"requested", "capturing"}:
        if stored and capture["status"] == "capturing":
            try:
                request.app.state.camera_metadata.update_status(stored["capture_id"], "capturing")
            except Exception:
                logger.warning("camera_status_persistence_failed")
        return {**capture, "capture_id": stored.get("capture_id")}
    if stored:
        if capture and capture["status"] == "failed" or stored.get("upload_status") == "failed":
            request.app.state.camera_metadata.update_status(stored["capture_id"], "failed")
            return {"capture_id": stored["capture_id"], "request_id": request_id, "status": "failed", "error": "Camera did not upload an image before the request timed out"}
        created = stored.get("created_at")
        if created:
            try:
                created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
                if (datetime.now(timezone.utc) - created_at).total_seconds() >= request.app.state.settings["camera_capture_timeout_seconds"]:
                    request.app.state.camera_metadata.update_status(stored["capture_id"], "failed")
                    return {"capture_id": stored["capture_id"], "request_id": request_id, "status": "failed", "error": "Camera did not upload an image before the request timed out"}
            except (ValueError, TypeError):
                pass
        return {"capture_id": stored["capture_id"], "request_id": request_id, "status": stored.get("upload_status", "requested"), "created_at": created, "updated_at": created, "error": None}
    if capture is not None:
        return capture
    raise HTTPException(status_code=404, detail="Camera capture request not found")


@app.get("/camera/images/{filename}")
async def get_camera_image(filename: str, request: Request):
    if Path(filename).name != filename or not filename.lower().endswith(".jpg"):
        raise HTTPException(status_code=404, detail="Image not found")
    if request.app.state.settings["camera_storage_backend"] == "supabase" and not re.fullmatch(
        r"\d{8}T\d{6}_[0-9a-f]{32}\.jpg", filename
    ):
        raise HTTPException(status_code=404, detail="Image not found")
    try:
        record = await run_in_threadpool(request.app.state.camera_metadata.get_by_filename, filename)
        if request.app.state.settings["camera_storage_backend"] == "supabase" and (
            not record or record.get("upload_status") != "uploaded"
        ):
            raise FileNotFoundError("Camera image not found.")
        if record:
            data = await run_in_threadpool(_read_camera_record, request, record)
        else:
            data = await run_in_threadpool(request.app.state.camera_storage.read, filename)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Image not found")
    except Exception as error:
        print("Camera storage failed; error type:", type(error).__name__)
        raise HTTPException(status_code=503, detail="Camera storage is unavailable") from None
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


def _read_camera_record(request: Request, record: dict) -> bytes:
    storage = request.app.state.camera_storage
    object_path = record.get("object_path") or record["filename"]
    if hasattr(storage, "read_path"):
        return storage.read_path(object_path)
    return storage.read(record["filename"])


app.mount("/", StaticFiles(directory=FRONTEND_DIR), name="frontend-assets")
