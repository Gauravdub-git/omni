"""Working out what a project needs, without running any of it."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import PYTHON, finish, register, text_of  # noqa: F401
from packaging.version import Version

from omni import discover, needs
from omni.models import Definition


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    return root


def package(site: Path, name: str, version="1.0", module=None):
    (site / f"{name.replace('-', '_')}-{version}.dist-info").mkdir(parents=True)
    folder = site / (module or name.replace("-", "_"))
    folder.mkdir()
    (folder / "__init__.py").write_text("")


def fake_venv(folder: Path, version="3.13.2"):
    (folder / "Scripts").mkdir(parents=True)
    (folder / "Scripts" / "python.exe").write_bytes(b"")
    (folder / "pyvenv.cfg").write_text(f"home = {Path(sys.base_prefix)}\nversion = {version}\n")
    return folder / "Lib" / "site-packages"


def look(root: Path) -> dict[str, dict]:
    return {i["kind"]: i for i in discover.inspect(str(root))["needs"]}


def service(**extra) -> Definition:
    return Definition.model_validate({"name": "x", "services": [
        {"name": "api", "runner": "python", "target": "main.py", "runtime": ".venv", **extra}]})


def survey(root, **extra):
    found = needs.survey(str(root), service(**extra))
    return {i["kind"]: i for i in found.items}, found


def test_new_fastapi_project_is_ready_to_install(tmp_path):
    write(tmp_path, {"main.py": "import qqq_local\nfrom fastapi import FastAPI\napp = FastAPI()\n",
                     "qqq_local.py": "open('ran.txt','w')\n", "requirements.txt": "fastapi>=0.1 # web\n-r more.txt\n",
                     "more.txt": "qqq-not-real==9 ; python_version>'3'\nqqq-old ; python_version<'3'\n"})
    result = discover.inspect(str(tmp_path))
    assert result["suggestion"]["services"][0]["runtime"] == ".venv"
    found = {i["kind"]: i for i in result["needs"]}
    assert found["python"]["status"] == "ready"
    assert found["packages"]["status"] == "install"
    assert found["packages"]["missing"] == ["fastapi", "qqq-not-real", "uvicorn"]
    assert not (tmp_path / "ran.txt").exists() and not (tmp_path / ".venv").exists()


def test_a_python_that_has_everything_is_used_as_it_is(tmp_path):
    write(tmp_path, {"main.py": "import json, os\nif __name__ == '__main__':\n    print(1)\n"})
    result = discover.inspect(str(tmp_path))
    assert result["suggestion"]["services"][0]["runtime"].lower().endswith("python.exe")
    assert [i["kind"] for i in result["needs"]] == ["python"]


def test_installed_packages_versions_and_imports(tmp_path):
    site = fake_venv(tmp_path / ".venv")
    package(site, "requests", "2.0")
    package(site, "python-dotenv", module="dotenv")
    (site / "google" / "genai").mkdir(parents=True)  # shared package without __init__
    write(tmp_path, {"requirements.txt": "requests>=2\npython_dotenv\n", "helpers/__init__.py": "from . import deep\n",
                     "helpers/deep.py": "import numpy\nimport qqq_private\n",
                     "main.py": "import requests, dotenv, helpers\nfrom google import genai\nfrom typing import TYPE_CHECKING\n"
                                "try:\n    import ujson\nexcept ImportError:\n    ujson = None\n"
                                "if TYPE_CHECKING:\n    import pandas\ndef later():\n    import torch\n"})
    items = needs.survey(str(tmp_path), service()).items
    packages = [i for i in items if i["kind"] == "packages"]
    assert packages[0]["missing"] == ["numpy"] and packages[0]["status"] == "install"
    # An import Omni doesn't recognise is reported, never guessed at and installed.
    assert packages[1]["missing"] == ["qqq_private"] and packages[1]["status"] == "you"
    assert not any("qqq" in t.display for t in needs.survey(str(tmp_path), service()).tasks)
    write(tmp_path, {"requirements.txt": "requests>=3\n"})
    again = [i for i in needs.survey(str(tmp_path), service()).items if i["kind"] == "packages"]
    assert [i["missing"] for i in again] == [["requests"]]  # a listed version that is too old


def test_utf16_requirements_and_the_bare_name(tmp_path):
    write(tmp_path, {"main.py": "print(1)\n"})
    fake_venv(tmp_path / ".venv")
    (tmp_path / "requirements").write_text("qqq-one==1\nqqq-two\n", "utf-16")
    item = survey(tmp_path)[0]["packages"]
    assert item["title"] == "2 Python packages" and item["missing"] == ["qqq-one", "qqq-two"]


def test_python_versions(tmp_path):
    write(tmp_path, {"main.py": "print(1)\n", "pyproject.toml": "[project]\nname='x'\nrequires-python='>=3.11'\n"})
    fake_venv(tmp_path / ".venv", "3.8.10")
    item = survey(tmp_path)[0]["python"]
    assert item["title"] == "Python 3.11 or newer" and item["status"] == "you" and "3.8.10" in item["detail"]
    write(tmp_path, {"pyproject.toml": "[project]\nname='x'\nrequires-python='>=9'\n"})
    assert survey(tmp_path, runtime="new")[0]["python"]["status"] == "you"
    assert needs._caret("^1.2") == ">=1.2,<2" and needs._caret("~1.2.3") == ">=1.2.3,<1.3"
    assert needs._caret("^0.4.1") == ">=0.4.1,<0.5"
    for item in needs.interpreters():
        real = subprocess.run([item["path"], "-c", "import platform;print(platform.python_version())"],
                              capture_output=True, text=True).stdout.strip()
        assert Version(real).release == Version(item["version"]).release


@pytest.mark.parametrize("wanted,version,allowed", [
    (">=20", (22, 4, 0), True), (">= 20.1.0 <22", (22, 4, 0), False), ("^20.19.0 || >=22.12.0", (22, 4, 0), False),
    ("^20.19.0 || >=22.12.0", (22, 14, 0), True), ("18.x", (18, 2, 1), True), ("18", (20, 0, 0), False),
    ("~4.1", (4, 2, 0), False), ("^0.4.1", (0, 5, 0), False), ("*", (1, 0, 0), True), ("1.2 - 2", (2, 9, 0), True),
    (">18", (18, 5, 0), False), ("workspace:*", (1, 0, 0), None), ("lts/*", (1, 0, 0), None)])
def test_npm_version_ranges(wanted, version, allowed):
    assert needs.semver_allows(wanted, version) is allowed


def test_node_packages(tmp_path):
    write(tmp_path, {"package.json": json.dumps({"scripts": {"dev": "vite"}, "engines": {"node": ">=18"},
                                                 "dependencies": {"react": "^19.0.0"}, "devDependencies": {"vite": "^8"}})})
    found = look(tmp_path)
    assert found["node"]["title"] == "Node.js 18 or newer" and found["node"]["status"] == "ready"
    assert found["modules"]["status"] == "install" and found["modules"]["missing"] == ["react", "vite"]
    write(tmp_path, {"node_modules/react/package.json": '{"version":"18.0.0"}', "node_modules/vite/package.json": '{"version":"8.1.0"}'})
    assert look(tmp_path)["modules"]["missing"] == ["react"]


def test_settings_files_never_give_values_away(tmp_path):
    write(tmp_path, {"main.py": "import os\nkey = os.getenv('OPENAI_API_KEY')\nos.environ['QQQ_REGION']\nos.getenv('LOG_LEVEL')\n"})
    fake_venv(tmp_path / ".venv")
    items, _ = survey(tmp_path)
    assert items["env"]["missing"] == ["OPENAI_API_KEY", "QQQ_REGION"] and items["env"]["status"] == "you"
    write(tmp_path, {".env": "OPENAI_API_KEY=sekret-value\nQQQ_REGION=x\nDATABASE_URL=postgresql+psycopg://me:hunter2@localhost:59321/shop\n"})
    items, found = survey(tmp_path)
    assert "env" not in items
    assert items["server"]["title"] == "PostgreSQL on port 59321" and items["server"]["status"] == "you"
    assert "sekret" not in repr(found) and "hunter2" not in repr(found)


def test_example_settings(tmp_path):
    write(tmp_path, {"main.py": "print(1)\n", ".env.example": "PORT=8000\nSTRIPE_KEY=your-key-here\n"})
    fake_venv(tmp_path / ".venv")
    items, found = survey(tmp_path)
    assert items["env"]["missing"] == ["STRIPE_KEY"] and [t.label for t in found.tasks] == ["Create .env"]
    path = needs.prepare_env_file(str(tmp_path), items["env"])
    assert path.read_text() == (tmp_path / ".env.example").read_text()
    path.write_text("PORT=1")
    needs.prepare_env_file(str(tmp_path), survey(tmp_path)[0]["env"])
    assert path.read_text() == "PORT=1\nSTRIPE_KEY=\n"


SERVER = """import argparse
import uvicorn
from fastapi import FastAPI
from ..settings import NAME
app: FastAPI = FastAPI(title=NAME)
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    uvicorn.run(app, port=parser.parse_args().port)
if __name__ == "__main__":
    main()
