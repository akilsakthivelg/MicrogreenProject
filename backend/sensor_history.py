"""Private Supabase persistence for sensor readings."""

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from supabase_auth import api_key_headers


class SupabaseSensorHistory:
    def __init__(self, config: dict, opener=urlopen):
        self._url = config["url"].rstrip("/")
        self._key = config["service_role_key"]
        self._timeout = config["timeout_seconds"]
        self._opener = opener

    def _request(self, method: str, *, query: dict | None = None, record: dict | None = None):
        url = self._url + "/rest/v1/sensor_history"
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
        except Exception as exc:
            # Do not include exception text: HTTP client errors can contain request details.
            raise RuntimeError("Supabase sensor-history request failed.") from None
        if method == "GET":
            try:
                rows = json.loads(payload or b"[]")
            except (TypeError, ValueError):
                raise RuntimeError("Supabase returned invalid sensor-history data.") from None
            if not isinstance(rows, list):
                raise RuntimeError("Supabase returned invalid sensor-history data.")
            return rows
        return None

    def save(self, temperature, humidity, moisture):
        self._request("POST", record={
            "temperature": temperature,
            "humidity": humidity,
            "moisture": moisture,
        })

    def recent(self, limit: int = 10) -> list[dict]:
        return self._request("GET", query={
            "select": "id,timestamp,temperature,humidity,moisture",
            "order": "timestamp.desc",
            "limit": str(limit),
        })


def create_sensor_history(settings: dict):
    if settings.get("enable_supabase_sensor_history"):
        return SupabaseSensorHistory(settings["supabase"])
    return None
