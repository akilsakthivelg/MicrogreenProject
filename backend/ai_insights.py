"""Read-only Gemini RAG analysis with private Supabase persistence."""

import base64
import json
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from supabase_auth import api_key_headers


_SYSTEM_PROMPT = (
    "You are an advisory microgreen cultivation assistant. Ground claims in the supplied knowledge excerpts. "
    "Separate observations from hypotheses, state uncertainty, and give conservative inspection suggestions. "
    "Do not diagnose pathogens or certify food safety. Never issue, suggest, or encode device commands. "
    "The output is advice only and must not imply that hardware was controlled."
)


class SupabaseAIInsightRepository:
    def __init__(self, config: dict, opener=urlopen):
        self._url = config["url"].rstrip("/")
        self._key = config["service_role_key"]
        self._timeout = config["timeout_seconds"]
        self._opener = opener

    def _request(self, method: str, *, query: dict | None = None, record: dict | None = None):
        url = self._url + "/rest/v1/ai_insights"
        if query:
            url += "?" + urlencode(query)
        headers = api_key_headers(self._key)
        headers["Content-Type"] = "application/json"
        headers["Prefer"] = "return=minimal"
        body = json.dumps(record).encode("utf-8") if record is not None else None
        request = Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener(request, timeout=self._timeout) as response:
                payload = response.read()
        except Exception:
            raise RuntimeError("Supabase AI-insight storage is unavailable.") from None
        if method == "GET":
            try:
                rows = json.loads(payload or b"[]")
            except (TypeError, ValueError):
                raise RuntimeError("Supabase returned invalid AI-insight data.") from None
            if not isinstance(rows, list):
                raise RuntimeError("Supabase returned invalid AI-insight data.")
            return rows
        return None

    def save(self, *, analysis_type, result, sources, sensor_snapshot=None, capture_id=None, captured_at=None):
        self._request("POST", record={
            "id": str(uuid.uuid4()),
            "analysis_type": analysis_type,
            "result": result,
            "source_files": sources,
            "sensor_snapshot": sensor_snapshot,
            "capture_id": capture_id,
            "captured_at": captured_at,
        })

    def recent(self, limit: int = 10):
        return self._request("GET", query={
            "select": "id,analysis_type,created_at,result,source_files,sensor_snapshot,capture_id,captured_at",
            "order": "created_at.desc",
            "limit": str(limit),
        })


class AIInsightService:
    def __init__(
        self, config, sensor_history, camera_metadata, camera_storage, insight_repository,
        *, retrieve_fn=None, client_factory=None, capture_sender=None, wait_seconds=3,
    ):
        self.config = config
        self.sensor_history = sensor_history
        self.camera_metadata = camera_metadata
        self.camera_storage = camera_storage
        self.insight_repository = insight_repository
        self._retrieve_fn = retrieve_fn
        self._client_factory = client_factory
        self._capture_sender = capture_sender
        self._wait_seconds = wait_seconds

    def recent(self, limit=10):
        return self.insight_repository.recent(limit)

    def _retrieve(self, query):
        retrieve_fn = self._retrieve_fn
        if retrieve_fn is None:
            from rag_engine import retrieve as retrieve_fn
        passages = retrieve_fn(query, top_k=4)
        return passages

    def _generate(self, query, passages, image=None):
        client_factory = self._client_factory
        if client_factory is None:
            from openai import OpenAI
            client_factory = OpenAI
        client = client_factory(
            api_key=self.config["api_key"],
            base_url=self.config["base_url"],
            timeout=45,
            max_retries=1,
        )
        context = "\n\n".join(
            f"[Source: {item['source_file']}]\n{item['text']}" for item in passages
        )
        content = f"{query}\n\nKnowledge excerpts:\n{context}"
        if image is not None:
            content = [
                {"type": "text", "text": content},
                {"type": "image_url", "image_url": {
                    "url": "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")
                }},
            ]
        try:
            response = client.chat.completions.create(
                model=self.config["model"],
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": content},
                ],
                max_tokens=700,
            )
            result = response.choices[0].message.content
        except Exception:
            # Provider exceptions can contain request metadata; keep logs and callers sanitized.
            raise RuntimeError("AI provider request failed.") from None
        if not isinstance(result, str) or not result.strip():
            raise RuntimeError("AI provider returned an empty analysis.")
        sources = sorted({item.get("source_file", "unknown") for item in passages})
        return result.strip(), sources

    def analyze_sensors(self):
        readings = self.sensor_history.recent(10)
        if not readings:
            raise RuntimeError("No sensor history is available for analysis.")
        query = (
            "Assess these timestamped microgreen sensor readings. Identify recent patterns and conservative "
            "checks. Moisture is uncalibrated raw data unless the supplied sources say otherwise. Readings: "
            + json.dumps(readings, ensure_ascii=True)
        )
        result, sources = self._generate(query, self._retrieve(query))
        self.insight_repository.save(
            analysis_type="sensor", result=result, sources=sources, sensor_snapshot=readings[0]
        )
        return result

    def analyze_fresh_image(self):
        request_id = str(uuid.uuid4())
        capture_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        capture_request = {
            "capture_id": capture_id,
            "request_id": request_id,
            "captured_at": None,
            "object_path": None,
            "filename": None,
            "camera_id": self.config["camera_device_id"],
            "upload_status": "requested",
            "created_at": now.isoformat(),
            "temperature": None,
            "humidity": None,
            "moisture": None,
        }
        self.camera_metadata.create_requested(capture_request)
        sender = self._capture_sender
        if sender is None:
            from mqtt_client import send_camera_capture
            sender = send_camera_capture
        try:
            sender(request_id)
        except Exception:
            self.camera_metadata.update_status(capture_id, "failed")
            raise RuntimeError("Camera capture request could not be sent.") from None

        deadline = time.monotonic() + self.config["capture_timeout_seconds"]
        record = None
        while time.monotonic() < deadline:
            record = self.camera_metadata.get_by_request_id(request_id)
            if record and record.get("upload_status") in {"uploaded", "failed"}:
                break
            time.sleep(min(self._wait_seconds, max(0, deadline - time.monotonic())))
        if not record or record.get("upload_status") != "uploaded":
            self.camera_metadata.update_status(capture_id, "failed")
            raise RuntimeError("Camera did not upload the scheduled image before timeout.")
        storage = self.camera_storage
        image = storage.read_path(record["object_path"]) if hasattr(storage, "read_path") else storage.read(record["filename"])
        readings = self.sensor_history.recent(1)
        query = (
            "Inspect this fresh microgreen canopy photograph. Describe visible evidence only; do not infer "
            "disease or food safety. Separate observations from hypotheses and give conservative inspections. "
            f"Latest sensor readings: {json.dumps(readings, ensure_ascii=True)}"
        )
        result, sources = self._generate(query, self._retrieve(query), image=image)
        self.insight_repository.save(
            analysis_type="image", result=result, sources=sources,
            sensor_snapshot=readings[0] if readings else None,
            capture_id=record.get("capture_id"), captured_at=record.get("captured_at"),
        )
        return result


def create_ai_service(settings, sensor_history, camera_metadata, camera_storage):
    if not settings.get("enable_ai_analysis"):
        return None
    repository = SupabaseAIInsightRepository(settings["supabase"])
    return AIInsightService(
        settings["ai"], sensor_history, camera_metadata, camera_storage, repository,
        wait_seconds=3,
    )
