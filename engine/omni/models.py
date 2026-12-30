"""The project definition: one schema for the dashboard, the database and omni.yaml."""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
SECRET_NAME = re.compile(
    r"(SECRET|TOKEN|PASSW|PWD|API_?KEY|PRIVATE|CREDENTIAL|ACCESS_?KEY|CONNECTION_?STR|DSN|_KEY$)", re.I)
# Setting these through an env file could silently swap the chosen interpreter.
RESERVED_ENV = {"PATH", "PATHEXT", "COMSPEC", "SYSTEMROOT", "WINDIR", "VIRTUAL_ENV", "PYTHONHOME"}


# Browsers refuse to open these (the "unsafe ports" list), so nothing a person
# should open in a browser may use them.
BROWSER_BLOCKED_PORTS = {1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000, 6566, *range(6665, 6670), 6679, 6697, 10080}


def loopback_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        raise ValueError("This isn't a valid web address.") from None
    if parts.scheme not in ("http", "https") or parts.hostname not in LOOPBACK_HOSTS:
        raise ValueError("Use an address on this computer, such as http://localhost:5173.")
    if parts.username or parts.password:
        raise ValueError("Leave usernames and passwords out of the address.")
    return value


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Readiness(Strict):
    """How Omni decides a service is ready.

    auto: HTTP when a port is set, otherwise just "still running".
    exit: a one-off task that must finish successfully, such as a migration.
    """

    type: Literal["auto", "http", "tcp", "none", "exit"] = "auto"
    path: str = ""
    timeout: int = Field(60, ge=1, le=1800)

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        v = v.strip()
        if v and (not v.startswith("/") or re.search(r"[\s\x00-\x1f]", v)):
            raise ValueError("Start the path with a slash, such as /health.")
        return v


class StopPolicy(Strict):
    method: Literal["auto", "ctrl_c", "ctrl_break", "http", "kill"] = "auto"
    url: str | None = None
    grace: int = Field(10, ge=0, le=300)

    _url = field_validator("url")(loopback_url)

    @model_validator(mode="after")
    def _needs_url(self):
        if self.method == "http" and not self.url:
            raise ValueError("Add the shutdown address to call.")
        return self


class RestartPolicy(Strict):
    enabled: bool = False
    max_attempts: int = Field(3, ge=1, le=20)
    window_minutes: int = Field(10, ge=1, le=1440)


class Service(Strict):
    name: str
    runner: Literal["python", "node", "npm", "executable"]
    target: str = Field(min_length=1, max_length=1000)
    module: bool = False
    package_manager: Literal["npm", "pnpm", "yarn"] = "npm"
    args: list[str] = Field(default_factory=list, max_length=100)
    cwd: str = "."
    runtime: str | None = None
    env_file: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    depends_on: list[str] = Field(default_factory=list)
    port: int | None = Field(None, ge=1, le=65535)
    color: bool = True
    readiness: Readiness = Field(default_factory=Readiness)
    stop: StopPolicy = Field(default_factory=StopPolicy)
    restart: RestartPolicy = Field(default_factory=RestartPolicy)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9 _-]{0,38}[A-Za-z0-9])?", v):
            raise ValueError("Use 1 to 40 letters, numbers, spaces, dashes or underscores.")
        return v

    @field_validator("target")
    @classmethod
    def _target(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Say what to run.")
        if "\0" in v or "\n" in v:
            raise ValueError("This can't contain line breaks.")
        return v

    @field_validator("cwd")
    @classmethod
    def _cwd(cls, v: str) -> str:
        if "\0" in v or "\n" in v:
            raise ValueError("This can't contain line breaks.")
        return v.strip() or "."

    @field_validator("args")
    @classmethod
    def _args(cls, v: list[str]) -> list[str]:
        if any("\0" in a or "\n" in a for a in v):
            raise ValueError("Arguments can't contain line breaks.")
        return v

    @field_validator("runtime", "env_file")
    @classmethod
    def _blank(cls, v: str | None) -> str | None:
        return (v or "").strip() or None

    @field_validator("env")
    @classmethod
    def _env(cls, v: dict[str, str]) -> dict[str, str]:
        seen = set()
        for key, value in v.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_().]*", key):
                raise ValueError(f"'{key}' isn't a valid variable name.")
            if key.upper() in RESERVED_ENV:
                raise ValueError(f"{key} is set by Omni from the runtime you chose.")
            if key.upper() in seen:
                raise ValueError(f"{key} is listed twice.")
            if "\0" in value:
                raise ValueError(f"{key} has an invalid value.")
            seen.add(key.upper())
        return v

    @model_validator(mode="after")
    def _consistent(self):
        if self.runner == "python" and not self.runtime:
            raise ValueError("Choose a Python interpreter or virtual environment.")
        if self.readiness.type in ("http", "tcp") and not self.port:
            raise ValueError("Add a port so Omni can check that the service is ready.")
        return self

    @property
    def probe(self) -> str:
        if self.readiness.type == "auto":
            return "http" if self.port else "none"
        return self.readiness.type


class Definition(Strict):
    schema_version: Literal[1] = SCHEMA_VERSION
    name: str = Field(min_length=1, max_length=80)
    url: str | None = None
    open_browser: bool = True
    open_editor: bool = False
    services: list[Service] = Field(min_length=1, max_length=30)

    _url = field_validator("url")(loopback_url)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Give the project a name.")
        return v

    @model_validator(mode="after")
    def _graph(self):
        names = [s.name for s in self.services]
        if len({n.lower() for n in names}) != len(names):
            raise ValueError("Two services have the same name.")
        ports = [s.port for s in self.services if s.port]
        if len(set(ports)) != len(ports):
            raise ValueError("Two services use the same port.")
        for s in self.services:
            for dep in s.depends_on:
                if dep == s.name:
                    raise ValueError(f"{s.name} can't wait for itself.")
                if dep not in names:
                    raise ValueError(f"{s.name} waits for '{dep}', which isn't a service in this project.")
        self.ordered()
        return self

    def ordered(self) -> list[Service]:
        """Services with prerequisites first. Raises on a cycle."""
        left, done, out = list(self.services), set(), []
        while left:
            ready = [s for s in left if set(s.depends_on) <= done]
            if not ready:
                raise ValueError("These services wait for each other in a circle: "
                                 + ", ".join(s.name for s in left) + ".")
            out += ready
            done |= {s.name for s in ready}
            left = [s for s in left if s.name not in done]
        return out

    def service(self, name: str) -> Service:
        return next(s for s in self.services if s.name == name)


class ScheduleIn(Strict):
    target_type: Literal["project", "workspace"]
    target_id: str
    action: Literal["start", "stop"]
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[int] = Field(min_length=1, max_length=7)
    enabled: bool = True

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d < 0 or d > 6 for d in v):
            raise ValueError("Days run from 0 (Monday) to 6 (Sunday).")
        return sorted(set(v))


class WorkspaceIn(Strict):
    name: str = Field(min_length=1, max_length=60)
    project_ids: list[str] = Field(default_factory=list, max_length=100)


class SettingsIn(Strict):
    port: int | None = Field(None, ge=1024, le=65535)
    editor_path: str | None = None
    disk_logs: bool | None = None
    share_packages: bool | None = None
    pictures: bool | None = None

    @field_validator("port")
    @classmethod
    def _port(cls, v: int | None) -> int | None:
        if v in BROWSER_BLOCKED_PORTS:
            raise ValueError(f"Browsers refuse to open port {v}. Choose another.")
        return v
