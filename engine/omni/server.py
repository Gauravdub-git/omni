"""The engine process: one per Windows user. Run with ``python -m omni.server``."""

from __future__ import annotations

import logging
import logging.handlers
import mimetypes
import socket
import sys
import threading

import uvicorn

from . import __version__, net, paths
from .api import create_app
from .auth import Sessions
from .control import ControlServer, acquire_single_instance
from .coordinator import Coordinator
from .db import Database
from .events import Hub
from .models import BROWSER_BLOCKED_PORTS

log = logging.getLogger("omni")


def _configure_logging() -> None:
    handler = logging.handlers.RotatingFileHandler(paths.ENGINE_LOG, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr:
        root.addHandler(logging.StreamHandler())
    threading.excepthook = lambda a: log.error("Thread %s failed", a.thread.name if a.thread else "?",
                                               exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def _bind(preferred: int) -> tuple[socket.socket, str | None]:
    """Claim a loopback port exclusively, moving to the next free one if needed."""
    for port in range(preferred, min(preferred + 30, 65536)):
        if port in BROWSER_BLOCKED_PORTS:
            continue
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            sock.close()
            continue
        if port == preferred:
            return sock, None
        owner = net.describe_owner(preferred)
        who = (owner or {}).get("name") or "another program"
        return sock, f"Port {preferred} is in use by {who}, so Omni is on port {port} this time."
    raise RuntimeError(f"No free port was found from {preferred} upwards.")


def main() -> int:
    paths.ensure()
    _configure_logging()
    mutex = acquire_single_instance()
    if not mutex:
        log.info("Omni is already running")
        return 3
    # Windows' registry can map .js to text/plain, which browsers refuse to run.
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    mimetypes.add_type("image/svg+xml", ".svg")
    mimetypes.add_type("font/woff2", ".woff2")
    try:
        db = Database(paths.DB_FILE, paths.BACKUPS)
        sock, notice = _bind(int(db.setting("port", paths.DEFAULT_PORT)))
        port = sock.getsockname()[1]
        hub, sessions = Hub(), Sessions()
        coordinator = Coordinator(db, hub, paths.LOGS, port)
        server: uvicorn.Server

        def quit_engine() -> None:
            threading.Timer(0.3, lambda: setattr(server, "should_exit", True)).start()

        app = create_app(db, hub, coordinator, sessions, port, quit_engine, notice)
        server = uvicorn.Server(uvicorn.Config(
            app, loop="asyncio", log_config=None, access_log=False, timeout_graceful_shutdown=2,
            server_header=False, ws_max_size=4096))

        def control(message: dict) -> dict:
            if message["command"] == "open":
                return {"port": port, "token": sessions.issue_token()}
            if message["command"] == "status":
                return {"port": port, "version": __version__, "active": coordinator.active_projects()}
            if message["command"] == "quit":
                quit_engine()
                return {"ok": True}
            return {"error": "unknown"}

        sock.listen(128)
        ControlServer(control)
        log.info("Omni %s on http://127.0.0.1:%s", __version__, port)
        server.run(sockets=[sock])
        db.close()
        log.info("Omni closed")
        return 0
    except Exception:
        log.exception("Omni couldn't start")
        return 1


if __name__ == "__main__":
    sys.exit(main())
