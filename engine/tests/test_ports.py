"""Moving a service whose port is taken, and plain words for how programs end."""

from pathlib import Path

from omni import launch
from omni.coordinator import explain_exit
from omni.logs import ServiceLog
from omni.models import Definition


def project(tmp_path: Path, script: str, **service) -> Definition:
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"scripts": {"dev": "%s"}}' % script)
    return Definition.model_validate({"name": "p", "url": "http://localhost:5173", "services": [
        {"name": "web", "runner": "npm", "target": "dev", "cwd": "web", "port": 5173, **service}]})


def test_a_plain_vite_script_is_moved_with_strict_port(tmp_path):
    moved = launch.move_port(project(tmp_path, "vite"), str(tmp_path), "web", 5180)
    web = moved["services"][0]
    assert (web["port"], web["args"], moved["url"]) == (5180, ["--port", "5180", "--strictPort"], "http://localhost:5180")


def test_an_explicit_port_argument_is_rewritten(tmp_path):
    definition = project(tmp_path, "vite", args=["--port", "5173", "--strictPort", "--open"])
    assert launch.move_port(definition, str(tmp_path), "web", 5175)["services"][0]["args"] == ["--port", "5175", "--strictPort", "--open"]


def test_a_port_set_somewhere_omni_cant_see_isnt_moved(tmp_path):
    assert launch.move_port(project(tmp_path, "node server.js"), str(tmp_path), "web", 5175) is None


def test_a_clash_with_another_project_offers_the_move(tmp_path):
    definition = project(tmp_path, "vite")
    issues = launch.preflight(definition, str(tmp_path), {}, 5050, {5173: "market-lab"})
    assert issues[0]["movable"] and "free port" in issues[0]["fix"]
    assert 5173 < launch.free_port(5173, {5174}) != 5174


def test_exit_codes_in_plain_words():
    assert explain_exit(0x40010004).startswith("was closed by Windows")
    assert explain_exit(0) == "finished by itself"
    assert explain_exit(7) == "exited with code 7"


def test_output_while_stopping_isnt_an_error(tmp_path):
    log = ServiceLog(tmp_path, None, 1)
    log.feed("err", "real problem\n")
    log.stopping = True
    log.feed("err", "KeyboardInterrupt\n")
    assert log.last_error == "real problem"
    assert [r["s"] for r in log._tail] == ["err", "stop"]
