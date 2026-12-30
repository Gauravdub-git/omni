"""Real processes, real job objects, real ports."""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

import psutil
import pytest
from conftest import PYTHON, finish, free_port, gone, python_service, register, text_of, until

from omni.launch import system_environment
from omni.registry import ApiError
from omni.winproc import ManagedProcess


def test_start_stop_kills_grandchildren_and_nothing_else(omni, root):
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        port = free_port()
        pid = register(omni, root, python_service("api", "--child", port=port), url=f"http://localhost:{port}")
        op = finish(omni.start(pid))
        assert op.status == "succeeded", op.view()
        view = omni.view(pid)
        assert view["state"] == "running" and view["services"]["api"]["verified"]
        assert omni.opened == [f"http://localhost:{port}"]
        until(lambda: "grandchild" in text_of(omni, pid, "api"), what="grandchild output")
        pids = omni.state(pid).run.services["api"].process.pids()
        assert len(pids) >= 3
        finish(omni.stop(pid))
        assert omni.view(pid)["state"] == "stopped"
        until(lambda: all(gone(p) for p in pids), 5, "every process to end")
        assert bystander.poll() is None
    finally:
        bystander.kill()


def test_python_gets_to_clean_up(omni, root, tmp_path):
    marker = tmp_path / "clean.txt"
    pid = register(omni, root, python_service("api", "--cleanup", marker, port=free_port()))
    finish(omni.start(pid))
    began = time.monotonic()
    finish(omni.stop(pid))
    assert marker.read_text() == "clean"
    assert time.monotonic() - began < 4
    assert "bye" in text_of(omni, pid, "api")


def test_http_shutdown(omni, root, tmp_path):
    marker, port = tmp_path / "clean.txt", free_port()
    pid = register(omni, root, python_service("api", "--stubborn", "--cleanup", marker, port=port,
                                              stop={"method": "http", "url": f"http://127.0.0.1:{port}/quit", "grace": 5}))
    finish(omni.start(pid))
    finish(omni.stop(pid))
    assert marker.read_text() == "clean"


def test_every_state_change_is_sent_as_it_happens(omni, root, monkeypatch):
    pid = register(omni, root, python_service("api", port=free_port()), python_service("web", port=free_port(), depends_on=["api"]))
    seen = {"api": [], "web": []}
    send = omni.hub.publish

    def record(kind, data, *args, **kwargs):
        for name, service in (data.get("services") or {}).items() if kind == "project" else ():
            if seen[name][-1:] != [service["state"]]:
                seen[name].append(service["state"])
        return send(kind, data, *args, **kwargs)

    monkeypatch.setattr(omni.hub, "publish", record)
    finish(omni.start(pid))
    assert seen["web"] == ["waiting", "starting", "running"]
    finish(omni.restart_service(pid, "web"))
    assert seen["web"][3:] == ["stopping", "stopped", "starting", "running"] or seen["web"][3:] == ["stopping", "starting", "running"]
    assert seen["api"] == ["waiting", "starting", "running"]
    finish(omni.stop(pid))
    assert seen["api"][3:] == ["stopping", "stopped"] and seen["web"][-2:] == ["stopping", "stopped"]


def test_stubborn_service_is_forced(omni, root):
    pid = register(omni, root, python_service("api", "--stubborn", port=free_port(), stop={"grace": 1}))
    finish(omni.start(pid))
    process = omni.state(pid).run.services["api"].process
    finish(omni.stop(pid))
    assert gone(process.pid)
    assert "Omni ended it" in text_of(omni, pid, "api")


