"""Turning a service definition into an exact command, environment and checklist."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import pywintypes
import win32api
import win32con
import win32profile
import win32security
from dotenv import dotenv_values

from . import net
from .models import BROWSER_BLOCKED_PORTS, RESERVED_ENV, SECRET_NAME, Definition, Service


class LaunchError(Exception):
    """Something the user can fix, phrased for the dashboard."""

    def __init__(self, message: str, fix: str = ""):
        super().__init__(message)
        self.fix = fix


@dataclass
class Plan:
    cmdline: str
    application: str | None
    cwd: str
    env: dict[str, str]
    given: dict[str, str] = field(default_factory=dict)  # variables from the env file and definition
    display: str = ""


# -- paths ------------------------------------------------------------------

def inside(root: str | Path, relative: str) -> Path:
    """Resolve a path that must stay within the project folder."""
    base = Path(root).resolve()
    path = (base / relative).resolve()
    if path != base and base not in path.parents:
        raise LaunchError(f"'{relative}' is outside the project folder.", "Choose a path inside the project.")
    return path


def system_environment() -> dict[str, str]:
    """A fresh copy of the signed-in user's environment.

    Read from Windows rather than from this process, so services see current
    PATH entries and never inherit anything belonging to Omni.
    """
    try:
        token = win32security.OpenProcessToken(
            win32api.GetCurrentProcess(), win32con.TOKEN_QUERY | win32con.TOKEN_DUPLICATE)
        env = dict(win32profile.CreateEnvironmentBlock(token, False))
    except pywintypes.error:
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("OMNI_", "NPM_")) and k.upper() not in ("VIRTUAL_ENV", "PYTHONHOME")}
    return {k: v for k, v in env.items() if k and not k.startswith("=")}


def set_var(env: dict[str, str], key: str, value: str) -> None:
    """Windows variable names ignore case, so replace any other spelling."""
    for existing in [k for k in env if k.upper() == key.upper()]:
        del env[existing]
    env[key] = value


def get_var(env: dict[str, str], key: str) -> str:
    return next((v for k, v in env.items() if k.upper() == key.upper()), "")


# -- runtimes ---------------------------------------------------------------

def python_interpreter(runtime: str, root: str) -> tuple[Path, Path | None]:
    """Resolve a virtual environment folder or interpreter. Returns (python, venv)."""
    path = Path(runtime) if os.path.isabs(runtime) else Path(root) / runtime
    if path.is_dir():
        found = next((p for p in (path / "Scripts" / "python.exe", path / "python.exe") if p.is_file()), None)
        if not found:
            raise LaunchError(f"There's no Python in {path}.", "Create the virtual environment again, or choose another.")
        path = found
    if not path.is_file():
        raise LaunchError(f"Python wasn't found at {path}.", "Choose an interpreter that exists on this computer.")
    if path.name.lower() not in ("python.exe", "pythonw.exe", "python3.exe", "pypy.exe", "pypy3.exe"):
        raise LaunchError(f"{path.name} isn't a Python interpreter.", "Choose python.exe or a virtual environment folder.")
    venv = path.parent.parent if (path.parent.parent / "pyvenv.cfg").is_file() else None
    return path, venv


def node_interpreter(runtime: str | None, root: str, search: str) -> Path:
    if runtime:
        path = Path(runtime) if os.path.isabs(runtime) else Path(root) / runtime
        path = path / "node.exe" if path.is_dir() else path
        if not path.is_file():
            raise LaunchError(f"Node.js wasn't found at {path}.", "Choose a Node.js that exists on this computer.")
        return path
    found = shutil.which("node.exe", path=search)
    if not found:
        raise LaunchError("Node.js isn't installed, or isn't on PATH.", "Install Node.js or choose its folder.")
    return Path(found)


def batch_command(script: str, args: list[str]) -> tuple[str, str]:
    """A cmd.exe command line for a .cmd/.bat file.

    cmd.exe re-reads its arguments, so anything that can break out of double
    quotes is refused instead of guessed at.
    """
    for value in (script, *args):
        if any(c in value for c in '"%\r\n'):
            raise LaunchError(f"A batch file can't safely receive this argument: {value}",
                              'Remove any " or % from the arguments.')
    shell = os.path.join(win32api.GetSystemDirectory(), "cmd.exe")
    inner = " ".join(f'"{value}"' for value in (script, *args))
    return f'"{shell}" /d /s /c "{inner}"', shell


def read_package(folder: Path) -> dict:
    try:
        data = json.loads((folder / "package.json").read_text("utf-8-sig"))
    except FileNotFoundError:
        raise LaunchError(f"There's no package.json in {folder}.", "Check the service's folder.") from None
    except (OSError, ValueError):
        raise LaunchError(f"package.json in {folder} can't be read.", "Fix the file, then try again.") from None
    return data if isinstance(data, dict) else {}


def npm_scripts(folder: Path) -> dict[str, str]:
    scripts = read_package(folder).get("scripts")
    return {k: v for k, v in scripts.items() if isinstance(v, str)} if isinstance(scripts, dict) else {}


def tracked_scripts(definition: Definition, root: str) -> dict[str, str]:
    """The package.json scripts this project runs, including npm's pre/post hooks."""
    out = {}
    for service in definition.services:
        if service.runner != "npm":
            continue
        try:
            scripts = npm_scripts(inside(root, service.cwd))
        except LaunchError:
            continue
        for name in (f"pre{service.target}", service.target, f"post{service.target}"):
            if name in scripts:
                out[f"{service.name} / {name}"] = scripts[name]
    return out


