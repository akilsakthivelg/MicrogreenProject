"""Read-only Gemini RAG analysis with private Supabase persistence."""

import base64
import html
import json
import re
import time
import uuid
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from supabase_auth import api_key_headers


_SYSTEM_PROMPT = (
    "You are an advisory microgreen cultivation assistant. Ground claims in the supplied knowledge excerpts. "
    "Separate observations from hypotheses, state uncertainty, and give conservative inspection suggestions. "
    "Do not diagnose pathogens or certify food safety. Never claim a device was controlled. "
    "Return one JSON object with keys summary and recommendations. summary is concise text. "
    "recommendations is an array of at most three proposed actions, each with device, action, "
    "duration_seconds, confidence, and rationale. Allowed devices: fan, ventilation_fan, peltier, pump, "
    "humidifier, grow_light. action is ON or OFF. ON requires an integer duration_seconds from 1 through 3600; "
    "OFF uses null. If measurements are missing, stale, implausible, or evidence does not support an action, "
    "return an empty recommendations array. These are proposals for human review, never instructions already sent."
)

_ALLOWED_DEVICES = {"fan", "ventilation_fan", "peltier", "pump", "humidifier", "grow_light"}


class AIRecommendationAlreadyHandled(RuntimeError):
    pass


class AIAnalysisStageError(RuntimeError):
    """Safe failure metadata for diagnostics; never stores provider error text."""

    def __init__(self, stage, cause_type, provider_status=None):
        super().__init__("AI analysis failed during a configured processing stage.")
        self.stage = stage
        self.cause_type = cause_type
        self.provider_status = provider_status


class SupabaseAIInsightRepository:
    def __init__(self, config: dict, opener=urlopen):
        self._url = config["url"].rstrip("/")
        self._key = config["service_role_key"]
        self._timeout = config["timeout_seconds"]
        self._opener = opener

    def _request(
        self, method: str, *, query: dict | None = None, record: dict | None = None,
        prefer: str = "return=minimal", table: str = "ai_insights",
    ):
        if table not in {"ai_insights", "ai_command_executions"}:
            raise ValueError("Unsupported AI storage table.")
        url = self._url + "/rest/v1/" + table
        if query:
            url += "?" + urlencode(query)
        headers = api_key_headers(self._key)
        headers["Content-Type"] = "application/json"
        headers["Prefer"] = prefer
        body = json.dumps(record).encode("utf-8") if record is not None else None
        request = Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener(request, timeout=self._timeout) as response:
                payload = response.read()
        except HTTPError as error:
            if error.code == 409:
                raise AIRecommendationAlreadyHandled("AI recommendation was already handled.") from None
            raise RuntimeError("Supabase AI-insight storage is unavailable.") from None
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
        if prefer == "return=representation":
            try:
                rows = json.loads(payload or b"[]")
            except (TypeError, ValueError):
                raise RuntimeError("Supabase returned invalid AI execution data.") from None
            if not isinstance(rows, list):
                raise RuntimeError("Supabase returned invalid AI execution data.")
            return rows
        return None

    def save(
        self, *, analysis_type, result, sources, recommendations=None,
        sensor_snapshot=None, capture_id=None, captured_at=None,
    ):
        self._request("POST", record={
            "id": str(uuid.uuid4()),
            "analysis_type": analysis_type,
            "result": result,
            "source_files": sources,
            "recommendations": recommendations or [],
            "sensor_snapshot": sensor_snapshot,
            "capture_id": capture_id,
            "captured_at": captured_at,
        })

    def recent(self, limit: int = 10):
        return self._request("GET", query={
            "select": "id,analysis_type,created_at,result,source_files,recommendations,sensor_snapshot,capture_id,captured_at",
            "order": "created_at.desc",
            "limit": str(limit),
        })

    def get(self, insight_id: str):
        rows = self._request("GET", query={
            "select": "id,analysis_type,created_at,result,recommendations,sensor_snapshot,capture_id,captured_at",
            "id": "eq." + insight_id,
            "limit": "1",
        })
        return rows[0] if rows else None

    def claim_execution(self, *, insight_id, recommendation_index, recommendation, username):
        rows = self._request("POST", table="ai_command_executions", prefer="return=representation", record={
            "id": str(uuid.uuid4()),
            "insight_id": insight_id,
            "recommendation_index": recommendation_index,
            "device": recommendation["device"],
            "action": recommendation["action"],
            "duration_seconds": recommendation.get("duration_seconds"),
            "status": "claimed",
            "requested_by": username,
        })
        if len(rows) != 1:
            raise RuntimeError("Supabase did not confirm the AI command claim.")
        return rows[0]["id"]

    def finish_execution(self, execution_id, status):
        self._request(
            "PATCH", table="ai_command_executions",
            query={"id": "eq." + execution_id}, record={"status": status}
        )


