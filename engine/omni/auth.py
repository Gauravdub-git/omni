"""One-time launcher tokens and tab sessions. Both live only in memory."""

from __future__ import annotations

import hashlib
import secrets
import threading
import time

TOKEN_SECONDS = 60
SESSION_IDLE_SECONDS = 24 * 3600


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Sessions:
    def __init__(self):
        self._lock = threading.Lock()
        self._tokens: dict[str, float] = {}
        self._sessions: dict[str, float] = {}

    def issue_token(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            now = time.monotonic()
            self._tokens = {k: v for k, v in self._tokens.items() if v > now}
            self._tokens[_digest(token)] = now + TOKEN_SECONDS
        return token

    def exchange(self, token: str) -> str | None:
        """Swap a launcher token for a session. Each token works once."""
        with self._lock:
            expires = self._tokens.pop(_digest(token), 0)
            if expires <= time.monotonic():
                return None
            session = secrets.token_urlsafe(32)
            self._sessions[_digest(session)] = time.monotonic() + SESSION_IDLE_SECONDS
            return session

    def check(self, session: str) -> bool:
        key = _digest(session)
        with self._lock:
            now = time.monotonic()
            if self._sessions.get(key, 0) <= now:
                self._sessions.pop(key, None)
                return False
            self._sessions[key] = now + SESSION_IDLE_SECONDS
            return True
