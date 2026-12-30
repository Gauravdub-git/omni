"""What the shortcut runs: start or reuse the engine, then open the dashboard.

``python -m omni.launcher``           open the dashboard
``python -m omni.launcher --quit``    stop everything and close Omni
``python -m omni.launcher --status``  print what is running
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import win32api
import win32con

from . import control, paths


def _tell(message: str) -> None:
    if sys.stdout and sys.stdout.isatty():
        print(message)
    else:
        win32api.MessageBox(0, message, "Omni", win32con.MB_ICONWARNING | win32con.MB_SETFOREGROUND)


def _start_engine() -> subprocess.Popen:
    python = Path(sys.executable).with_name("pythonw.exe")
    env = {**os.environ, "PYTHONPATH": str(paths.HOME / "engine"), "PYTHONUTF8": "1"}
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    options = dict(cwd=str(paths.HOME), env=env, close_fds=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    command = [str(python), "-m", "omni.server"]
    try:
        # Leave any job the launcher was started in, so closing that can't close Omni.
        return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
    except PermissionError:
        return subprocess.Popen(command, creationflags=flags, **options)


def open_dashboard(show: bool = True) -> int:
    paths.ensure()
    reply = control.ask("open")
    if not reply:
        engine = _start_engine()
        deadline = time.monotonic() + 45
        while not reply and time.monotonic() < deadline:
            time.sleep(0.15)
            reply = control.ask("open", timeout=2)
            if not reply and engine.poll() not in (None, 3):
                break
    if not reply or "token" not in reply:
        _tell(f"Omni couldn't start.\n\nDetails are in:\n{paths.ENGINE_LOG}")
        return 1
    url = f"http://127.0.0.1:{reply['port']}/#token={reply['token']}"
    if show:
        os.startfile(url)
    else:
        print(url)
    return 0


def main() -> int:
    arguments = set(sys.argv[1:])
    if "--quit" in arguments:
        if not control.ask("quit"):
            _tell("Omni isn't running.")
        return 0
    if "--status" in arguments:
        print(json.dumps(control.ask("status") or {"running": False}, indent=2))
        return 0
    return open_dashboard(show="--print-url" not in arguments)


if __name__ == "__main__":
    sys.exit(main())
