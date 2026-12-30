"""A picture of each project's website, for its card.

Taken after a start, by the Edge or Chrome already on this PC: no window, a throwaway
profile (so it's signed in to nothing), and only for addresses on this computer.
Pictures stay in ``data/pictures`` and never leave it.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import net
from .models import loopback_url
from .winproc import ManagedProcess

log = logging.getLogger("omni.pictures")

WIDTH, HEIGHT = 1280, 800
SETTLE_SECONDS = 2.5     # a dev server answers before its page is worth looking at
LIMIT_SECONDS = 45
BLANK_BYTES = 6_000      # an empty page of this size compresses to less


def find_browser() -> str | None:
    """Edge comes with Windows; Chrome does as well."""
    places = [os.environ.get(name) for name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for tail in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
        for place in places:
            if place and os.path.isfile(path := os.path.join(place, tail)):
                return path
    return None


class Pictures:
    def __init__(self, folder: Path, wanted: Callable[[], bool], still_up: Callable[[str], bool],
                 taken: Callable[[str], None]):
        self.folder, self._wanted, self._still_up, self._taken = folder, wanted, still_up, taken
        self._queue: queue.Queue[tuple[str, str] | None] = queue.Queue()
        self._waiting: set[str] = set()
        self._lock = threading.Lock()
        self._process: ManagedProcess | None = None
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None
        for left in folder.glob(".*-*"):  # a browser profile from a start that was cut short
            shutil.rmtree(left, ignore_errors=True)

    def file(self, project_id: str) -> Path | None:
        if not re.fullmatch(r"[0-9a-f]{6,32}", project_id):
            return None
        path = self.folder / f"{project_id}.png"
        return path if path.is_file() else None

    def stamp(self, project_id: str) -> int | None:
        """Changes whenever the picture does; None when there isn't one."""
        path = self.file(project_id)
        try:
            return int(path.stat().st_mtime * 1000) if path else None
        except OSError:
            return None

    def ask(self, project_id: str, url: str | None) -> bool:
        """Queue one picture. Pictures are taken one at a time, so starting a workspace stays light."""
        if not url or self._closed.is_set() or not self._wanted():
            return False
        with self._lock:
            if project_id in self._waiting:
                return True
            self._waiting.add(project_id)
            if not self._thread:
                self._thread = threading.Thread(target=self._work, name="pictures", daemon=True)
                self._thread.start()
        self._queue.put((project_id, url))
        return True

    def forget(self, project_id: str) -> None:
        if path := self.file(project_id):
            path.unlink(missing_ok=True)

    def clear(self) -> None:
        for path in self.folder.glob("*.png"):
            path.unlink(missing_ok=True)

    def close(self) -> None:
        self._closed.set()
        self._queue.put(None)
        self._end(self._process)

    # -- taking one ----------------------------------------------------------

    def _work(self) -> None:
        while (item := self._queue.get()) is not None and not self._closed.is_set():
            project_id, url = item
            try:
                self._closed.wait(SETTLE_SECONDS)
                with self._lock:
                    self._waiting.discard(project_id)
                if self._closed.is_set() or not self._wanted() or not self._still_up(project_id):
                    continue
                if self.take(project_id, url):
                    self._taken(project_id)
            except Exception:
                log.exception("No picture of %s", url)

    def take(self, project_id: str, url: str) -> bool:
        browser = find_browser()
        if not browser or not self._answers(url):
            return False
        self.folder.mkdir(parents=True, exist_ok=True)
        work = self.folder / f".{project_id}-{time.monotonic_ns()}"
        work.mkdir()
        shot = work / "page.png"
        try:
            command = subprocess.list2cmdline(
                [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--mute-audio", "--no-first-run",
                 "--no-default-browser-check", "--disable-extensions", "--disable-sync", "--disable-background-networking",
                 "--force-dark-mode", f"--user-data-dir={work / 'profile'}", f"--window-size={WIDTH},{HEIGHT}",
                 "--virtual-time-budget=8000", f"--screenshot={shot}", loopback_url(url)])
            # In a job of its own, like a service, so ending it can only ever reach this browser and its helpers.
            self._process = process = ManagedProcess(command, str(self.folder), dict(os.environ), browser)
            os.close(process.stdout)
            os.close(process.stderr)
            try:
                if not process.wait(LIMIT_SECONDS):
                    log.info("The browser took too long to draw %s", url)
                    return False
            finally:
                self._end(process)
            # The project may have been stopped or have died while the page was being drawn.
            if not shot.is_file() or shot.stat().st_size < BLANK_BYTES or not self._still_up(project_id):
                return False
            os.replace(shot, self.folder / f"{project_id}.png")
            return True
        finally:
            self._process = None
            for _ in range(10):
                shutil.rmtree(work, ignore_errors=True)
                if not work.exists():
                    break
                time.sleep(0.3)  # the browser lets go of its profile a moment after it exits

    @staticmethod
    def _answers(url: str) -> bool:
        """An error page isn't worth a picture."""
        parts = urlsplit(url)
        port = parts.port or 80
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        return any(net.probe_http(host, port, path)[0] for host in ("127.0.0.1", "::1"))

    @staticmethod
    def _end(process: ManagedProcess | None) -> None:
        """End the browser Omni started, with its helpers."""
        if process:
            process.terminate()
            process.close()
