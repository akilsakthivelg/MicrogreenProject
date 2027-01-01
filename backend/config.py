"""Environment loading and safe validation for backend configuration."""

import os
import re
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

from dotenv import load_dotenv


BACKEND_DIR = Path(__file__).resolve().parent
_ARGON2ID_HASH = re.compile(
    r"^\$argon2id\$v=19\$m=(\d+),t=(\d+),p=(\d+)\$[A-Za-z0-9+/]{8,}\$[A-Za-z0-9+/]{16,}$"
)
_CAMERA_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43,256}$")
_R2_ACCOUNT_ID = re.compile(r"^[A-Fa-f0-9]{32}$")
_SUPABASE_HOST = re.compile(r"^[a-z0-9-]+\.supabase\.co$", re.IGNORECASE)
_DNS_HOSTNAME = re.compile(
    r"(?=.{1,253}\Z)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)"
    r"(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*\Z"
)


def load_backend_env() -> None:
    """Load backend/.env unless tests explicitly disable dotenv loading."""
    if os.environ.get("PYTHON_DOTENV_DISABLED") == "1":
        return
    load_dotenv(dotenv_path=BACKEND_DIR / ".env", override=False)


def _required_values(
    names: tuple[str, ...], environ: Mapping[str, str] | None = None
) -> dict[str, str]:
    source = os.environ if environ is None else environ
    missing = [name for name in names if not source.get(name, "").strip()]
    if missing:
        raise RuntimeError("Missing required environment variable(s): " + ", ".join(missing))
    return {name: source[name].strip() for name in names}


