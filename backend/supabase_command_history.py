"""Private Supabase persistence for manually requested device commands."""

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from supabase_auth import api_key_headers


class SupabaseCommandHistory:
    def __init__(self, config: dict, opener=urlopen):
        self._url = config["url"].rstrip("/")
        self._key = config["service_role_key"]
        self._timeout = config["timeout_seconds"]
        self._opener = opener

    def _request(self, method: str, *, query: dict | None = None, record: dict | None = None):
        url = self._url + "/rest/v1/command_history"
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
            # Do not expose HTTP exception text, which can include request details.
            raise RuntimeError("Supabase command-history request failed.") from None
        if method == "GET":
            try:
                rows = json.loads(payload or b"[]")
            except (TypeError, ValueError):
                raise RuntimeError("Supabase returned invalid command-history data.") from None
            if not isinstance(rows, list):
                raise RuntimeError("Supabase returned invalid command-history data.")
            return rows
        return None

    def save(self, device: str, action: str, duration: int | None, source: str = "manual"):
        self._request("POST", record={
            "device": device,
            "action": action,
            "duration": duration,
            "source": source,
        })

    def recent(self, limit: int = 100) -> list[dict]:
        return self._request("GET", query={
            "select": "id,timestamp,device,action,duration,source",
            "order": "timestamp.desc",
            "limit": str(limit),
        })


def create_command_history(settings: dict):
    if settings.get("enable_supabase_command_history"):
        return SupabaseCommandHistory(settings["supabase"])
    return None