"""


def test_a_server_deep_inside_a_package(tmp_path):
    write(tmp_path, {"src/shop/api/server.py": SERVER, "src/shop/settings.py": "NAME = 'x'\n", "requirements.txt": "fastapi\n",
                     "tests/app.py": "if __name__ == '__main__':\n    pass\n"})
    service = discover.inspect(str(tmp_path))["suggestion"]["services"][0]
    assert (service["target"], service["module"], service["args"], service["port"]) == ("src.shop.api.server", True, [], 8765)
    write(tmp_path, {"README.md": "```\npython -m venv .venv\npython -m src.shop.api.server --check-db\n"
                                  "python -m src.shop.api.server --live\npython -m unittest discover -s tests\n```\n"})
    result = discover.inspect(str(tmp_path))
    service = result["suggestion"]["services"][0]
    assert service["args"] == ["--live"]
    assert result["suggestion"]["url"] == "http://localhost:8765/docs"  # an API with no page of its own opens on its docs
    assert not any("src" in item["title"] for item in result["needs"])  # its own code isn't a missing package


def test_src_layouts_run_from_src(tmp_path):
    write(tmp_path, {"src/shop/web/server.py": SERVER.replace("..settings", "shop.settings"), "src/shop/settings.py": "NAME = 'x'\n"})
    service = discover.inspect(str(tmp_path))["suggestion"]["services"][0]
    assert (service["cwd"], service["target"]) == ("src", "shop.web.server")
    write(tmp_path, {"src/shop/web/server.py": "from fastapi import FastAPI\nfrom shop import settings\napi = FastAPI()\n"})
    service = discover.inspect(str(tmp_path))["suggestion"]["services"][0]
    assert (service["cwd"], service["args"][0]) == ("src", "shop.web.server:api")


def test_a_program_inside_a_package_runs_as_a_module(tmp_path):
    write(tmp_path, {"backend/shop/__init__.py": "__version__ = '1'\n",
                     "backend/shop/config.py": "import os\nDEFAULT_PORT = int(os.environ.get('SHOP_PORT', '5100'))\n",
                     "backend/shop/server.py": "import uvicorn\nfrom . import __version__\nfrom .config import DEFAULT_PORT\n"
                                               "def main():\n    uvicorn.run('x', port=DEFAULT_PORT)\n"
                                               "if __name__ == '__main__':\n    main()\n"})
    service = discover.inspect(str(tmp_path))["suggestion"]["services"][0]
    assert (service["name"], service["cwd"], service["target"], service["module"], service["port"]) == (
        "shop", "backend", "shop.server", True, 5100)


def test_changes_are_noticed(tmp_path):
    write(tmp_path, {"main.py": "print(1)\n"})
    site = fake_venv(tmp_path / ".venv")
    site.mkdir(parents=True)
    _, found = survey(tmp_path)
    assert not found.changed()
    package(site, "new")
    assert found.changed()


@pytest.fixture
def wheel(tmp_path):
    """A tiny package to install without the internet."""
    folder = write(tmp_path / "Gaurav's parts", {"qqq_part.py": "VALUE = 'installed'\n", "pyproject.toml":
                   "[project]\nname='qqq-part'\nversion='1.0'\n"})
    import zipfile
    path = folder / "qqq_part-1.0-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as z:
        z.write(folder / "qqq_part.py", "qqq_part.py")
        z.writestr("qqq_part-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: qqq-part\nVersion: 1.0\n")
        z.writestr("qqq_part-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr("qqq_part-1.0.dist-info/RECORD", "")
    return path


def test_install_then_start(omni, root, wheel):
    write(root, {"main.py": "import qqq_part, time\nprint(qqq_part.VALUE, flush=True)\ntime.sleep(60)\n",
                 "requirements.txt": f"--no-index\n--find-links {wheel.parent.as_uri()}\nqqq-part\n",
                 ".env.example": "PORT=1\n"})
    pid = register(omni, root, {"name": "job", "runner": "python", "target": "main.py", "runtime": ".venv", "stop": {"grace": 3}})
    waiting = {i["kind"]: i["status"] for i in omni.view(pid)["needs"]}
    assert waiting == {"python": "ready", "packages": "install", "env": "install"}
    assert not (root / ".venv").exists()  # looking never installs
    op = finish(omni.setup(pid), 120)
    assert op.status == "succeeded", (op.view(), omni.service_tail(pid, "~setup"))
    assert [s["status"] for s in op.steps] == ["done"] * 3
    view = omni.view(pid)
    assert view["state"] == "stopped" and {i["status"] for i in view["needs"]} == {"ready"}
    assert finish(omni.start(pid)).status == "succeeded"
    assert "installed" in text_of(omni, pid, "job")
    with pytest.raises(Exception, match="Stop the project"):
        omni.setup(pid)
    finish(omni.stop(pid))


def test_a_failed_install_says_why(omni, root):
    write(root, {"main.py": "print(1)\n", "requirements.txt": "--no-index\nqqq-missing\n"})
    pid = register(omni, root, {"name": "job", "runner": "python", "target": "main.py", "runtime": ".venv"})
    op = finish(omni.setup(pid), 120)
    assert op.status == "failed" and "qqq-missing" in op.error
    assert omni.view(pid)["state"] == "stopped"


def test_cancelling_an_install(omni, root):
    write(root, {"main.py": "print(1)\n", "requirements.txt": "--no-index\nqqq-missing\n"})
    pid = register(omni, root, {"name": "job", "runner": "python", "target": "main.py", "runtime": ".venv"})
    op = omni.setup(pid)
    with pytest.raises(Exception, match="install to finish"):
        omni.start(pid)
    finish(omni.stop(pid))
    assert op.status == "cancelled" and omni.view(pid)["state"] == "stopped"


# -- choosing what to run, and giving each service its own port ---------------------------------------------

VITE = json.dumps({"scripts": {"dev": "vite"}, "devDependencies": {"vite": "1"}})
CRA = json.dumps({"scripts": {"start": "react-scripts start"}, "dependencies": {"react-scripts": "5"}})
FASTAPI = "from fastapi import FastAPI\napp = FastAPI()\n"


def plan(root: Path, elsewhere=None) -> tuple[dict, dict]:
    result = discover.inspect(str(root), elsewhere)
    included = {s["name"]: s for s in result["suggestion"]["services"]}
    return included, {f["service"]["name"]: f for f in result["found"] if f["optional"]}


def test_one_backend_reached_from_two_folders_is_one_service(tmp_path):
    write(tmp_path, {"backend/__init__.py": "", "backend/app/__init__.py": "", "backend/app/main.py": FASTAPI,
                     "frontend/package.json": VITE})
    included, _ = plan(tmp_path)
    assert sorted(included) == ["api", "web"]
    assert included["api"]["args"][0] == "backend.app.main:app" and included["web"]["depends_on"] == ["api"]


def test_copies_tests_and_phone_apps_are_left_out_with_a_reason(tmp_path):
    (tmp_path / ".git").mkdir()
    write(tmp_path, {"api/main.py": FASTAPI, "frontend/package.json": CRA, "test-app/package.json": CRA,
                     "mobile-app/package.json": json.dumps({"scripts": {"start": "react-native start"},
                                                            "dependencies": {"react-native": "1"}}),
                     "shop-github/api/main.py": FASTAPI + "# copy\n", "shop-github/frontend/package.json": CRA})
    (tmp_path / "shop-github" / ".git").mkdir()
    included, left = plan(tmp_path)
    assert sorted(included) == ["api", "web"]
    assert included["web"]["env"] == {"BROWSER": "none", "PORT": "3000"}
    reasons = {f["service"]["cwd"]: f["skipped"] for f in left.values()}
    assert "tests or samples" in reasons["test-app"]
    assert "phone app" in reasons["mobile-app"]
    assert "separate git repository" in reasons["shop-github/api"]


def test_a_root_script_that_only_starts_a_member_is_left_out(tmp_path):
    write(tmp_path, {"package.json": json.dumps({"workspaces": ["apps/*"], "scripts": {"dev": "npm --workspace apps/desktop run dev"}}),
                     "apps/desktop/package.json": VITE})
    included, left = plan(tmp_path)
    assert list(included) == ["web"] and included["web"]["cwd"] == "apps/desktop"
    assert "only starts web" in next(iter(left.values()))["skipped"]


def test_a_website_a_backend_already_serves_is_optional(tmp_path):
    write(tmp_path, {"app.py": "PORT = 8810\nAPP = ROOT / 'web'  # production build of frontend/ (npm run build)\n"
                               "if __name__ == '__main__':\n    serve_forever()\n",
                     "frontend/package.json": VITE})
    included, left = plan(tmp_path)
    assert list(included) == ["app"] and "already serves the built website" in left["web"]["skipped"]


def test_services_sharing_a_port_are_moved_apart_unless_something_points_at_it(tmp_path):
    write(tmp_path, {"admin/package.json": VITE, "shop/package.json": VITE, "api/main.py": FASTAPI,
                     "worker/main.py": FASTAPI + "# second api\n"})
    included, _ = plan(tmp_path)
    ports = sorted(s["port"] for s in included.values())
    assert len(set(ports)) == len(ports) == 4
    moved = next(s for s in included.values() if s["runner"] == "npm" and s["port"] != 5173)
    assert moved["args"] == ["--port", str(moved["port"]), "--strictPort"]
    assert included["api"]["port"] == 8000 and included["api-2"]["args"][1:] == ["--port", "8001"]

    # The website's settings point at the API, so the API stays on 8000 even when another project has it.
    write(tmp_path, {"shop/.env": "VITE_API=http://127.0.0.1:8000\n"})
    included, _ = plan(tmp_path, {8000: "other (api)", 5173: "other (web)"})
    api = next(s for s in included.values() if s["port"] == 8000)
    assert api["name"] in included["web-2"]["depends_on"]
    assert all(s["port"] != 5173 for s in included.values() if s["runner"] == "npm")


def test_vite_is_told_its_port_so_it_cant_drift(tmp_path):
    write(tmp_path, {"package.json": VITE, "vite.config.ts": "export default { server: { port: 5199 } }"})
    included, _ = plan(tmp_path)
    assert included["web"]["args"] == ["--port", "5199", "--strictPort"]


def test_left_out_services_get_free_ports_so_including_one_works(tmp_path):
    write(tmp_path, {"api/main.py": FASTAPI, "frontend/package.json": CRA, "frontend/.env": "REACT_APP_API=http://127.0.0.1:8000\n",
                     "test-app/package.json": CRA, "shop-copy/api/main.py": FASTAPI + "# copy\n"})
    result = discover.inspect(str(tmp_path))
    ports = [f["service"]["port"] for f in result["found"] if f["service"].get("port")]
    assert len(ports) == len(set(ports)), ports
    left = {f["service"]["cwd"]: f["service"] for f in result["found"] if f["optional"]}
    assert left["test-app"]["env"]["PORT"] == str(left["test-app"]["port"]) and left["shop-copy/api"]["args"][-1] == "8001"