def test_stopping_one_project_leaves_another_running(omni, root, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(root, other)
    a = register(omni, root, python_service("api", port=free_port()))
    b = register(omni, other, python_service("api", port=free_port()))
    finish(omni.start(a)), finish(omni.start(b))
    finish(omni.stop(a))
    time.sleep(0.5)
    assert omni.view(b)["state"] == "running"


def test_ipv6_only_listener_is_found(omni, root):
    pid = register(omni, root, python_service("web", "--host", "::1", port=free_port()))
    assert finish(omni.start(pid)).status == "succeeded"
    until(lambda: omni.view(pid)["services"]["web"]["listening"])
    assert omni.view(pid)["services"]["web"]["listening"][0].startswith("[::1]")


def test_dependencies_start_first_and_failure_rolls_back(omni, root):
    good, bad = free_port(), free_port()
    pid = register(omni, root,
                   python_service("web", "--die-after", "0.1", "--delay", "0.2", port=bad, depends_on=["api"],
                                  readiness={"path": "/missing", "timeout": 10}) | {
                       "args": ["--port", str(bad), "--status", "404", "--die-after", "1"]},
                   python_service("api", port=good))
    op = finish(omni.start(pid))
    assert op.status == "failed" and "web: It exited with code 7" in op.error
    view = omni.view(pid)
    assert view["state"] == "failed"
    assert view["services"]["api"]["state"] == "stopped" and view["services"]["web"]["state"] == "failed"
    assert view["services"]["api"]["ready_at"] < view["services"]["web"]["started_at"]
    assert omni.opened == []
    assert omni.db.runs(pid)[0]["result"] == "failed"


def test_timeout_reports_the_port_it_really_used(omni, root):
    expected, actual = free_port(), free_port()
    pid = register(omni, root, python_service("web", port=expected, readiness={"timeout": 3}) | {
        "args": ["--port", str(actual)]})
    op = finish(omni.start(pid))
    assert f"listening on port {actual} instead of {expected}" in op.error


def test_port_conflict_starts_nothing(omni, root):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        busy = taken.getsockname()[1]
        pid = register(omni, root, python_service("api", port=free_port()), python_service("web", port=busy))
        op = finish(omni.start(pid))
        assert op.status == "failed" and f"Port {busy} is already in use" in op.error
        view = omni.view(pid)
        assert view["state"] == "blocked" and view["run"] is None
        assert view["issues"][0]["owner"]["pid"] == os.getpid()
    until(lambda: omni.view(pid)["state"] == "stopped", 10, "the conflict to clear")


def test_external_instance_is_noticed_and_left_alone(omni, root):
    port = free_port()
    outside = subprocess.Popen([sys.executable, "server.py", "--port", str(port)], cwd=root)
    try:
        pid = register(omni, root, python_service("api", port=port))
        until(lambda: omni.view(pid)["state"] == "external", 10, "external state")
        assert omni.view(pid)["attention"]["likely"]
        assert finish(omni.start(pid)).status == "failed"
        finish(omni.stop(pid))
        assert outside.poll() is None
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(outside.pid)], capture_output=True)


def test_two_projects_cannot_claim_one_port(omni, root, tmp_path):
    other, port = tmp_path / "other", free_port()
    shutil.copytree(root, other)
    a = register(omni, root, python_service("api", "--delay", "1", port=port))
    b = register(omni, other, python_service("api", port=port))
    ops = [omni.start(a), omni.start(b)]
    assert sorted(finish(op).status for op in ops) == ["failed", "succeeded"]


