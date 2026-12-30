"""What the dashboard shows beyond start and stop: pictures, the week's runs, recent load, and what a project is built with."""

import json
import time

import pytest
from conftest import finish, free_port, gone, python_service, register, until

from omni import paths, stack
from omni.models import Definition
from omni.pictures import find_browser
from omni.winproc import ManagedProcess

PAGE = "<!doctype html><title>Shop</title><body style='background:linear-gradient(45deg,#123,#e85,#4cf)'>" + "".join(
    f"<h1 style='font-size:{20 + i * 3}px;color:hsl({i * 9} 80% 60%)'>Everything in the shop, row {i}</h1>" for i in range(30))


@pytest.fixture
def pictures(monkeypatch):
    if not find_browser():
        pytest.skip("Neither Edge nor Chrome is installed")
    monkeypatch.setattr(paths, "TAKE_PICTURES", True)
    monkeypatch.setattr("omni.pictures.SETTLE_SECONDS", 0.2)


def website(omni, root, port):
    (root / "index.html").write_text(PAGE, "utf-8")
    service = python_service("web", port=port) | {"target": "http.server", "module": True, "args": [str(port), "--bind", "127.0.0.1"]}
    return register(omni, root, service, url=f"http://127.0.0.1:{port}")


def test_a_started_website_gets_a_picture_and_loses_it_with_the_project(omni, root, pictures):
    project_id = website(omni, root, free_port())
    assert omni.view(project_id)["picture"] is None
    finish(omni.start(project_id))
    stamp = until(lambda: omni.view(project_id)["picture"], 40, "the picture")
    path = omni.pictures.file(project_id)
    assert path.read_bytes().startswith(b"\x89PNG") and isinstance(stamp, int)
    until(lambda: not list(path.parent.glob(".*")), 10, "the throwaway browser profile to be deleted")
    finish(omni.stop(project_id))
    assert omni.view(project_id)["picture"] == stamp, "the last picture stays while it's off"
    omni.forget(project_id)
    assert not path.exists()


def test_no_picture_when_turned_off_or_when_the_page_is_an_error(omni, root, pictures):
    port = free_port()
    project_id = register(omni, root, python_service("web", "--status", 404, port=port), url=f"http://127.0.0.1:{port}")
    omni.db.set_setting("pictures", False)
    finish(omni.start(project_id))
    assert not omni.pictures.ask(project_id, f"http://127.0.0.1:{port}")
    omni.db.set_setting("pictures", True)
    assert not omni.pictures.take(project_id, f"http://127.0.0.1:{port}/")
    assert omni.view(project_id)["picture"] is None


def test_a_browser_that_takes_too_long_is_ended_with_its_helpers(omni, root, pictures, monkeypatch):
    port = free_port()
    project_id = website(omni, root, port)
    omni.db.set_setting("pictures", False)
    finish(omni.start(project_id))
    started = []
    real = ManagedProcess
    monkeypatch.setattr("omni.pictures.ManagedProcess", lambda *a: started.append(real(*a)) or started[-1])
    monkeypatch.setattr("omni.pictures.LIMIT_SECONDS", 0.2)
    assert not omni.pictures.take(project_id, f"http://127.0.0.1:{port}/")
    until(lambda: gone(started[0].pid), 10, "the browser to be gone")
    assert not list(omni.pictures.folder.glob("*"))


def test_picture_names_cannot_leave_their_folder(omni):
    assert omni.pictures.file("../omni") is None and omni.pictures.file("..\\..\\x") is None


def test_activity_lists_recent_runs_and_admits_what_it_does_not_know(omni, root):
    project_id = register(omni, root, python_service("web", port=free_port()))
    revision, now = omni.db.project(project_id)["revision_id"], time.time()
    omni.db.set_setting("open_since", now - 5 * 86400)
    add = "INSERT INTO runs (project_id,revision_id,trigger,result,started_at,ended_at) VALUES (?,?,'dashboard',?,?,?)"
    omni.db.run(add, project_id, revision, "stopped", now - 20 * 86400, now - 19 * 86400)
    omni.db.run(add, project_id, revision, "interrupted", now - 6 * 86400, now - 3 * 86400)
    omni.db.run(add, project_id, revision, "interrupted", now - 2 * 86400, now - 86400)
    omni.db.run(add, project_id, revision, "running", now - 60, None)
    runs = omni.db.activity(now - 7 * 86400)
    assert [(r["result"], r["end_known"]) for r in runs] == [("interrupted", False), ("interrupted", True), ("running", True)]


def test_a_run_cut_off_ends_when_omni_was_last_open(omni, root):
    project_id = register(omni, root, python_service("web", port=free_port()))
    now = time.time()
    run = omni.db.add_run(project_id, omni.db.project(project_id)["revision_id"], "dashboard")
    omni.db.run("UPDATE runs SET started_at=? WHERE id=?", now - 900, run)
    omni.db.set_setting("open_until", now - 300)
    omni.db.mark_interrupted()
    ended = omni.db.one("SELECT ended_at FROM runs WHERE id=?", run)["ended_at"]
    assert ended == pytest.approx(now - 300, abs=1)


def test_load_is_kept_for_a_page_that_opens_later(omni, root):
    project_id = register(omni, root, python_service("web", port=free_port()))
    finish(omni.start(project_id))
    history = until(lambda: len(h := omni.state(project_id).history) > 1 and list(h), 15, "two samples")
    assert history[-1]["services"]["web"]["memory"] > 0 and history[0]["t"] < history[-1]["t"]


def test_stack_names_what_each_service_is_built_with(tmp_path):
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "package.json").write_text(json.dumps({"dependencies": {"react": "19"}, "devDependencies": {"vite": "8"}}))
    (tmp_path / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n")
    (tmp_path / "plain.py").write_text("print('hi')\n")
    definition = Definition(name="Shop", services=[
        {"name": "web", "runner": "npm", "target": "dev", "cwd": "ui"},
        {"name": "api", "runner": "python", "target": "uvicorn", "module": True, "args": ["main:app"], "runtime": ".venv"},
        {"name": "board", "runner": "python", "target": "streamlit", "module": True, "args": ["run", "plain.py"], "runtime": ".venv"},
        {"name": "job", "runner": "python", "target": "plain.py", "runtime": ".venv"}])
    assert stack.of(definition, str(tmp_path)) == {"web": ["Vite", "React"], "api": ["FastAPI"], "board": ["Streamlit"], "job": ["Python"]}
    (tmp_path / "ui" / "package.json").write_text("not json at all")
    assert stack.of(definition, str(tmp_path))["web"] == ["Node.js"]