def package_command(name: str, node: Path, search: str, tail: list[str]) -> tuple[str, str]:
    """(application, command line) for npm, pnpm or Yarn."""
    manager = shutil.which(f"{name}.cmd", path=search) or shutil.which(f"{name}.exe", path=search)
    if not manager:
        raise LaunchError(f"{name} isn't installed, or isn't on PATH.",
                          f"Install {name}, or choose another package manager.")
    cli = Path(manager).parent / "node_modules" / "npm" / "bin" / "npm-cli.js"
    if name == "npm" and cli.is_file():
        # Running npm through node directly avoids an extra cmd.exe layer.
        argv = [str(node), str(cli), *tail]
        return argv[0], subprocess.list2cmdline(argv)
    if manager.lower().endswith(".exe"):
        return manager, subprocess.list2cmdline([manager, *tail])
    cmdline, application = batch_command(manager, tail)
    return application, cmdline


# -- building a launch ------------------------------------------------------

def build_plan(service: Service, root: str, overrides: dict | None = None) -> Plan:
    runtime = (overrides or {}).get(service.name, {}).get("runtime") or service.runtime
    cwd = inside(root, service.cwd)
    if not cwd.is_dir():
        raise LaunchError(f"The folder {cwd} doesn't exist.", "Check the service's folder.")

    env = system_environment()
    search = get_var(env, "PATH")
    set_var(env, "PYTHONUNBUFFERED", "1")
    set_var(env, "PYTHONUTF8", "1")
    if service.color:
        set_var(env, "FORCE_COLOR", "1")
        set_var(env, "CLICOLOR_FORCE", "1")
    else:
        set_var(env, "NO_COLOR", "1")
        set_var(env, "FORCE_COLOR", "0")

    application: str | None = None
    if service.runner == "python":
        python, venv = python_interpreter(runtime or "", root)
        search = os.pathsep.join([str(python.parent), search])
        if venv:
            set_var(env, "VIRTUAL_ENV", str(venv))
        if service.module:
            argv = [str(python), "-m", service.target, *service.args]
        else:
            script = inside(root, os.path.join(service.cwd, service.target))
            if not script.is_file():
                raise LaunchError(f"{script} doesn't exist.", "Check the script's path.")
            argv = [str(python), str(script), *service.args]
        application, cmdline = argv[0], subprocess.list2cmdline(argv)
    elif service.runner == "node":
        node = node_interpreter(runtime, root, search)
        script = inside(root, os.path.join(service.cwd, service.target))
        if not script.is_file():
            raise LaunchError(f"{script} doesn't exist.", "Check the script's path.")
        search = os.pathsep.join([str(node.parent), search])
        argv = [str(node), str(script), *service.args]
        application, cmdline = argv[0], subprocess.list2cmdline(argv)
    elif service.runner == "npm":
        node = node_interpreter(runtime, root, search)
        search = os.pathsep.join([str(node.parent), search])
        if service.target not in npm_scripts(cwd):
            raise LaunchError(f"package.json has no script called '{service.target}'.",
                              "Choose one of the scripts in package.json.")
        tail = ["run", service.target]
        if service.args:
            tail += (["--"] if service.package_manager == "npm" else []) + service.args
        application, cmdline = package_command(service.package_manager, node, search, tail)
    else:
        target = service.target
        if os.path.isabs(target):
            found = target if os.path.isfile(target) else None
        elif any(sep in target for sep in "/\\"):
            path = inside(root, os.path.join(service.cwd, target))
            found = str(path) if path.is_file() else None
        else:
            local = cwd / target
            found = str(local) if local.is_file() else shutil.which(target, path=search)
        if not found:
            raise LaunchError(f"'{target}' wasn't found.", "Check the name or give its full path.")
        kind = os.path.splitext(found)[1].lower()
        if kind in (".cmd", ".bat"):
            cmdline, application = batch_command(found, service.args)
        elif kind == ".exe":
            application, cmdline = found, subprocess.list2cmdline([found, *service.args])
        elif kind == ".ps1":
            application = os.path.join(win32api.GetSystemDirectory(), r"WindowsPowerShell\v1.0\powershell.exe")
            cmdline = subprocess.list2cmdline(
                [application, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", found, *service.args])
        else:
            raise LaunchError(f"Omni can't run {os.path.basename(found)} directly.",
                              "Use an .exe, .cmd, .bat or .ps1 file, or pick the Python or Node runner.")

    set_var(env, "PATH", search)

    given: dict[str, str] = {}
    if service.env_file:
        path = inside(root, service.env_file)
        if not path.is_file():
            raise LaunchError(f"The environment file {service.env_file} doesn't exist.", "Create it or clear the setting.")
        for key, value in dotenv_values(path, interpolate=False, encoding="utf-8-sig").items():
            if value is not None and key.upper() not in RESERVED_ENV and "\0" not in value:
                given[key] = value
    given.update(service.env)
    for key, value in given.items():
        set_var(env, key, value)

    return Plan(cmdline, application, str(cwd), env, given, describe(service))


def describe(service: Service) -> str:
    """The command as a person would type it."""
    args = subprocess.list2cmdline(service.args)
    head = {
        "python": f"python {'-m ' if service.module else ''}{service.target}",
        "node": f"node {service.target}",
        "npm": f"{service.package_manager} run {service.target}" + (" --" if args and service.package_manager == "npm" else ""),
        "executable": service.target,
    }[service.runner]
    return f"{head} {args}".strip()


# -- preflight --------------------------------------------------------------

# -- moving a service to another port ----------------------------------------

def _port_flag(service: Service, root: str) -> str | None:
    """How this service is told its port, when Omni can change it safely."""
    args = service.args
    for flag in ("--port", "--server.port", "-p"):
        if flag in args and args.index(flag) + 1 < len(args) and args[args.index(flag) + 1] == str(service.port):
            return flag
    if service.runner == "python" and len(args) >= 2 and args[0] == "runserver" and args[1].endswith(str(service.port)):
        return "runserver"
    if service.runner == "npm" and not args:
        try:
            command = npm_scripts(inside(root, service.cwd)).get(service.target, "")
        except LaunchError:
            return None
        if re.search(r"^\s*vite(\s+(dev|serve))?\s*$", command):
            return "vite"
        if re.search(r"^\s*next\s+dev\b", command) and "-p" not in command and "--port" not in command:
            return "next"
    return None


def free_port(start: int, avoid: set[int]) -> int:
    """The next port after start that nothing in Omni or on this PC uses."""
    busy = {item.port for item in net.listeners()}
    port = start + 1
    while (port in avoid or port in busy or port in BROWSER_BLOCKED_PORTS or net.port_reserved_by_windows(port)) \
            and port < 65535:
        port += 1
    return port


def move_port(definition: Definition, root: str, name: str, port: int) -> dict | None:
    """The definition with one service moved to another port, or None when it can't be moved safely."""
    data = definition.model_dump()
    service = next((s for s in definition.services if s.name == name), None)
    if not service or not service.port:
        return None
    how = _port_flag(service, root)
    if not how:
        return None
    old, entry = service.port, next(s for s in data["services"] if s["name"] == name)
    args = entry["args"]
    if how == "runserver":
        args[1] = args[1][: -len(str(old))] + str(port)
    elif how == "vite":
        entry["args"] = ["--port", str(port), "--strictPort"]
    elif how == "next":
        entry["args"] = ["-p", str(port)]
    else:
        args[args.index(how) + 1] = str(port)
    entry["port"] = port
    if definition.url and urlsplit(definition.url).port == old:
        data["url"] = definition.url.replace(f":{old}", f":{port}", 1)
    return data


def _with_move(issue: dict, service: Service, root: str) -> dict:
    if _port_flag(service, root):
        issue["movable"] = True
        issue["fix"] += f" Or let Omni move {service.name} to a free port."
    return issue


def _issue(service: str | None, message: str, fix: str = "", level: str = "block", **extra) -> dict:
    return {"service": service, "level": level, "message": message, "fix": fix, **extra}


def preflight(definition: Definition, root: str, overrides: dict, omni_port: int,
              reserved: dict[int, str] | None = None) -> list[dict]:
    """Everything that would stop a start, checked before anything is launched."""
    if not os.path.isdir(root):
        return [_issue(None, f"The project folder {root} doesn't exist.", "Reconnect the drive or restore the folder.")]
    issues: list[dict] = []
    website_port = urlsplit(definition.url).port if definition.url else None
    if website_port in BROWSER_BLOCKED_PORTS:
        issues.append(_issue(None, f"Browsers refuse to open port {website_port}.",
                             "Move the website to another port.", "warn"))
    for service in definition.services:
        try:
            build_plan(service, root, overrides)
        except LaunchError as error:
            issues.append(_issue(service.name, str(error), error.fix))
            continue
        issues += _warnings(service, root, overrides)
        if not service.port:
            continue
        if service.port == omni_port:
            issues.append(_issue(service.name, f"Port {service.port} is used by Omni itself.",
                                 "Give this service another port, or change Omni's port in Settings."))
        elif reserved and service.port in reserved:
            issues.append(_with_move(_issue(service.name, f"Port {service.port} is in use by {reserved[service.port]}.",
                                            f"Stop {reserved[service.port]} first, or change one of the ports."),
                                     service, root))
        elif owner := net.describe_owner(service.port, root):
            who = f"{owner['name'] or 'another program'}" + (f" (process {owner['pid']})" if owner["pid"] else "")
            issue = _issue(service.name, f"Port {service.port} is already in use by {who}.",
                           "Close that program, then start again. Omni won't close it for you.", owner=owner)
            issues.append(issue if owner.get("likely") else _with_move(issue, service, root))
        elif net.port_reserved_by_windows(service.port):
            issues.append(_issue(service.name, f"Windows has reserved port {service.port}.",
                                 "Choose another port. Hyper-V and WSL often reserve ranges."))
    return issues


def _warnings(service: Service, root: str, overrides: dict) -> list[dict]:
    """Likely problems that don't justify refusing to start."""
    out = []
    cwd = inside(root, service.cwd)
    if service.runner == "npm":
        package = read_package(cwd)
        if package.get("dependencies") or package.get("devDependencies"):
            base = Path(root).resolve()
            folders = [cwd, *[p for p in cwd.parents if p == base or base in p.parents]]
            if not any((f / "node_modules").is_dir() or (f / ".pnp.cjs").is_file() for f in folders):
                out.append(_issue(service.name, "Its packages don't look installed.",
                                  f"Run {service.package_manager} install in {cwd}.", "warn"))
    if service.runner == "python" and service.module:
        runtime = overrides.get(service.name, {}).get("runtime") or service.runtime or ""
        _, venv = python_interpreter(runtime, root)
        top = service.target.split(".")[0]
        if venv:
            places = [cwd, venv / "Lib" / "site-packages"]
            if not any((p / top).is_dir() or (p / f"{top}.py").is_file() for p in places):
                out.append(_issue(service.name, f"'{top}' doesn't look installed in this virtual environment.",
                                  f"Run pip install {top} in {venv}.", "warn"))
    for key in service.env:
        if SECRET_NAME.search(key):
            out.append(_issue(service.name, f"{key} looks like a secret stored in the project definition.",
                              "Move it to an environment file such as .env.", "warn"))
    return out


# -- editor -----------------------------------------------------------------

def find_editor(configured: str | None) -> str | None:
    """Locate Code.exe. A configured path wins, even when it's wrong."""
    if configured:
        return configured if os.path.isfile(configured) else None
    env = system_environment()
    candidates = []
    shim = shutil.which("code.cmd", path=get_var(env, "PATH"))
    if shim:
        candidates.append(Path(shim).parent.parent / "Code.exe")
    for base, rest in ((get_var(env, "LOCALAPPDATA"), "Programs"), (get_var(env, "ProgramFiles"), "")):
        if base:
            candidates.append(Path(base) / rest / "Microsoft VS Code" / "Code.exe")
    return next((str(p) for p in candidates if p.is_file()), None)


def open_editor(configured: str | None, root: str, file: str | None = None) -> None:
    editor = find_editor(configured)
    if not editor:
        raise LaunchError("VS Code wasn't found.", "Install it, or set its path in Settings.")
    # Started outside every service job, so stopping a project leaves it open.
    subprocess.Popen([editor, root, *([file] if file else [])], cwd=root, env=system_environment(), close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def open_url(url: str) -> None:
    os.startfile(url)  # the user's default browser