def test_double_click_joins_the_same_start(omni, root):
    pid = register(omni, root, python_service("api", "--delay", "0.5", port=free_port()))
    ids = []
    threads = [threading.Thread(target=lambda: ids.append(omni.start(pid).id)) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(set(ids)) == 1
    finish(omni.state(pid).operation)
    assert len(omni.db.runs(pid)) == 1


def test_stop_cancels_a_start(omni, root):
    pid = register(omni, root, python_service("api", "--delay", "30", port=free_port()))
    start = omni.start(pid)
    process = until(lambda: omni.state(pid).run and omni.state(pid).run.services["api"].process)
    began = time.monotonic()
    finish(omni.stop(pid))
    assert start.status == "cancelled" and omni.view(pid)["state"] == "stopped"
    assert time.monotonic() - began < 8
    until(lambda: gone(process.pid))
    assert omni.db.runs(pid)[0]["result"] == "cancelled"


def test_crash_after_start_degrades_then_restarts(omni, root):
    pid = register(omni, root, python_service("api", port=free_port()),
                   python_service("web", "--die-after", "2.5", port=free_port()))
    assert finish(omni.start(pid)).status == "succeeded"
    until(lambda: omni.view(pid)["state"] == "degraded", what="degraded")
    view = omni.view(pid)
    assert view["services"]["api"]["state"] == "running"
    assert view["services"]["web"]["exit_code"] == 7
    op = finish(omni.restart_service(pid, "web"))
    assert op.status == "succeeded" and omni.view(pid)["state"] == "running"


def test_automatic_restart_gives_up_at_the_limit(omni, root):
    pid = register(omni, root, python_service("api", "--die-after", "1.2", port=free_port(),
                                              restart={"enabled": True, "max_attempts": 2, "window_minutes": 5}))
    finish(omni.start(pid))
    until(lambda: omni.view(pid)["state"] == "failed", 30, "giving up")
    assert omni.view(pid)["services"]["api"]["restarts"] == 2
    assert "is the limit" in text_of(omni, pid, "api")


def test_one_off_task_then_worker(omni, root):
    (root / "migrate.py").write_text("print('migrated')")
    (root / "worker.py").write_text("import time\nwhile True:\n print('tick'); time.sleep(.2)")
    base = {"runner": "python", "runtime": PYTHON}
    pid = register(omni, root,
                   {**base, "name": "migrate", "target": "migrate.py", "readiness": {"type": "exit"}},
                   {**base, "name": "worker", "target": "worker.py", "depends_on": ["migrate"], "stop": {"grace": 3}})
    assert finish(omni.start(pid)).status == "succeeded"
    view = omni.view(pid)
    assert view["state"] == "running" and view["services"]["migrate"]["state"] == "completed"
    assert view["services"]["worker"]["state"] == "running" and not view["services"]["worker"]["verified"]
    # Unbuffered without the script asking for it.
    assert "tick" in text_of(omni, pid, "worker")


def test_output_encoding_environment_and_redaction(omni, root, monkeypatch):
    monkeypatch.setenv("OMNI_SECRET_TEST", "leak")
    (root / ".env").write_text("API_KEY=sk-very-secret-value\nDB=postgres://me:hunter22@localhost/x\nPATH=evil\nPLAIN=visible\n")
    (root / "show.py").write_text(
        "import os, sys, time\n"
        "print('नमस्ते ✓ \\x1b[32mgreen\\x1b[0m\\x1b[2J')\n"
        "print('key', os.environ['API_KEY'], os.environ['DB'], os.environ['PLAIN'])\n"
        "print('omni' , [k for k in os.environ if k.startswith('OMNI')], 'evil' in os.environ['PATH'].split(';'))\n"
        "sys.stdout.buffer.write(b'\\xff\\xfe bad bytes\\n'); sys.stdout.flush()\n"
        "print('on stderr', file=sys.stderr)\n"
        "time.sleep(60)", "utf-8")
    pid = register(omni, root, {"name": "show", "runner": "python", "runtime": PYTHON, "target": "show.py",
                                "env_file": ".env", "stop": {"grace": 2}})
    finish(omni.start(pid))
    text = text_of(omni, pid, "show")
    assert "नमस्ते ✓ \x1b[32mgreen\x1b[0m" in text and "\x1b[2J" not in text
    assert "sk-very-secret" not in text and "hunter22" not in text and "visible" in text
    assert "omni [] False" in text and "\ufffd" in text and "on stderr" in text
    omni.writer.flush()
    saved = (omni.logs_root / pid / "svc-show" / "current.log").read_text("utf-8")
    assert "sk-very-secret" not in saved and "\x1b" not in saved and "नमस्ते" in saved


def test_heavy_output_stays_bounded(omni, root):
    (root / "flood.py").write_text("import time\nfor i in range(200000): print('line', i, 'x'*60)\nprint('END')\ntime.sleep(60)")
    pid = register(omni, root, {"name": "flood", "runner": "python", "runtime": PYTHON, "target": "flood.py", "stop": {"grace": 2}})
    finish(omni.start(pid))
    until(lambda: "END" in text_of(omni, pid, "flood"), 40, "the flood to finish")
    assert len(omni.service_tail(pid, "flood")["lines"]) <= 2000
    omni.writer.flush()
    folder = omni.logs_root / pid / "svc-flood"
    assert sum(f.stat().st_size for f in folder.iterdir()) < 21 * 1024 * 1024
    assert len(list(folder.iterdir())) <= 4


def test_batch_file_with_awkward_path_and_arguments(omni, root):
    folder = root / "my & tools (x86)"
    folder.mkdir()
    (folder / "say it.cmd").write_text('@echo off\necho got "%~1" "%~2"\nping -n 60 127.0.0.1 >nul\n')
    pid = register(omni, root, {"name": "say", "runner": "executable", "target": "say it.cmd", "cwd": "my & tools (x86)",
                                "args": ["it's a & b", "c|d"], "stop": {"grace": 2}})
    op = finish(omni.start(pid))
    assert op.status == "succeeded", op.view()
    assert 'got "it\'s a & b" "c|d"' in text_of(omni, pid, "say")
    pids = omni.state(pid).run.services["say"].process.pids()
    finish(omni.stop(pid))
    until(lambda: all(gone(p) for p in pids))


@pytest.mark.skipif(not shutil.which("npm"), reason="needs npm")
def test_npm_script_with_arguments(omni, root):
    port = free_port()
    (root / "package.json").write_text(json.dumps({"name": "t", "scripts": {"predev": "echo before-hook", "dev": "node web.js"}}))
    (root / "web.js").write_text(
        "const p=+process.argv[2];console.log('colour',process.env.FORCE_COLOR,process.argv[3]);"
        "process.on('SIGINT',()=>{console.log('node cleanup');process.exit(0)});"
        "require('http').createServer((q,r)=>r.end('ok')).listen(p,'::1')")
    pid = register(omni, root, {"name": "web", "runner": "npm", "target": "dev", "args": [str(port), "it's here"],
                                "port": port, "stop": {"grace": 6}})
    op = finish(omni.start(pid))
    assert op.status == "succeeded", op.view()
    text = text_of(omni, pid, "web")
    assert "before-hook" in text and "colour 1 it's here" in text
    pids = omni.state(pid).run.services["web"].process.pids()
    finish(omni.stop(pid))
    assert "node cleanup" in text_of(omni, pid, "web")
    until(lambda: all(gone(p) for p in pids))
    # A changed script needs a look before it runs again.
    (root / "package.json").write_text(json.dumps({"scripts": {"dev": "node other.js"}}))
    until(lambda: omni.view(pid)["review_needed"], 10, "the change to be noticed")
    assert finish(omni.start(pid)).status == "failed"
    review = omni.registry.review(omni.registry.get(pid))
    assert any("node other.js" in line["text"] for change in review["changes"] for line in change["diff"])
    with pytest.raises(ApiError):
        omni.registry.approve(omni.registry.get(pid), "stale")
    omni.registry.approve(omni.registry.get(pid), review["token"])
    assert not omni.registry.review(omni.registry.get(pid))["needed"]


def test_simultaneous_launches_do_not_share_pipes(tmp_path):
    """If a pipe leaked into a sibling, its reader would never see the end."""
    env = system_environment()
    code = "import sys,time; print(sys.argv[1]); time.sleep(float(sys.argv[2]))"
    results = {}

    def run(index):
        seconds = "8" if index % 2 else "0.1"
        process = ManagedProcess(subprocess.list2cmdline([sys.executable, "-c", code, str(index), seconds]), str(tmp_path), env)
        began, data = time.monotonic(), b""
        while chunk := os.read(process.stdout, 4096):
            data += chunk
        results[index] = (data.decode().strip(), time.monotonic() - began)
        os.close(process.stdout), os.close(process.stderr)
        process.close()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(12)]
    [t.start() for t in threads], [t.join(30) for t in threads]
    assert {k: v[0] for k, v in results.items()} == {i: str(i) for i in range(12)}
    assert all(results[i][1] < 7 for i in range(0, 12, 2))


