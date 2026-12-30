"""Keep obvious secrets out of logs, history and the dashboard."""

from __future__ import annotations

import re

from .models import SECRET_NAME

MASK = "••••••"
_URL_LOGIN = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]*:)[^\s@/]+(@)", re.I)
_ASSIGNED = re.compile(
    r"((?:--?|\b)[\w-]*(?:secret|token|password|passwd|pwd|api[_-]?key)[\w-]*[=\s:]\s*)([^\s&\"']{6,})", re.I)


def scrub(text: str) -> str:
    """Mask credentials recognisable by shape alone (used for command lines)."""
    return _ASSIGNED.sub(rf"\1{MASK}", _URL_LOGIN.sub(rf"\1{MASK}\2", text))


class Redactor:
    """Masks the values a service was actually given."""

    def __init__(self, env: dict[str, str]):
        values = {v for k, v in env.items() if len(v) >= 6 and SECRET_NAME.search(k)}
        for value in env.values():
            login = re.search(r"://[^\s:/@]*:([^\s@/]{4,})@", value)
            if login:
                values.add(login.group(1))
        ordered = sorted(values, key=len, reverse=True)
        self._pattern = re.compile("|".join(map(re.escape, ordered))) if ordered else None

    def __call__(self, text: str) -> str:
        if self._pattern:
            text = self._pattern.sub(MASK, text)
        return _URL_LOGIN.sub(rf"\1{MASK}\2", text) if "://" in text else text
