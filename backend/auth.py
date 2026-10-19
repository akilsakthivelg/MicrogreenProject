"""Password verification, opaque sessions, CSRF state, and login throttling."""

from dataclasses import dataclass
import hashlib
import secrets
import threading
import time
from typing import Callable


class AuthDependencyUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class AuthSession:
    username: str
    role: str
    csrf_token: str
    expires_at: float


class LoginThrottle:
    def __init__(self, max_attempts: int, window_seconds: int):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        expired_before = now - self.window_seconds
        for key in list(self._attempts):
            recent = [stamp for stamp in self._attempts[key] if stamp > expired_before]
            if recent:
                self._attempts[key] = recent
            else:
                self._attempts.pop(key, None)

    def retry_after(self, key: str, now: float | None = None) -> int | None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._prune(now)
            attempts = self._attempts.get(key, [])
            if len(attempts) < self.max_attempts:
                return None
            return max(1, int(attempts[0] + self.window_seconds - now))

    def failed(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._prune(now)
            if key not in self._attempts and len(self._attempts) >= 10000:
                self._attempts.pop(next(iter(self._attempts)))
            self._attempts.setdefault(key, []).append(now)

    def succeeded(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


class AuthManager:
    def __init__(
        self,
        username: str,
        password_hash: str,
        role: str,
        session_ttl_seconds: int,
        max_login_attempts: int,
        login_window_seconds: int,
        password_verifier: Callable[[str, str], bool] | None = None,
    ):
        self.username = username
        self.password_hash = password_hash
        self.role = role
        self.session_ttl_seconds = session_ttl_seconds
        self.password_verifier = password_verifier
        self.sessions: dict[bytes, AuthSession] = {}
        self.preauth_csrf: dict[bytes, float] = {}
        self.throttle = LoginThrottle(max_login_attempts, login_window_seconds)

    @staticmethod
    def _digest(value: str) -> bytes:
        return hashlib.sha256(value.encode("utf-8")).digest()

    def issue_preauth_csrf(self, now: float | None = None) -> str:
        now = time.monotonic() if now is None else now
        self._prune(now)
        if len(self.preauth_csrf) >= 10000:
            self.preauth_csrf.pop(next(iter(self.preauth_csrf)))
        token = secrets.token_urlsafe(32)
        self.preauth_csrf[self._digest(token)] = now + self.session_ttl_seconds
        return token

    def consume_preauth_csrf(self, cookie_token: str | None, header_token: str | None) -> bool:
        if not cookie_token or not header_token or not secrets.compare_digest(cookie_token, header_token):
            return False
        expiry = self.preauth_csrf.pop(self._digest(cookie_token), None)
        return expiry is not None and expiry > time.monotonic()

    def create_session(self, old_token: str | None = None, now: float | None = None) -> tuple[str, AuthSession]:
        now = time.monotonic() if now is None else now
        self._prune(now)
        if old_token:
            self.revoke(old_token)
        if len(self.sessions) >= 10000:
            self.sessions.pop(next(iter(self.sessions)))
        token = secrets.token_urlsafe(32)
        session = AuthSession(
            username=self.username,
            role=self.role,
            csrf_token=secrets.token_urlsafe(32),
            expires_at=now + self.session_ttl_seconds,
        )
        self.sessions[self._digest(token)] = session
        return token, session

    def authenticate(self, token: str | None, now: float | None = None) -> AuthSession | None:
        if not token:
            return None
        now = time.monotonic() if now is None else now
        digest = self._digest(token)
        session = self.sessions.get(digest)
        if session is None:
            return None
        if session.expires_at <= now:
            self.sessions.pop(digest, None)
            return None
        return session

    def revoke(self, token: str | None) -> None:
        if token:
            self.sessions.pop(self._digest(token), None)

    @staticmethod
    def csrf_is_valid(session: AuthSession, cookie_token: str | None, header_token: str | None) -> bool:
        if not cookie_token or not header_token:
            return False
        return (
            secrets.compare_digest(cookie_token, header_token)
            and secrets.compare_digest(session.csrf_token, header_token)
        )

    def _verify_argon2id(self, candidate: str) -> bool:
        try:
            from argon2 import PasswordHasher
            from argon2.exceptions import VerificationError
        except ImportError as exc:
            raise AuthDependencyUnavailable("Password verification dependency is unavailable.") from exc
        try:
            return PasswordHasher().verify(self.password_hash, candidate)
        except VerificationError:
            return False

    def verify_credentials(self, username: str, password: str) -> bool:
        username_matches = secrets.compare_digest(username.encode("utf-8"), self.username.encode("utf-8"))
        password_matches = (
            self.password_verifier(self.password_hash, password)
            if self.password_verifier is not None
            else self._verify_argon2id(password)
        )
        return username_matches and password_matches

    def _prune(self, now: float) -> None:
        self.preauth_csrf = {token: expiry for token, expiry in self.preauth_csrf.items() if expiry > now}
        self.sessions = {token: session for token, session in self.sessions.items() if session.expires_at > now}
