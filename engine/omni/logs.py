"""Service output: live tail in memory, rotating files on disk, batches to the browser.

Reader threads only ever append to bounded structures, so a slow browser or a
stuck disk can never block a service that is writing output.
"""

from __future__ import annotations

import codecs
import os
import queue
import re
import shutil
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable

MAX_LINES = 2000
MAX_BYTES = 1024 * 1024
MAX_RECORD = 8192
MAX_BATCH = 1000
FILE_BYTES = 5 * 1024 * 1024
FILE_BACKUPS = 3
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
# Colour codes survive to the browser; cursor movement, screen clearing and
# title changes would scramble a shared log view, so they are dropped.
_NOT_COLOUR = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-ln-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\^_])|[\x00-\x08\x0b\x0c\x0e-\x1a\x7f]")


def service_folder(root: Path, project_id: str, service: str) -> Path:
    return root / project_id / ("svc-" + re.sub(r"[^a-z0-9_-]", "_", service.lower()))


class DiskWriter:
    """One thread writes every log file, fed by a bounded queue."""

    def __init__(self):
        self._queue: queue.Queue = queue.Queue(maxsize=20_000)
        self._files: dict[Path, object] = {}
        self._dropped: dict[Path, int] = {}
        threading.Thread(target=self._run, name="log-writer", daemon=True).start()

    def write(self, folder: Path, line: str) -> None:
        try:
            self._queue.put_nowait(("line", folder, line))
        except queue.Full:
            self._dropped[folder] = self._dropped.get(folder, 0) + 1

    def _command(self, kind: str, folder: Path | None) -> None:
        done = threading.Event()
        self._queue.put((kind, folder, done))
        done.wait(10)

    def flush(self) -> None:
        self._command("flush", None)

    def clear(self, folder: Path) -> None:
        """Close and delete the log files under a folder."""
        self._command("clear", folder)

    def _open(self, folder: Path):
        handle = self._files.get(folder)
        if handle is None:
            folder.mkdir(parents=True, exist_ok=True)
            handle = self._files[folder] = open(folder / "current.log", "a", encoding="utf-8", newline="\n")
        if handle.tell() >= FILE_BYTES:
            handle.close()
            (folder / f"{FILE_BACKUPS}.log").unlink(missing_ok=True)
            for n in range(FILE_BACKUPS - 1, 0, -1):
                if (folder / f"{n}.log").exists():
                    os.replace(folder / f"{n}.log", folder / f"{n + 1}.log")
            os.replace(folder / "current.log", folder / "1.log")
            handle = self._files[folder] = open(folder / "current.log", "a", encoding="utf-8", newline="\n")
        return handle

    def _run(self) -> None:
        while True:
            kind, folder, payload = self._queue.get()
            try:
                if kind == "line":
                    handle = self._open(folder)
                    missed = self._dropped.pop(folder, 0)
                    if missed:
                        handle.write(f"{datetime.now().isoformat(timespec='milliseconds')}\tomni\t"
                                     f"{missed} lines were not saved because output came too fast.\n")
                    handle.write(payload + "\n")
                elif kind == "clear":
                    for path in [p for p in self._files if p == folder or folder in p.parents]:
                        self._files.pop(path).close()
                    shutil.rmtree(folder, ignore_errors=True)
                if kind != "line" or self._queue.empty():
                    for handle in self._files.values():
                        handle.flush()
            except OSError:
                self._files.pop(folder, None)  # disk trouble must never stop the drain
            finally:
                if isinstance(payload, threading.Event):
                    payload.set()


