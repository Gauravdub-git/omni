"""The real engine process, started the way the shortcut starts it."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import psutil
import pytest
from conftest import ENGINE, PYTHON, free_port, gone, python_service, until
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect


class Engine:
    def __init__(self, folder: Path, port: int):
        self.env = {**os.environ, "PYTHONPATH": str(ENGINE), "OMNI_DATA_DIR": str(folder / "omni-data"),
                    "OMNI_INSTANCE": f"test-{uuid.uuid4().hex[:8]}", "OMNI_PORT": str(port)}
        self.http = None

    def launcher(self, *args):
        return subprocess.run([sys.executable, "-m", "omni.launcher", *args], env=self.env, cwd=ENGINE,
                              capture_output=True, text=True, timeout=60)

    def open(self):
        done = self.launcher("--print-url")
        assert done.returncode == 0, done.stderr
        self.base, token = done.stdout.strip().split("/#token=")
        self.token = token
        http = httpx.Client(base_url=self.base, headers={"Origin": self.base}, timeout=30)
        self.session = http.post("/api/v1/session", json={"token": token}).json()["session"]
        http.headers["Authorization"] = f"Bearer {self.session}"
        self.http = http
        return self

    @property
    def process(self):
        port = int(self.base.rsplit(":", 1)[1])
        return next(psutil.Process(c.pid) for c in psutil.net_connections("tcp")
                    if c.status == "LISTEN" and c.laddr.port == port and c.laddr.ip == "127.0.0.1")

    def call(self, method, path, **kwargs):
        return self.http.request(method, "/api/v1" + path, **kwargs)

    def ok(self, method, path, **kwargs):
        reply = self.call(method, path, **kwargs)
        assert reply.status_code < 300, reply.text
        return reply.json()

    def act(self, project_id, action, expect="succeeded"):
        op = self.ok("POST", f"/projects/{project_id}/{action}")
        done = until(lambda: (o := self.ok("GET", f"/operations/{op['id']}"))["status"] != "running" and o, 40)
        assert done["status"] == expect, done
        return done

    def socket(self, **kwargs):
        return connect(self.base.replace("http", "ws") + "/api/v1/events", origin=kwargs.get("origin", self.base))


@pytest.fixture
def engine(tmp_path):
    item = Engine(tmp_path, free_port()).open()
    yield item
    item.launcher("--quit")
    item.http.close()
    until(lambda: '"running": false' in item.launcher("--status").stdout, 30, "the engine to close")


def add(engine, root, *services, mode="local", **extra):
    return engine.ok("POST", "/projects", json={
        "path": str(root), "mode": mode, "definition": {"name": "Shop", "services": list(services), **extra}})["id"]


def test_access_rules(engine):
    http, base = engine.http, engine.base
    plain = httpx.Client(base_url=base)
    assert plain.get("/api/v1/snapshot").status_code == 401
    assert http.post("/api/v1/session", json={"token": engine.token}).status_code == 401  # one use only
    assert http.get("/api/v1/snapshot").status_code == 200
    assert http.get("/api/v1/snapshot", headers={"Host": "evil.test"}).status_code == 421
    assert http.post("/api/v1/scan", json={"path": "C:\\"}, headers={"Origin": "http://evil.test"}).status_code == 403
    assert http.get("/api/v1/snapshot", headers={"Origin": "null"}).status_code == 403
    assert plain.post("/api/v1/session", json={"token": "x"}).status_code == 403  # no Origin at all
    assert http.get("/api/v1/snapshot", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert "frame-ancestors 'none'" in http.get("/api/v1/snapshot").headers["content-security-policy"]
    assert http.get("/..%2f..%2fengine%2fomni%2fapi.py").text.find("create_app") == -1
    # Loopback only.
    listening = [c.laddr.ip for c in engine.process.net_connections("tcp") if c.status == "LISTEN"]
    assert listening == ["127.0.0.1"]


def test_events_need_a_session_and_the_right_origin(engine):
    with pytest.raises(Exception):
        with engine.socket(origin="http://evil.test") as ws:
            ws.recv(timeout=3)
    with engine.socket() as ws:
        ws.send(json.dumps({"session": "wrong"}))
        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=5)
    with engine.socket() as ws:
        ws.send(json.dumps({"session": engine.session}))
        assert json.loads(ws.recv(timeout=5))["type"] == "hello"


def test_whole_life_over_http_and_events(engine, root):
    port = free_port()
    pid = add(engine, root, python_service("api shop", port=port), open_browser=False)
    with engine.socket() as ws:
        ws.send(json.dumps({"session": engine.session, }))
        ws.recv(timeout=5)
        ws.send(json.dumps({"watch": pid}))
        time.sleep(0.2)
        engine.act(pid, "start")
        seen, states, lines, last = set(), [], [], 0
        deadline = time.monotonic() + 15
        # Output can arrive in several batches, so wait for the line itself rather than for any batch.
        while time.monotonic() < deadline and not ({"logs", "metrics", "project"} <= seen and "running" in states
                                                    and any("listening on" in line for line in lines)):
            event = json.loads(ws.recv(timeout=10))
            assert event["seq"] >= last
            last = event["seq"]
            seen.add(event["type"])
            if event["type"] == "project":
                states.append(event["data"]["state"])
            if event["type"] == "logs":
                lines += [line["x"] for line in event["data"]["lines"]]
        assert "starting" in states and "running" in states
        assert any("listening on" in line for line in lines)
    assert httpx.get(f"http://127.0.0.1:{port}").text == "hi"
    assert engine.call("DELETE", f"/projects/{pid}").status_code == 409
    logs = engine.ok("GET", f"/projects/{pid}/logs/api shop")
    assert logs["live"] and any("listening" in line["x"] for line in logs["lines"])
    engine.act(pid, "services/api shop/restart")
    engine.act(pid, "restart")
    assert engine.ok("GET", f"/projects/{pid}")["state"] == "running"
    blocked = engine.call("POST", "/engine/quit", json={})
    assert blocked.status_code == 409 and blocked.json()["error"]["projects"][0]["name"] == "Shop"
    engine.act(pid, "stop")
    runs = engine.ok("GET", f"/projects/{pid}/runs")
    assert [r["result"] for r in runs] == ["stopped", "stopped"]
    old = engine.ok("GET", f"/projects/{pid}/logs/api shop", params={"run": runs[1]["id"]})
    assert not old["live"] and any("listening" in line["x"] for line in old["lines"])
    engine.ok("DELETE", f"/projects/{pid}/logs")
    assert engine.ok("GET", f"/projects/{pid}/logs/api shop", params={"run": runs[1]["id"]})["lines"] == []
    engine.ok("DELETE", f"/projects/{pid}")
    assert (root / "server.py").exists()


def test_engine_crash_takes_services_with_it(engine, root):
    pid = add(engine, root, python_service("api", "--child", port=free_port()), open_browser=False)
    engine.act(pid, "start")
    service = engine.ok("GET", f"/projects/{pid}")["services"]["api"]["pid"]
    tree = [service, *[p.pid for p in psutil.Process(service).children(recursive=True)]]
    assert len(tree) >= 2
    engine.process.kill()
    until(lambda: all(gone(p) for p in tree), 10, "services to end with the engine")
    engine.open()
    run = engine.ok("GET", f"/projects/{pid}/runs")[0]
    assert run["result"] == "interrupted" and run["services"][0]["state"] == "interrupted"
    assert engine.ok("GET", f"/projects/{pid}")["state"] == "stopped"
    engine.act(pid, "start")


def test_second_launch_reuses_the_engine(engine):
    before = engine.process.pid
    engine.open()
    assert engine.process.pid == before


def test_moves_to_another_port_when_taken(tmp_path):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        engine = Engine(tmp_path, port).open()
        try:
            assert engine.base != f"http://127.0.0.1:{port}"
            assert str(port) in engine.ok("GET", "/snapshot")["notice"]
        finally:
            engine.launcher("--quit")


def test_portable_definition_review_and_restore(engine, root):
    pid = add(engine, root, python_service("api", port=free_port()), mode="portable", open_browser=False)
    file = root / "omni.yaml"
    text = file.read_text("utf-8")
    assert PYTHON not in text and "runtime: local" in text  # machine paths stay out of the file
    engine.act(pid, "start"), engine.act(pid, "stop")

    file.write_text(text.replace("name: Shop", "name: Renamed"), "utf-8")
    until(lambda: engine.ok("GET", f"/projects/{pid}")["state"] == "blocked", 10)
    engine.act(pid, "start", expect="failed")
    review = engine.ok("GET", f"/projects/{pid}/review")
    assert {"op": "+", "text": "name: Renamed"} in review["changes"][0]["diff"]
    assert engine.ok("POST", f"/projects/{pid}/approve", json={"token": review["token"]})["name"] == "Renamed"

    file.write_text("services: [", "utf-8")
    assert "isn't valid YAML" in engine.ok("GET", f"/projects/{pid}/review")["error"]
    file.write_text(text, "utf-8")

    versions = engine.ok("GET", f"/projects/{pid}/revisions")
    first = engine.ok("GET", f"/projects/{pid}/revisions/{versions[-1]['id']}")["definition"]
    assert engine.call("PUT", f"/projects/{pid}", json={"definition": first, "mode": "portable"}).status_code == 409
    first["name"] = "Third"
    seen = engine.ok("POST", f"/projects/{pid}/preview", json={"definition": first, "mode": "portable"})
    saved = engine.ok("PUT", f"/projects/{pid}", json={"definition": first, "mode": "portable", "file_token": seen["file"]["token"]})
    assert saved["name"] == "Third" and "name: Third" in file.read_text("utf-8")
    engine.act(pid, "start")  # the machine path survived the round trip


def test_bad_definitions_are_explained(engine, root):
    def reject(**changes):
        service = {**python_service("api", port=8123), **changes}
        reply = engine.call("POST", "/projects", json={"path": str(root), "definition": {"name": "x", "services": [service]}})
        assert reply.status_code == 422, reply.text
        return reply.json()["error"]["message"]

    assert "outside the project" in reject(cwd="..\\..")
    assert "outside the project" in reject(env_file="C:\\Windows\\win.ini")
    assert "can't wait for itself" in reject(depends_on=["api"])
    assert "set by Omni" in reject(env={"Path": "x"})
    assert "doesn't know this field" in reject(shell="rm")
    assert "Choose a Python" in reject(runtime=None)
    url = engine.call("POST", "/projects", json={"path": str(root), "definition": {
        "name": "x", "url": "http://example.com", "services": [python_service("api", port=8123)]}})
    assert "address on this computer" in url.json()["error"]["message"]
    two = [python_service("a", depends_on=["b"]), python_service("b", depends_on=["a"])]
    loop = engine.call("POST", "/projects", json={"path": str(root), "definition": {"name": "x", "services": two}})
    assert "in a circle" in loop.json()["error"]["message"]


def test_discovery_reads_without_running(engine, tmp_path):
    shop = tmp_path / "code" / "shop"
    (shop / "backend").mkdir(parents=True), (shop / "frontend").mkdir()
    (shop / "backend" / "main.py").write_text("open('ran.txt','w')\nfrom fastapi import FastAPI\napp = FastAPI()\n")
    (shop / "backend" / ".venv" / "Scripts").mkdir(parents=True)
    shutil.copy(PYTHON, shop / "backend" / ".venv" / "Scripts" / "python.exe")
    (shop / "frontend" / "package.json").write_text(json.dumps(
        {"scripts": {"dev": "vite"}, "devDependencies": {"vite": "1"}}))
    (shop / "frontend" / "vite.config.ts").write_text("export default { server: { port: 5199 } }")
    result = engine.ok("POST", "/inspect", json={"path": str(shop)})
    services = {s["name"]: s for s in result["suggestion"]["services"]}
    assert services["api"]["args"][0] == "main:app" and services["api"]["runtime"] == "backend/.venv"
    assert services["web"]["port"] == 5199 and services["web"]["depends_on"] == ["api"]
    assert result["suggestion"]["url"] == "http://localhost:5199"
    assert not list(shop.rglob("ran.txt"))
    found = engine.ok("POST", "/scan", json={"path": str(tmp_path / "code")})
    assert [f["name"] for f in found] == ["shop"]
    assert engine.ok("GET", "/folders", params={"path": str(shop)})["folders"][0]["name"] == "backend"


def test_workspaces_and_schedules(engine, root, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(root, other)
    ids = [add(engine, r, python_service("api", port=free_port()), open_browser=False) for r in (root, other)]
    workspace = engine.ok("POST", "/workspaces", json={"name": "Dev", "project_ids": ids})["id"]
    engine.act(ids[0], "start")
    results = engine.ok("POST", f"/workspaces/{workspace}/start")["results"]
    assert [r["error"] for r in results] == [None, None] and results[0]["operation_id"] is None
    until(lambda: all(engine.ok("GET", f"/projects/{i}")["state"] == "running" for i in ids))
    # Aim for the coming minute so the 10-second schedule tick always has time to see it.
    now = time.time()
    moment = now if time.localtime(now).tm_sec < 40 else now + 60
    local = time.localtime(moment)
    engine.ok("POST", "/schedules", json={"target_type": "workspace", "target_id": workspace, "action": "stop",
                                          "time": time.strftime("%H:%M", local), "days": [local.tm_wday]})
    until(lambda: all(engine.ok("GET", f"/projects/{i}")["state"] == "stopped" for i in ids), 60, "the schedule")
    until(lambda: engine.ok("GET", "/snapshot")["schedules"][0]["last_result"] == "Stopped")


def test_ports_browsers_refuse_are_never_used(tmp_path):
    engine = Engine(tmp_path, 5060).open()
    try:
        assert engine.base not in ("http://127.0.0.1:5060", "http://127.0.0.1:5061")
        assert "Browsers refuse" in engine.call("PUT", "/settings", json={"port": 6000}).json()["error"]["message"]
    finally:
        engine.launcher("--quit")


def test_needs_and_install_over_http(engine, root):
    (root / ".env.example").write_text("API_KEY=\n")
    seen = engine.ok("POST", "/inspect", json={"path": str(root)})
    project_id = engine.ok("POST", "/projects", json={"path": str(root), "mode": "local", "definition": {
        "name": "Shop", "services": [python_service("api")]}})["id"]
    assert seen["interpreters"] and not (root / ".env").exists()
    settings = engine.ok("GET", "/settings")
    # Stands in for VS Code, so the test opens no windows.
    engine.ok("PUT", "/settings", json={"port": settings["port"], "disk_logs": True,
                                        "editor_path": os.path.expandvars(r"%SystemRoot%\System32\hostname.exe")})
    need = next(n for n in engine.ok("GET", f"/projects/{project_id}/needs") if n["kind"] == "env")
    assert engine.call("POST", f"/projects/{project_id}/open-env", json={"need": "../../x"}).status_code == 404
    engine.ok("POST", f"/projects/{project_id}/open-env", json={"need": need["id"]})
    assert (root / ".env").read_text() == "API_KEY=\n"
    (root / ".env").unlink()
    engine.act(project_id, "setup")
    assert (root / ".env").exists()
    logs = engine.ok("GET", f"/projects/{project_id}/logs/~setup")
    assert any("Finished" in line["x"] for line in logs["lines"])
    project = engine.ok("GET", f"/projects/{project_id}")
    assert project["last_run"] is None and project["state"] == "stopped"


def test_a_folder_of_projects_gets_ports_of_its_own(engine, tmp_path):
    server = ("import os\nfrom http.server import HTTPServer, BaseHTTPRequestHandler\n"
              "PORT = int(os.environ.get('PORT', '{port}'))\n"
              "class H(BaseHTTPRequestHandler):\n    def do_GET(self):\n        self.send_response(200)\n        self.end_headers()\n"
              "if __name__ == '__main__':\n    print('listening on', PORT)\n    HTTPServer(('127.0.0.1', PORT), H).serve_forever()\n")
    port = free_port()
    for name in ("one", "two"):
        (tmp_path / "code" / name).mkdir(parents=True)
        (tmp_path / "code" / name / "app.py").write_text(server.replace("{port}", str(port)))
    found = engine.ok("POST", "/scan", json={"path": str(tmp_path / "code")})
    results = engine.ok("POST", "/import", json={"paths": [f["path"] for f in found], "setup": False})["results"]
    assert [r["error"] for r in results] == [None, None]
    ports = {r["name"]: engine.ok("GET", f"/projects/{r['id']}")["definition"]["services"][0] for r in results}
    assert ports["one"]["port"] == port and ports["two"]["port"] != port
    assert ports["two"]["env"] == {"PORT": str(ports["two"]["port"])}

    # The moved project really runs on its new port, alongside the first.
    for r in results:
        engine.act(r["id"], "start")
    until(lambda: all(engine.ok("GET", f"/projects/{r['id']}")["state"] == "running" for r in results))
    report = engine.ok("GET", "/ports")
    used = {row["port"]: [u["project"] for u in row["users"]] for row in report["projects"]}
    assert used[port] == ["one"] and used[ports["two"]["port"]] == ["two"]
    assert all(u["state"] == "running" for row in report["projects"] for u in row["users"])
    again = engine.ok("POST", "/import", json={"paths": [results[0]["path"]]})["results"][0]
    assert "already registered" in again["error"]
    for r in results:
        engine.act(r["id"], "stop")


def test_moving_a_clashing_port_over_http(engine, tmp_path):
    first, second = tmp_path / "one", tmp_path / "two"
    for folder in (first, second):
        folder.mkdir()
        (folder / "package.json").write_text('{"scripts": {"dev": "vite"}}')
    web = {"name": "web", "runner": "npm", "target": "dev", "port": 5173}
    engine.ok("POST", "/projects", json={"path": str(first), "definition": {"name": "One", "services": [web]}})
    second_id = engine.ok("POST", "/projects", json={"path": str(second), "definition": {
        "name": "Two", "url": "http://localhost:5173", "services": [web]}})["id"]
    moved = engine.ok("POST", f"/projects/{second_id}/services/web/move-port")
    definition = moved["project"]["definition"]
    assert moved["port"] not in (5173, 5050) and definition["services"][0]["args"][:2] == ["--port", str(moved["port"])]
    assert definition["url"] == f"http://localhost:{moved['port']}"
    assert engine.call("POST", f"/projects/{second_id}/services/nope/move-port").status_code == 404