def test_logs_of_an_earlier_run_can_be_read(omni, root):
    from omni.logs import read_run, service_folder
    pid = register(omni, root, python_service("api", port=free_port()))
    for _ in range(2):
        finish(omni.start(pid)), finish(omni.stop(pid))
    omni.writer.flush()
    runs = omni.db.runs(pid)
    folder = service_folder(omni.logs_root, pid, "api")
    for run in runs:
        lines = [line["x"] for line in read_run(folder, run["id"])]
        assert sum("listening on" in line for line in lines) == 1


def test_run_interrupted_by_a_crash_is_marked(tmp_path):
    from omni.db import Database
    db = Database(tmp_path / "a.db", tmp_path)
    db.add_project("p", "C:\\x", "local", {"name": "x"}, {}, {}, "n")
    run = db.add_run("p", 1, "dashboard")
    assert db.mark_interrupted() == 1
    assert db.one("SELECT result FROM runs WHERE id=?", run)["result"] == "interrupted"
    db.close()


def test_psutil_is_never_used_to_kill():
    """Omni may only end what is inside its own job objects."""
    from pathlib import Path
    source = "".join(p.read_text("utf-8") for p in (Path(__file__).parents[1] / "omni").glob("*.py"))
    for forbidden in (".kill()", "taskkill", "send_signal"):
        assert forbidden not in source
    assert psutil  # imported for inspection only
