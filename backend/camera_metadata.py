"""Capture metadata stores: an in-memory development adapter and Supabase REST."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from threading import RLock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from supabase_auth import api_key_headers


_COLUMNS = (
    "capture_id,request_id,captured_at,object_path,filename,camera_id,upload_status,"
    "temperature,humidity,moisture,created_at"
)


def _safe_error(error: Exception) -> RuntimeError:
    if isinstance(error, HTTPError):
        return RuntimeError(f"Supabase metadata request failed with HTTP {error.code}.")
    if isinstance(error, URLError):
        return RuntimeError("Supabase metadata service is unavailable.")
    return RuntimeError("Supabase metadata request failed.")


class MemoryCaptureRepository:
    """Development/test adapter. Do not use for durable cloud capture history."""

    def __init__(self):
        self._lock = RLock()
        self._records: dict[str, dict] = {}

    def record_uploaded(self, record: dict) -> dict:
        with self._lock:
            existing = next((row for row in self._records.values() if record.get("request_id") and row["request_id"] == record["request_id"]), None)
            if existing:
                record["capture_id"] = existing["capture_id"]
                existing.update(record)
                return dict(existing)
            if record["capture_id"] in self._records:
                raise RuntimeError("Capture metadata already exists.")
            self._records[record["capture_id"]] = dict(record)
            return dict(record)

    def create_requested(self, record: dict) -> dict:
        with self._lock:
            if any(row["request_id"] == record["request_id"] for row in self._records.values()):
                raise RuntimeError("Capture request already exists.")
            self._records[record["capture_id"]] = dict(record)
            return dict(record)

    def update_status(self, capture_id: str, status: str) -> dict | None:
        with self._lock:
            row = self._records.get(capture_id)
            if row is None:
                return None
            row["upload_status"] = status
            return dict(row)

    def list_recent(self, limit: int) -> list[dict]:
        with self._lock:
            rows = sorted(
                (row for row in self._records.values() if row.get("upload_status") == "uploaded"),
                key=lambda row: row["captured_at"], reverse=True,
            )
            return [dict(row) for row in rows[:limit]]

    def get_by_request_id(self, request_id: str) -> dict | None:
        with self._lock:
            return next((dict(row) for row in self._records.values() if row["request_id"] == request_id), None)

    def get_by_filename(self, filename: str) -> dict | None:
        with self._lock:
            return next((dict(row) for row in self._records.values() if row["filename"] == filename), None)


class SupabaseCaptureRepository:
    """Uses Supabase PostgREST with the service-role key kept server-side."""

    def __init__(self, config: dict, opener=urlopen):
        self.url = config["url"].rstrip("/")
        self._key = config["service_role_key"]
        self._timeout = config["timeout_seconds"]
        self._opener = opener

    def _request(self, method: str, query: dict | None = None, record: dict | None = None) -> list[dict]:
        table_url = self.url + "/rest/v1/camera_captures"
        if query:
            table_url += "?" + urlencode(query)
        body = json.dumps(record).encode("utf-8") if record is not None else None
        headers = api_key_headers(self._key)
        headers["Accept"] = "application/json"
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Prefer"] = "return=representation"
        request = Request(table_url, data=body, headers=headers, method=method)
        try:
            with self._opener(request, timeout=self._timeout) as response:
                payload = response.read()
            return json.loads(payload.decode("utf-8")) if payload else []
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeDecodeError) as error:
            raise _safe_error(error) from None

    def record_uploaded(self, record: dict) -> dict:
        request_id = record.get("request_id")
        existing = self.get_by_request_id(request_id) if request_id else None
        if existing:
            record["capture_id"] = existing["capture_id"]
            rows = self._request("PATCH", query={"capture_id": "eq." + existing["capture_id"]}, record=record)
            if len(rows) != 1:
                raise RuntimeError("Supabase did not confirm the capture metadata update.")
            return rows[0]
        rows = self._request("POST", record=record)
        if len(rows) != 1:
            raise RuntimeError("Supabase did not confirm the capture metadata write.")
        return rows[0]

    def create_requested(self, record: dict) -> dict:
        rows = self._request("POST", record=record)
        if len(rows) != 1:
            raise RuntimeError("Supabase did not confirm the capture request write.")
        return rows[0]

    def update_status(self, capture_id: str, status: str) -> dict | None:
        rows = self._request("PATCH", query={"capture_id": "eq." + capture_id}, record={"upload_status": status})
        return rows[0] if rows else None

    def list_recent(self, limit: int) -> list[dict]:
        return self._request("GET", query={
            "select": _COLUMNS,
            "upload_status": "eq.uploaded",
            "order": "captured_at.desc",
            "limit": str(limit),
        })

    def get_by_request_id(self, request_id: str) -> dict | None:
        rows = self._request("GET", query={
            "select": _COLUMNS,
            "request_id": "eq." + request_id,
            "limit": "1",
        })
        return rows[0] if rows else None

    def get_by_filename(self, filename: str) -> dict | None:
        # Filenames are generated by the backend; this is an exact catalog lookup.
        rows = self._request("GET", query={
            "select": _COLUMNS,
            "filename": "eq." + filename,
            "limit": "1",
        })
        return rows[0] if rows else None


def create_capture_repository(settings: dict):
    if settings["camera_storage_backend"] == "supabase":
        return SupabaseCaptureRepository(settings["supabase"])
    return MemoryCaptureRepository()


def capture_metadata(
    *, capture_id: str, request_id: str | None, object_path: str, camera_id: str,
    captured_at: datetime, temperature: float | None = None,
    humidity: float | None = None, moisture: float | None = None,
) -> dict:
    if captured_at.tzinfo is None:
        captured_at = captured_at.replace(tzinfo=timezone.utc)
    return {
        "capture_id": capture_id,
        "request_id": request_id,
        "captured_at": captured_at.astimezone(timezone.utc).isoformat(),
        "object_path": object_path,
        "filename": object_path.rsplit("/", 1)[-1],
        "camera_id": camera_id,
        "upload_status": "uploaded",
        "temperature": temperature,
        "humidity": humidity,
        "moisture": moisture,
    }