def _port_value(name: str, value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be an integer port.") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError(f"Environment variable {name} must be between 1 and 65535.")
    return port


def _bool_value(source: Mapping[str, str], name: str, default: bool) -> bool:
    raw = source.get(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"Environment variable {name} must be a boolean.")


def _bounded_int(source: Mapping[str, str], name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(source.get(name, str(default)))
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be an integer.") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"Environment variable {name} must be between {minimum} and {maximum}.")
    return value


def get_mqtt_config(environ: Mapping[str, str] | None = None) -> dict[str, str | int]:
    values = _required_values(
        ("MQTT_HOST", "MQTT_PORT", "MQTT_USERNAME", "MQTT_PASSWORD"), environ
    )
    return {
        "host": values["MQTT_HOST"],
        "port": _port_value("MQTT_PORT", values["MQTT_PORT"]),
        "username": values["MQTT_USERNAME"],
        "password": values["MQTT_PASSWORD"],
    }


def get_mysql_config(environ: Mapping[str, str] | None = None) -> dict[str, str | int]:
    names = ("MYSQL_HOST", "MYSQL_PORT", "MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD")
    values = _required_values(names, environ)
    return {
        "host": values["MYSQL_HOST"],
        "port": _port_value("MYSQL_PORT", values["MYSQL_PORT"]),
        "database": values["MYSQL_DATABASE"],
        "user": values["MYSQL_USER"],
        "password": values["MYSQL_PASSWORD"],
    }


def load_settings(environ: Mapping[str, str] | None = None) -> dict:
    """Load non-secret settings and validate only enabled integrations."""
    source = os.environ if environ is None else environ
    enable_database = _bool_value(source, "ENABLE_DATABASE", False)
    enable_supabase_sensor_history = _bool_value(source, "ENABLE_SUPABASE_SENSOR_HISTORY", False)
    enable_supabase_command_history = _bool_value(source, "ENABLE_SUPABASE_COMMAND_HISTORY", False)
    enable_ai_analysis = _bool_value(source, "ENABLE_AI_ANALYSIS", False)
    enable_ai_scheduler = _bool_value(source, "ENABLE_AI_SCHEDULER", False)
    enable_ai_command_approvals = _bool_value(source, "ENABLE_AI_COMMAND_APPROVALS", False)
    ai_command_max_duration = _bounded_int(source, "AI_COMMAND_MAX_DURATION_SECONDS", 0, 0, 3600)
    enable_mqtt = _bool_value(source, "ENABLE_MQTT_INGESTION", False)
    enable_scheduler = _bool_value(source, "ENABLE_SCHEDULER", False)
    enable_commands = _bool_value(source, "ENABLE_DEVICE_COMMANDS", False)
    public_deployment = _bool_value(source, "PUBLIC_DEPLOYMENT", True)
    auth_username, password_hash = _required_values(("AUTH_USERNAME", "AUTH_PASSWORD_HASH"), source).values()
    if not 1 <= len(auth_username) <= 128 or any(ord(char) < 32 for char in auth_username):
        raise RuntimeError("Environment variable AUTH_USERNAME must be a valid 1-128 character username.")
    hash_match = _ARGON2ID_HASH.fullmatch(password_hash)
    if not hash_match:
        raise RuntimeError("AUTH_PASSWORD_HASH must be a valid Argon2id hash; do not use a plaintext password.")
    memory_cost, time_cost, parallelism = (int(value) for value in hash_match.groups())
    if not (65536 <= memory_cost <= 262144 and 3 <= time_cost <= 10 and 1 <= parallelism <= 8):
        raise RuntimeError("AUTH_PASSWORD_HASH uses Argon2id parameters outside the accepted secure range.")
    auth_role = source.get("AUTH_ROLE", "viewer").strip().lower()
    if auth_role not in {"viewer", "admin"}:
        raise RuntimeError("AUTH_ROLE must be viewer or admin.")
    cookie_samesite = source.get("AUTH_COOKIE_SAMESITE", "strict").strip().lower()
    if cookie_samesite not in {"strict", "lax", "none"}:
        raise RuntimeError("AUTH_COOKIE_SAMESITE must be strict, lax, or none.")
    if cookie_samesite == "none" and not public_deployment:
        raise RuntimeError("AUTH_COOKIE_SAMESITE=none is allowed only with secure public cookies.")
    session_ttl = _bounded_int(source, "AUTH_SESSION_TTL_SECONDS", 28800, 300, 86400)
    login_max_attempts = _bounded_int(source, "AUTH_MAX_LOGIN_ATTEMPTS", 5, 3, 20)
    login_window = _bounded_int(source, "AUTH_LOGIN_WINDOW_SECONDS", 900, 60, 3600)
    storage_backend = source.get("CAMERA_STORAGE_BACKEND", "").strip().lower()
    if storage_backend not in {"local", "s3", "r2", "supabase"}:
        raise RuntimeError("Set CAMERA_STORAGE_BACKEND explicitly to local, s3, r2, or supabase.")

    cors_origins = [origin.strip() for origin in source.get("CORS_ORIGINS", "").split(",") if origin.strip()]
    if "*" in cors_origins:
        raise RuntimeError("CORS_ORIGINS must list explicit origins; wildcard is not allowed.")

    railway_public_domain = source.get("RAILWAY_PUBLIC_DOMAIN", "").strip()
    if railway_public_domain:
        try:
            railway_host = urlsplit("https://" + railway_public_domain)
            valid_railway_domain = (
                railway_host.hostname is not None
                and railway_host.netloc == railway_public_domain
                and railway_host.port is None
                and not railway_host.path
                and not railway_host.query
                and not railway_host.fragment
                and not railway_host.username
                and not railway_host.password
            )
        except ValueError:
            valid_railway_domain = False
        if not valid_railway_domain:
            raise RuntimeError("RAILWAY_PUBLIC_DOMAIN must contain only the Railway public hostname.")
        railway_origin = "https://" + railway_host.hostname
        if railway_origin not in cors_origins:
            cors_origins.append(railway_origin)

    render_external_hostname = source.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
    if render_external_hostname:
        try:
            render_host = urlsplit("https://" + render_external_hostname)
            valid_render_hostname = (
                _DNS_HOSTNAME.fullmatch(render_external_hostname) is not None
                and render_host.hostname is not None
                and render_host.netloc == render_external_hostname
                and render_host.port is None
                and not render_host.path
                and not render_host.query
                and not render_host.fragment
                and not render_host.username
                and not render_host.password
            )
        except ValueError:
            valid_render_hostname = False
        if not valid_render_hostname:
            raise RuntimeError("RENDER_EXTERNAL_HOSTNAME must contain only the Render public hostname.")
        render_origin = "https://" + render_host.hostname
        if render_origin not in cors_origins:
            cors_origins.append(render_origin)

    try:
        upload_max_bytes = int(source.get("CAMERA_UPLOAD_MAX_BYTES", "5242880"))
    except ValueError as exc:
        raise RuntimeError("Environment variable CAMERA_UPLOAD_MAX_BYTES must be an integer.") from exc
    if not 1 <= upload_max_bytes <= 100 * 1024 * 1024:
        raise RuntimeError("Environment variable CAMERA_UPLOAD_MAX_BYTES must be between 1 and 104857600.")

    camera_upload_token = source.get("CAMERA_UPLOAD_TOKEN", "").strip() or None
    if camera_upload_token is not None and not _CAMERA_TOKEN.fullmatch(camera_upload_token):
        raise RuntimeError(
            "CAMERA_UPLOAD_TOKEN must be at least 43 URL-safe characters; generate it with secrets.token_urlsafe(32)."
        )
    camera_upload_max_attempts = _bounded_int(source, "CAMERA_UPLOAD_MAX_ATTEMPTS", 30, 3, 120)
    camera_upload_rate_window = _bounded_int(source, "CAMERA_UPLOAD_RATE_WINDOW_SECONDS", 60, 10, 3600)
    camera_capture_timeout = _bounded_int(source, "CAMERA_CAPTURE_TIMEOUT_SECONDS", 120, 10, 900)

    if enable_ai_scheduler and not enable_ai_analysis:
        raise RuntimeError("ENABLE_AI_SCHEDULER requires ENABLE_AI_ANALYSIS=true.")
    if enable_ai_command_approvals and not enable_ai_analysis:
        raise RuntimeError("ENABLE_AI_COMMAND_APPROVALS requires ENABLE_AI_ANALYSIS=true.")
    if enable_ai_command_approvals and not enable_commands:
        raise RuntimeError("ENABLE_AI_COMMAND_APPROVALS requires ENABLE_DEVICE_COMMANDS=true.")
    if enable_ai_command_approvals and ai_command_max_duration < 1:
        raise RuntimeError(
            "AI_COMMAND_MAX_DURATION_SECONDS must be set before enabling AI command approvals."
        )
    ai_api_key = source.get("MODEL_API_KEY", "").strip()
    ai_model = source.get("AI_MODEL", "gemini-3.8-flash").strip()
    ai_fallback_model = source.get("AI_FALLBACK_MODEL", "gemini-3.5-flash-lite").strip() or None
    ai_base_url = source.get(
        "AI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
    ).strip()
    if enable_ai_analysis:
        if not ai_api_key:
            raise RuntimeError("Missing required environment variable: MODEL_API_KEY")
        if not ai_model or len(ai_model) > 128:
            raise RuntimeError("AI_MODEL must be a non-empty model identifier of at most 128 characters.")
        if ai_fallback_model and len(ai_fallback_model) > 128:
            raise RuntimeError("AI_FALLBACK_MODEL must be a model identifier of at most 128 characters.")
        try:
            parsed_ai_url = urlsplit(ai_base_url)
            valid_ai_url = (
                parsed_ai_url.scheme == "https"
                and parsed_ai_url.hostname == "generativelanguage.googleapis.com"
                and parsed_ai_url.path == "/v1beta/openai/"
                and not parsed_ai_url.query
                and not parsed_ai_url.fragment
                and not parsed_ai_url.username
                and not parsed_ai_url.password
                and parsed_ai_url.port is None
            )
        except ValueError:
            valid_ai_url = False
        if not valid_ai_url:
            raise RuntimeError("AI_BASE_URL must be the HTTPS Gemini OpenAI-compatible endpoint.")
        if storage_backend != "supabase":
            raise RuntimeError("ENABLE_AI_ANALYSIS requires CAMERA_STORAGE_BACKEND=supabase.")
        if not enable_mqtt or not enable_supabase_sensor_history:
            raise RuntimeError(
                "ENABLE_AI_ANALYSIS requires ENABLE_MQTT_INGESTION and ENABLE_SUPABASE_SENSOR_HISTORY."
            )
        if public_deployment and not camera_upload_token:
            raise RuntimeError("ENABLE_AI_ANALYSIS requires CAMERA_UPLOAD_TOKEN in public deployment mode.")

    if enable_commands and (not enable_mqtt or not (enable_database or enable_supabase_command_history)):
        raise RuntimeError(
            "ENABLE_DEVICE_COMMANDS requires ENABLE_MQTT_INGESTION and a configured command-history database."
        )
    if enable_scheduler and (not enable_commands or not enable_mqtt):
        raise RuntimeError("ENABLE_SCHEDULER requires ENABLE_DEVICE_COMMANDS and ENABLE_MQTT_INGESTION.")
    if enable_commands and auth_role != "admin":
        raise RuntimeError("ENABLE_DEVICE_COMMANDS requires AUTH_ROLE=admin.")
    if public_deployment and enable_scheduler:
        raise RuntimeError("ENABLE_SCHEDULER is disabled in public deployment mode.")
    if public_deployment and not cors_origins:
        raise RuntimeError(
            "Set CORS_ORIGINS or provide RAILWAY_PUBLIC_DOMAIN or RENDER_EXTERNAL_HOSTNAME "
            "in public deployment mode."
        )

    settings = {
        "enable_database": enable_database,
        "enable_supabase_sensor_history": enable_supabase_sensor_history,
        "enable_supabase_command_history": enable_supabase_command_history,
        "enable_ai_analysis": enable_ai_analysis,
        "enable_ai_scheduler": enable_ai_scheduler,
        "enable_ai_command_approvals": enable_ai_command_approvals,
        "ai_command_max_duration_seconds": ai_command_max_duration,
        "enable_mqtt_ingestion": enable_mqtt,
        "enable_scheduler": enable_scheduler,
        "enable_device_commands": enable_commands,
        "public_deployment": public_deployment,
        "auth_username": auth_username,
        "auth_password_hash": password_hash,
        "auth_role": auth_role,
        "auth_session_ttl_seconds": session_ttl,
        "auth_max_login_attempts": login_max_attempts,
        "auth_login_window_seconds": login_window,
        "auth_cookie_samesite": cookie_samesite,
        "cors_origins": cors_origins,
        "camera_upload_max_bytes": upload_max_bytes,
        "camera_upload_token": camera_upload_token,
        "camera_upload_max_attempts": camera_upload_max_attempts,
        "camera_upload_rate_window_seconds": camera_upload_rate_window,
        "camera_capture_timeout_seconds": camera_capture_timeout,
        "camera_device_id": source.get("CAMERA_DEVICE_ID", "esp32-cam-1").strip() or "esp32-cam-1",
        "camera_storage_dir": source.get("CAMERA_STORAGE_DIR", "uploads/camera").strip() or "uploads/camera",
        "camera_storage_backend": storage_backend,
    }
    if storage_backend == "s3":
        required = _required_values(("S3_BUCKET", "S3_REGION"), source)
        endpoint_url = source.get("S3_ENDPOINT_URL", "").strip() or None
        if endpoint_url:
            try:
                parsed_endpoint = urlsplit(endpoint_url)
            except ValueError as exc:
                raise RuntimeError("S3_ENDPOINT_URL must be a valid HTTP(S) endpoint.") from exc
            if (parsed_endpoint.scheme not in {"http", "https"} or not parsed_endpoint.hostname
                    or parsed_endpoint.username or parsed_endpoint.password
                    or parsed_endpoint.query or parsed_endpoint.fragment):
                raise RuntimeError("S3_ENDPOINT_URL must be an HTTP(S) endpoint without embedded credentials.")
            if public_deployment and parsed_endpoint.scheme != "https":
                raise RuntimeError("S3_ENDPOINT_URL must use HTTPS in public deployment mode.")
        access_key = source.get("S3_ACCESS_KEY_ID", "").strip()
        secret_key = source.get("S3_SECRET_ACCESS_KEY", "").strip()
        if bool(access_key) != bool(secret_key):
            raise RuntimeError("S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY must both be set, or both omitted.")
        prefix = source.get("S3_PREFIX", "camera").strip().strip("/")
        if any(part in {".", ".."} for part in prefix.split("/")):
            raise RuntimeError("S3_PREFIX must not contain relative path components.")
        settings["s3"] = {
            "bucket": required["S3_BUCKET"],
            "region": required["S3_REGION"],
            "endpoint_url": endpoint_url,
            "access_key_id": access_key or None,
            "secret_access_key": secret_key or None,
            "prefix": prefix,
            "force_path_style": _bool_value(source, "S3_FORCE_PATH_STYLE", False),
        }
    if storage_backend == "r2":
        required = _required_values(
            ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET_NAME"),
            source,
        )
        account_id = required["R2_ACCOUNT_ID"]
        if not _R2_ACCOUNT_ID.fullmatch(account_id):
            raise RuntimeError("R2_ACCOUNT_ID must be a 32-character hexadecimal Cloudflare account ID.")
        endpoint_url = source.get("R2_ENDPOINT_URL", "").strip() or f"https://{account_id}.r2.cloudflarestorage.com"
        try:
            parsed_endpoint = urlsplit(endpoint_url)
            valid_endpoint = (
                parsed_endpoint.scheme == "https" and parsed_endpoint.hostname is not None
                and parsed_endpoint.port is None and parsed_endpoint.path in {"", "/"}
                and not parsed_endpoint.query and not parsed_endpoint.fragment
                and not parsed_endpoint.username and not parsed_endpoint.password
            )
        except ValueError:
            valid_endpoint = False
        if not valid_endpoint:
            raise RuntimeError("R2_ENDPOINT_URL must be an HTTPS endpoint without credentials or a path.")
        prefix = source.get("R2_PREFIX", "camera").strip().strip("/")
        if any(part in {".", ".."} for part in prefix.split("/")):
            raise RuntimeError("R2_PREFIX must not contain relative path components.")
        settings["r2"] = {
            "bucket": required["R2_BUCKET_NAME"],
            "region": "auto",
            "endpoint_url": endpoint_url.rstrip("/"),
            "access_key_id": required["R2_ACCESS_KEY_ID"],
            "secret_access_key": required["R2_SECRET_ACCESS_KEY"],
            "prefix": prefix,
            "force_path_style": True,
        }
    if storage_backend == "supabase":
        required = _required_values(
            ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"), source
        )
        storage_bucket = source.get("SUPABASE_STORAGE_BUCKET", "microgreen-images").strip()
        if not storage_bucket or len(storage_bucket) > 100 or not re.fullmatch(r"[A-Za-z0-9_-]+", storage_bucket):
            raise RuntimeError("SUPABASE_STORAGE_BUCKET must be a valid bucket name.")
        try:
            parsed_url = urlsplit(required["SUPABASE_URL"])
            valid_url = (
                parsed_url.scheme == "https"
                and parsed_url.hostname is not None
                and _SUPABASE_HOST.fullmatch(parsed_url.hostname) is not None
                and parsed_url.port is None
                and parsed_url.path in {"", "/"}
                and not parsed_url.query
                and not parsed_url.fragment
                and not parsed_url.username
                and not parsed_url.password
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            raise RuntimeError("SUPABASE_URL must be the HTTPS project URL without credentials or a path.")
        settings["supabase"] = {
            "url": required["SUPABASE_URL"].rstrip("/"),
            "service_role_key": required["SUPABASE_SERVICE_ROLE_KEY"],
            "bucket": storage_bucket,
            "timeout_seconds": _bounded_int(source, "SUPABASE_TIMEOUT_SECONDS", 10, 2, 30),
        }
    if enable_ai_analysis:
        settings["ai"] = {
            "api_key": ai_api_key,
            "model": ai_model,
            "fallback_model": ai_fallback_model,
            "base_url": ai_base_url,
            "capture_timeout_seconds": camera_capture_timeout,
            "camera_device_id": settings["camera_device_id"],
        }
    if enable_supabase_sensor_history and storage_backend != "supabase":
        raise RuntimeError("ENABLE_SUPABASE_SENSOR_HISTORY requires CAMERA_STORAGE_BACKEND=supabase.")
    if enable_supabase_sensor_history and not enable_mqtt:
        raise RuntimeError("ENABLE_SUPABASE_SENSOR_HISTORY requires ENABLE_MQTT_INGESTION=true.")
    if enable_supabase_command_history and storage_backend != "supabase":
        raise RuntimeError("ENABLE_SUPABASE_COMMAND_HISTORY requires CAMERA_STORAGE_BACKEND=supabase.")
    if enable_database:
        settings["mysql"] = get_mysql_config(source)
        if public_deployment:
            ca = source.get("MYSQL_SSL_CA", "").strip()
            if not ca:
                raise RuntimeError("Missing required environment variable: MYSQL_SSL_CA")
            settings["mysql"]["ssl_ca"] = ca
            settings["mysql"]["ssl_verify_cert"] = True
            settings["mysql"]["ssl_verify_identity"] = True
    if enable_mqtt:
        settings["mqtt"] = get_mqtt_config(source)
    return settings
