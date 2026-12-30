"""Who is listening on what, and whether a service answers."""

from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import threading
import time
from dataclasses import dataclass

import psutil

from .redact import scrub


@dataclass(frozen=True)
class Listener:
    ip: str
    port: int
    pid: int | None


_cache: tuple[float, list[Listener]] = (0.0, [])
_cache_lock = threading.Lock()


def listeners(max_age: float = 0.2) -> list[Listener]:
    """Every listening TCP socket on the machine, briefly cached."""
    global _cache
    with _cache_lock:
        if time.monotonic() - _cache[0] > max_age:
            found = [Listener(c.laddr.ip, c.laddr.port, c.pid)
                     for c in psutil.net_connections("tcp") if c.status == psutil.CONN_LISTEN]
            _cache = (time.monotonic(), found)
        return _cache[1]


def listening_in(pids: list[int]) -> list[Listener]:
    wanted = set(pids)
    return [item for item in listeners() if item.pid in wanted]


def probe_hosts(found: list[Listener]) -> list[str]:
    """Loopback addresses that reach these listeners.

    Vite and recent Node versions often bind only ::1, so the address the
    listener actually reports is used instead of assuming 127.0.0.1.
    """
    hosts: list[str] = []
    for item in found:
        address = ipaddress.ip_address(item.ip.split("%")[0])
        if address.is_unspecified:
            options = ["127.0.0.1"] if address.version == 4 else ["::1", "127.0.0.1"]
        elif address.is_loopback:
            options = [str(address)]
        else:
            options = []
        hosts += [h for h in options if h not in hosts]
    return hosts


def probe_tcp(host: str, port: int, timeout: float = 2) -> tuple[bool, str]:
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True, "accepted a connection"
    except OSError as error:
        return False, f"refused a connection ({error.strerror or error})"


def probe_http(host: str, port: int, path: str, timeout: float = 4) -> tuple[bool, str]:
    """One request, no redirects followed.

    With an explicit path the answer must be 2xx or 3xx. Without one, any
    answer below 500 counts: many APIs return 404 for "/" and are fine.
    """
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path or "/", headers={"Host": f"localhost:{port}", "Accept": "*/*", "Connection": "close"})
        status = conn.getresponse().status
    except (OSError, http.client.HTTPException) as error:
        return False, f"didn't answer ({type(error).__name__})"
    finally:
        conn.close()
    good = status < 400 if path else status < 500
    return good, f"answered {status} for {path or '/'}"


def port_reserved_by_windows(port: int) -> bool:
    """Hyper-V and WSL reserve port ranges that nothing may bind."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except PermissionError:
            return True
        except OSError:
            return False
    return False


def describe_owner(port: int, root: str | None = None) -> dict | None:
    """Evidence about the process on a port. Read-only, best effort."""
    match = next((item for item in listeners() if item.port == port), None)
    if not match:
        return None
    info = {"port": port, "pid": match.pid, "name": None, "cwd": None, "command": None, "likely": False}
    if not match.pid:
        return info
    try:
        process = psutil.Process(match.pid)
        info["name"] = process.name()
        try:
            info["command"] = scrub(" ".join(process.cmdline()))[:400] or None
        except (psutil.Error, OSError):
            pass
        try:
            info["cwd"] = process.cwd()
        except (psutil.Error, OSError):
            pass
    except (psutil.Error, OSError):
        return info
    if root:
        base = os.path.normcase(os.path.normpath(root))
        cwd = os.path.normcase(os.path.normpath(info["cwd"])) if info["cwd"] else ""
        command = os.path.normcase(info["command"] or "")
        info["likely"] = cwd == base or cwd.startswith(base + os.sep) or (base + os.sep) in command
    return info