class AIInsightService:
    def __init__(
        self, config, sensor_history, camera_metadata, camera_storage, insight_repository,
        *, retrieve_fn=None, client_factory=None, capture_sender=None, wait_seconds=3,
        capture_registry=None,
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
        self._capture_registry = capture_registry

    def recent(self, limit=10):
        return self.insight_repository.recent(limit)

    def recommendation(self, insight_id, index):
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < 3:
            return None
        insight = self.insight_repository.get(insight_id)
        if not insight:
            return None
        recommendations = insight.get("recommendations")
        if not isinstance(recommendations, list) or index >= len(recommendations):
            return None
        return recommendations[index]

    def claim_recommendation(self, insight_id, index, recommendation, username):
        return self.insight_repository.claim_execution(
            insight_id=insight_id,
            recommendation_index=index,
            recommendation=recommendation,
            username=username,
        )

    def finish_recommendation(self, execution_id, status):
        self.insight_repository.finish_execution(execution_id, status)

    def _retrieve(self, query):
        retrieve_fn = self._retrieve_fn
        if retrieve_fn is None:
            from rag_engine import retrieve as retrieve_fn
        passages = retrieve_fn(query, top_k=4)
        return passages

    def _generate(self, query, passages, image=None):
        try:
            client_factory = self._client_factory
            if client_factory is None:
                from openai import OpenAI
                client_factory = OpenAI
            client = client_factory(
                api_key=self.config["api_key"],
                base_url=self.config["base_url"],
                timeout=30,
                max_retries=2,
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
            messages = [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ]
            models = [self.config["model"]]
            fallback_model = self.config.get("fallback_model")
            if fallback_model and fallback_model != models[0]:
                models.append(fallback_model)
            response = None
            for model_index, model in enumerate(models):
                try:
                    response = client.chat.completions.create(
                        model=model,
                        messages=messages,
                        response_format={"type": "json_object"},
                        max_tokens=700,
                    )
                    break
                except Exception as error:
                    status = getattr(error, "status_code", None)
                    if model_index == 0 and len(models) > 1 and status == 503:
                        continue
                    if not isinstance(status, int) or not 100 <= status <= 599:
                        status = None
                    raise AIAnalysisStageError("provider", type(error).__name__, status) from None
            choice = response.choices[0]
            result = choice.message.content
            if getattr(choice, "finish_reason", None) in {"length", "max_tokens"}:
                raise AIAnalysisStageError("provider_response", "truncated")
        except AIAnalysisStageError:
            raise
        except Exception as error:
            # Provider exceptions can contain request metadata; keep logs and callers sanitized.
            if isinstance(error, AIAnalysisStageError):
                raise
            status = getattr(error, "status_code", None)
            if not isinstance(status, int) or not 100 <= status <= 599:
                status = None
            raise AIAnalysisStageError("provider", type(error).__name__, status) from None
        if not isinstance(result, str) or not result.strip():
            raise AIAnalysisStageError("provider_response", "empty") from None
        try:
            summary, recommendations = self._parse_result(result)
        except RuntimeError:
            raise AIAnalysisStageError("output_validation", "invalid_structured_output") from None
        sources = sorted({item.get("source_file", "unknown") for item in passages})
        return summary, sources, recommendations

    @staticmethod
    def _parse_result(raw_result):
        """Treat model output as untrusted; keep only a narrow proposal schema."""
        normalized = html.unescape(raw_result).strip() if isinstance(raw_result, str) else raw_result
        if isinstance(normalized, str):
            fenced = re.search(r"```(?:json)?\s*(.*?)\s*```", normalized, flags=re.IGNORECASE | re.DOTALL)
            if fenced:
                normalized = fenced.group(1).strip()
        try:
            payload = json.loads(normalized)
        except (TypeError, ValueError):
            if isinstance(normalized, str) and normalized.lstrip().startswith(("```", "{")):
                raise RuntimeError("AI provider returned incomplete structured output.") from None
            return raw_result.strip(), []
        if not isinstance(payload, dict) or not isinstance(payload.get("summary"), str):
            return raw_result.strip(), []
        accepted = []
        candidates = payload.get("recommendations", [])
        if isinstance(candidates, list):
            for item in candidates[:3]:
                if not isinstance(item, dict):
                    continue
                device = item.get("device")
                action = item.get("action")
                duration = item.get("duration_seconds")
                confidence = item.get("confidence")
                rationale = item.get("rationale")
                if not isinstance(device, str) or not isinstance(action, str):
                    continue
                if device not in _ALLOWED_DEVICES or action not in {"ON", "OFF"}:
                    continue
                if action == "ON" and (
                    not isinstance(duration, int) or isinstance(duration, bool) or not 1 <= duration <= 3600
                ):
                    continue
                if action == "OFF" and duration is not None:
                    continue
                if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not 0 <= confidence <= 1:
                    continue
                if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 500:
                    continue
                accepted.append({
                    "device": device,
                    "action": action,
                    "duration_seconds": duration,
                    "confidence": float(confidence),
                    "rationale": rationale.strip(),
                })
        return payload["summary"].strip() or "No concise summary was returned.", accepted

    def analyze_sensors(self):
        try:
            readings = self.sensor_history.recent(10)
        except Exception as error:
            raise AIAnalysisStageError("sensor_history", type(error).__name__) from None
        if not readings:
            raise AIAnalysisStageError("sensor_history", "empty")
        query = (
            "Assess these timestamped microgreen sensor readings. Identify recent patterns and conservative "
            "checks. Moisture is uncalibrated raw data unless the supplied sources say otherwise. Readings: "
            + json.dumps(readings, ensure_ascii=True)
        )
        try:
            passages = self._retrieve(query)
        except Exception as error:
            raise AIAnalysisStageError("rag_retrieval", type(error).__name__) from None
        result, sources, recommendations = self._generate(query, passages)
        try:
            self.insight_repository.save(
                analysis_type="sensor", result=result, sources=sources, recommendations=recommendations,
                sensor_snapshot=readings[0],
            )
        except Exception as error:
            raise AIAnalysisStageError("insight_persistence", type(error).__name__) from None
        return result

    def analyze_fresh_image(self):
        registry = self._capture_registry
        if registry is None:
            from camera_capture import capture_registry as registry
        capture = registry.create()
        request_id = capture["request_id"]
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
        try:
            self.camera_metadata.create_requested(capture_request)
        except Exception as error:
            registry.mark_failed(request_id, "Capture metadata could not be saved")
            raise AIAnalysisStageError("camera_metadata_create", type(error).__name__) from None
        sender = self._capture_sender
        if sender is None:
            from mqtt_client import send_camera_capture
            sender = send_camera_capture
        try:
            sender(request_id)
        except Exception as error:
            registry.mark_failed(request_id, "Camera request could not be sent")
            try:
                self.camera_metadata.update_status(capture_id, "failed")
            except Exception:
                pass
            raise AIAnalysisStageError("camera_command_publish", type(error).__name__) from None

        deadline = time.monotonic() + self.config["capture_timeout_seconds"]
        record = None
        while time.monotonic() < deadline:
            try:
                record = self.camera_metadata.get_by_request_id(request_id)
            except Exception as error:
                raise AIAnalysisStageError("camera_metadata_lookup", type(error).__name__) from None
            capture_state = registry.get(request_id)
            if (record and record.get("upload_status") in {"uploaded", "failed"}) or (
                capture_state and capture_state.get("status") == "failed"
            ):
                break
            time.sleep(min(self._wait_seconds, max(0, deadline - time.monotonic())))
        if not record or record.get("upload_status") != "uploaded":
            registry.mark_failed(request_id, "Camera did not upload an image before the request timed out")
            try:
                self.camera_metadata.update_status(capture_id, "failed")
            except Exception:
                pass
            raise AIAnalysisStageError("camera_upload", "not_uploaded") from None
        registry.mark_uploaded(request_id)
        storage = self.camera_storage
        try:
            image = storage.read_path(record["object_path"]) if hasattr(storage, "read_path") else storage.read(record["filename"])
        except Exception as error:
            raise AIAnalysisStageError("camera_image_read", type(error).__name__) from None
        try:
            readings = self.sensor_history.recent(1)
        except Exception as error:
            raise AIAnalysisStageError("sensor_history", type(error).__name__) from None
        query = (
            "Inspect this fresh microgreen canopy photograph. Describe visible evidence only; do not infer "
            "disease or food safety. Separate observations from hypotheses and give conservative inspections. "
            f"Latest sensor readings: {json.dumps(readings, ensure_ascii=True)}"
        )
        try:
            passages = self._retrieve(query)
        except Exception as error:
            raise AIAnalysisStageError("rag_retrieval", type(error).__name__) from None
        result, sources, recommendations = self._generate(query, passages, image=image)
        try:
            self.insight_repository.save(
                analysis_type="image", result=result, sources=sources, recommendations=recommendations,
                sensor_snapshot=readings[0] if readings else None,
                capture_id=record.get("capture_id"), captured_at=record.get("captured_at"),
            )
        except Exception as error:
            raise AIAnalysisStageError("insight_persistence", type(error).__name__) from None
        return result


def create_ai_service(settings, sensor_history, camera_metadata, camera_storage, capture_registry=None):
    if not settings.get("enable_ai_analysis"):
        return None
    repository = SupabaseAIInsightRepository(settings["supabase"])
    return AIInsightService(
        settings["ai"], sensor_history, camera_metadata, camera_storage, repository,
        wait_seconds=3, capture_registry=capture_registry,
    )
