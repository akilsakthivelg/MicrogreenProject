"""Authentication and process-local throttling for ESP32-CAM uploads."""

import secrets
import threading
import time


class CameraUploadAuthenticator:
    """Validate one dedicated device token and throttle attempts per client."""

    def __init__(self, token: str | None, max_attempts: int, window_seconds: int):
        self._token = token
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def authenticate(self, client_key: str, candidate: str | None) -> tuple[str, int | None]:
        if not self._token:
            return "unconfigured", None

        now = time.monotonic()
        with self._lock:
            cutoff = now - self.window_seconds
            for key in list(self._attempts):
                recent = [stamp for stamp in self._attempts[key] if stamp > cutoff]
                if recent:
                    self._attempts[key] = recent
                else:
                    self._attempts.pop(key, None)

            attempts = self._attempts.get(client_key, [])
            if len(attempts) >= self.max_attempts:
                return "limited", max(1, int(attempts[0] + self.window_seconds - now))
            if client_key not in self._attempts and len(self._attempts) >= 10000:
                self._attempts.pop(next(iter(self._attempts)))
            self._attempts.setdefault(client_key, []).append(now)

        if not candidate or len(candidate) > 256:
            return "invalid", None
        valid = secrets.compare_digest(candidate.encode("utf-8"), self._token.encode("utf-8"))
        return ("valid", None) if valid else ("invalid", None)