def read_run(folder: Path, run_id: int, limit: int = MAX_LINES) -> list[dict]:
    """The saved output of one earlier run."""
    out: deque = deque(maxlen=limit)
    inside, number = False, 0
    names = [f"{n}.log" for n in range(FILE_BACKUPS, 0, -1)] + ["current.log"]
    for name in names:
        try:
            handle = open(folder / name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with handle:
            for raw in handle:
                parts = raw.rstrip("\n").split("\t", 2)
                if len(parts) != 3:
                    continue
                stamp, stream, text = parts
                if stream == "run":
                    inside = text == f"run {run_id}"
                elif inside:
                    number += 1
                    try:
                        ts = datetime.fromisoformat(stamp).timestamp()
                    except ValueError:
                        ts = 0
                    out.append({"n": number, "t": ts, "s": stream, "x": text})
    return list(out)


class ServiceLog:
    """Output of one service during one run.

    Records are small dicts because they go straight to JSON:
    n = line number, t = time, s = stream (out, err, omni), x = text.
    """

    def __init__(self, folder: Path, writer: DiskWriter | None, run_id: int):
        self._lock = threading.Lock()
        self._tail: deque = deque()
        self._bytes = 0
        self._pending: list[dict] = []
        self._dropped = 0
        self._next = 1
        self._partial: dict[str, tuple[str, float]] = {}
        self._folder, self._writer = folder, writer
        self.redact: Callable[[str], str] = lambda text: text
        self.last_error = ""
        self.stopping = False  # what a program prints while it's being stopped isn't a fault
        self._run_id = run_id
        self.mark()

    def mark(self) -> None:
        """Record on disk which run the following lines belong to."""
        if self._writer:
            stamp = datetime.now().isoformat(timespec="milliseconds")
            self._writer.write(self._folder, f"{stamp}\trun\trun {self._run_id}")

    def note(self, text: str) -> None:
        with self._lock:
            self._append("omni", text)

    def _append(self, stream: str, text: str) -> None:
        if stream == "err" and self.stopping:
            stream = "stop"
        now = time.time()
        text = self.redact(text)
        for start in range(0, max(len(text), 1), MAX_RECORD):
            piece = text[start:start + MAX_RECORD]
            record = {"n": self._next, "t": now, "s": stream, "x": piece}
            self._next += 1
            self._tail.append(record)
            self._bytes += len(piece)
            while len(self._tail) > MAX_LINES or (self._bytes > MAX_BYTES and len(self._tail) > 1):
                self._bytes -= len(self._tail.popleft()["x"])
            self._pending.append(record)
            if len(self._pending) > 2 * MAX_BATCH:
                self._dropped += MAX_BATCH
                del self._pending[:MAX_BATCH]
            if self._writer:
                stamp = datetime.fromtimestamp(now).isoformat(timespec="milliseconds")
                self._writer.write(self._folder, f"{stamp}\t{stream}\t{ANSI.sub('', piece)}")
        if stream == "err" and text.strip():
            self.last_error = ANSI.sub("", text).strip()[:300]

    def feed(self, stream: str, text: str) -> None:
        with self._lock:
            held = self._partial.pop(stream, ("", 0.0))[0]
            lines = (held + text).split("\n")
            rest = lines.pop()
            for line in lines:
                self._append(stream, self._clean(line))
            if len(rest) > MAX_RECORD:
                self._append(stream, self._clean(rest))
            elif rest:
                self._partial[stream] = (rest, time.monotonic())

    @staticmethod
    def _clean(line: str) -> str:
        # A carriage return redraws the line (progress bars): keep the last draw.
        line = line.rstrip("\r")
        return _NOT_COLOUR.sub("", line.rsplit("\r", 1)[-1])

    def flush_partial(self, older_than: float = 0.0) -> None:
        with self._lock:
            for stream, (text, since) in list(self._partial.items()):
                if time.monotonic() - since >= older_than:
                    del self._partial[stream]
                    self._append(stream, self._clean(text))

    def take_pending(self) -> tuple[list[dict], int]:
        with self._lock:
            lines, dropped = self._pending, self._dropped
            self._pending, self._dropped = [], 0
            return lines, dropped

    def tail(self) -> list[dict]:
        with self._lock:
            return list(self._tail)

    def clear(self) -> None:
        with self._lock:
            self._tail.clear()
            self._pending.clear()
            self._bytes = 0


def pump(fd: int, stream: str, log: ServiceLog) -> None:
    """Reader thread body: drain one pipe until every writer has closed it."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    try:
        while chunk := os.read(fd, 65536):
            log.feed(stream, decoder.decode(chunk))
    except OSError:
        pass
    finally:
        os.close(fd)
        log.flush_partial()
