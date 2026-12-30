import os
import socket
import sys
import time
from pathlib import Path

import psutil
import pytest

ENGINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ENGINE))
# Tests install into a store of their own, never the real one beside Omni.
os.environ["OMNI_PACKAGES"] = str(Path(os.environ.get("TEMP", ".")) / "omni-test-packages")

os.environ["OMNI_PICTURES"] = "0"

from omni.coordinator import Coordinator  # noqa: E402
from omni.db import Database  # noqa: E402
from omni.events import Hub  # noqa: E402

PYTHON = str(Path(sys.executable))

# A small web server whose behaviour is chosen with flags.
SERVER = '''
import argparse, http.server, os, socket, subprocess, sys, threading, time
p = argparse.ArgumentParser()
p.add_argument("--port", type=int)
p.add_argument("--host", default="127.0.0.1")
p.add_argument("--status", type=int, default=200)
p.add_argument("--delay", type=float, default=0)
p.add_argument("--die-after", type=float, default=0)
p.add_argument("--child", action="store_true")
p.add_argument("--stubborn", action="store_true")
p.add_argument("--cleanup")
a = p.parse_args()
if a.stubborn:
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGBREAK, signal.SIG_IGN)
if a.child:
    c = subprocess.Popen([sys.executable, "-c", "import subprocess,sys,time;"
        "g=subprocess.Popen([sys.executable,'-c','import time;time.sleep(600)']);print('grandchild',g.pid,flush=True);time.sleep(600)"])
    print("child", c.pid)
time.sleep(a.delay)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(a.status); self.end_headers(); self.wfile.write(b"hi")
    def do_POST(self):
        self.send_response(200); self.end_headers()
        threading.Thread(target=s.shutdown).start()
class S(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6 if ":" in a.host else socket.AF_INET
s = S((a.host, a.port), H)
print("listening on", a.port)
if a.die_after:
    threading.Timer(a.die_after, lambda: os._exit(7)).start()
try:
    s.serve_forever()
except KeyboardInterrupt:
    print("interrupted")
finally:
    if a.cleanup:
        open(a.cleanup, "w").write("clean")
    print("bye")
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def until(check, seconds=15.0, what="condition"):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {what}")


def gone(pid: int) -> bool:
    return not psutil.pid_exists(pid)


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "Gaurav's test project"
    folder.mkdir()
    (folder / "server.py").write_text(SERVER, "utf-8")
    return folder


@pytest.fixture
def omni(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr("omni.launch.open_url", lambda url: opened.append(url))
    monkeypatch.setattr("omni.launch.open_editor", lambda editor, root, file=None: opened.append(("editor", root)))
    db = Database(tmp_path / "omni.db", tmp_path / "backups")
    coordinator = Coordinator(db, Hub(), tmp_path / "logs", omni_port=5)
    coordinator.opened = opened
    yield coordinator
    coordinator.close()
    time.sleep(0.2)
    db.close()


def python_service(name, *args, port=None, **extra):
    return {"name": name, "runner": "python", "runtime": PYTHON, "target": "server.py", "port": port,
            "args": [*(["--port", str(port)] if port else []), *map(str, args)],
            "readiness": {"timeout": 15}, "stop": {"grace": 4}, **extra}


def register(omni, root, *services, **extra):
    project_id = omni.registry.add(str(root), {"name": "Test", "services": list(services), **extra}, "local")
    omni.refresh(project_id)
    return project_id


def finish(op, seconds=40):
    assert op.done.wait(seconds), f"{op.kind} never finished: {op.view()}"
    return op


def text_of(omni, project_id, service):
    return "\n".join(line["x"] for line in omni.service_tail(project_id, service)["lines"])
