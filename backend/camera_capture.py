"""In-process state for correlating camera requests, status and uploads."""

from datetime import datetime, timezone
import re
import threading
import time
import uuid


_REQUEST_ID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$")


def normalize_request_id(value: object) -> str:
    if not isinstance(value, str) or not _REQUEST_ID.fullmatch(value):
        raise ValueError("Invalid camera request ID.")
    return str(uuid.UUID(value))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class CaptureInProgress(RuntimeError):
    """Raised when a camera already has an unexpired capture request."""

    def __init__(self, capture: dict):
        super().__init__("A camera capture is already pending.")
        self.capture = capture


class CaptureRegistry:
    """Tracks pending requests in memory; completed images live in camera storage."""

    def __init__(self, timeout_seconds: int = 120):
        self.timeout_seconds = timeout_seconds
        self._lock = threading.Lock()
        self._requests: dict[str, dict] = {}

    def create(self) -> dict:
        now = _utc_now()
        with self._lock:
            now_monotonic = time.monotonic()
            for record in self._requests.values():
                if (
                    record["status"] in {"requested", "capturing"}
                    and now_monotonic - record["_created_monotonic"] >= self.timeout_seconds
                ):
                    record["status"] = "failed"
                    record["error"] = "Camera did not upload an image before the request timed out"
                    record["updated_at"] = now.isoformat()
            pending = next(
                (record for record in self._requests.values()
                 if record["status"] in {"requested", "capturing"}),
                None,
            )
            if pending is not None:
                raise CaptureInProgress(self._public_record(pending))
            request_id = str(uuid.uuid4())
            if len(self._requests) >= 1000:
                oldest = min(self._requests, key=lambda key: self._requests[key]["_created_monotonic"])
                self._requests.pop(oldest, None)
            self._requests[request_id] = {
                "request_id": request_id,
                "status": "requested",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "error": None,
                "_created_monotonic": time.monotonic(),
            }
            return self._public_record(self._requests[request_id])

    @staticmethod
    def _public_record(record: dict) -> dict:
        return {key: value for key, value in record.items() if not key.startswith("_")}

    def _update(self, request_id: str, status: str, error: str | None = None) -> dict | None:
        try:
            request_id = normalize_request_id(request_id)
        except ValueError:
            return None
        with self._lock:
            record = self._requests.get(request_id)
            if record is None or record["status"] == "uploaded":
                return None
            if record["status"] == "failed" and status != "uploaded":
                return None
            record["status"] = status
            record["updated_at"] = _utc_now().isoformat()
            record["error"] = error
            return self._public_record(record)

    def mark_capturing(self, request_id: str) -> dict | None:
        return self._update(request_id, "capturing")

    def mark_failed(self, request_id: str, error: str = "Camera capture failed") -> dict | None:
        return self._update(request_id, "failed", error)

    def mark_uploaded(self, request_id: str) -> dict | None:
        return self._update(request_id, "uploaded")

    def get(self, request_id: str) -> dict | None:
        request_id = normalize_request_id(request_id)
        with self._lock:
            record = self._requests.get(request_id)
            if record is None:
                return None
            if (
                record["status"] in {"requested", "capturing"}
                and time.monotonic() - record["_created_monotonic"] >= self.timeout_seconds
            ):
                record["status"] = "failed"
                record["error"] = "Camera did not upload an image before the request timed out"
                record["updated_at"] = _utc_now().isoformat()
            return self._public_record(record)

    def handle_status(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        request_id = payload.get("request_id")
        status = payload.get("status")
        if not isinstance(request_id, str) or not isinstance(status, str):
            return
        status = status.strip().lower()
        if status == "capturing":
            self.mark_capturing(request_id)
        elif status == "failed":
            # Ignore device-provided diagnostic text so it cannot leak into the UI or logs.
            self.mark_failed(request_id)


capture_registry = CaptureRegistry()
