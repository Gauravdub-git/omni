"""Suggest services by reading a folder. Nothing here ever runs project code.

Reading a folder happens in four passes:

1. collect: every place something could be started from, one candidate each;
2. sort out: drop exact duplicates, and leave out (with a reason the person can read) anything that
   looks like tests, samples, a second copy of the project, a phone app, a script that only starts
   another candidate, or a website a backend already serves;
3. wire: a website waits for the backends it talks to;
4. ports: every service gets a port of its own. Only a port nothing else refers to is moved, and only
   in a way the framework honours, so a CORS list or a proxy target never ends up pointing nowhere.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from . import needs, net
from .launch import LaunchError, npm_scripts, read_package
from .models import BROWSER_BLOCKED_PORTS, Definition, Service
from .registry import YAML_NAME, ApiError, read_yaml

SKIP = {"node_modules", ".git", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next", "target",
        "site-packages", ".idea", ".vscode", "coverage", ".cache", "$RECYCLE.BIN", "System Volume Information"}
ENTRY_FILES = ("main.py", "app.py", "server.py", "api.py", "run.py", "wsgi.py", "asgi.py", "manage.py",
               "streamlit_app.py", "dashboard.py", "agent.py", "bot.py", "worker.py")
SCRIPT_ORDER = ("dev", "start", "serve", "develop", "preview")
MAX_READ = 300_000
MAX_FOUND = 30
# Folders that hold tests, samples or old copies instead of the program itself.
ASIDE = {"test", "tests", "__tests__", "testing", "test-app", "test-apps", "test-repos", "e2e", "examples", "example",
         "samples", "sample", "docs", "doc", "fixtures", "playground", "sandbox", "scratch", "benchmarks", "bench",
         "archive", "archived", "old", "backup", "backups", "legacy", "deprecated", "tmp", "temp"}
COPY_NAME = re.compile(r"(?:[-_ .](?:copy|old|backup|bak|orig|original|clone|github|archive)|\s?\(\d+\))$|^copy of ", re.I)
DELEGATES = re.compile(r"--workspace\b|\s-w\s|--filter\b|--prefix\b|\bcd\s|--cwd\b|\bconcurrently\b|\bnpm-run-all\b|\brun-p\b")
RUNS_ALL = re.compile(r"\b(turbo|nx|lerna)\b")
LOOPBACK_PORT = re.compile(r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])\s*:\s*(\d{2,5})\b")
READS_PORT_PY = re.compile(r"""(?:environ(?:\.get)?\s*[\(\[]\s*|getenv\s*\(\s*)["'](?:[A-Z_]*_)?PORT["']""")
# A FastAPI app with a page of its own opens there; one without opens on its interactive API docs.
OWN_PAGE = re.compile(r"""\.(?:get|route|api_route)\(\s*["']/["']|StaticFiles|HTMLResponse|Jinja2Templates|\.mount\(\s*["']/["']""")
READS_PORT_JS = re.compile(r"process\.env\.PORT\b|process\.env\[['\"]PORT['\"]\]")
CODE_SUFFIXES = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".json", ".toml", ".yaml",
                 ".yml", ".cfg", ".ini", ".env"}


def _read(path: Path) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(MAX_READ)
    except OSError:
        return ""


def _children(folder: Path) -> list[Path]:
    try:
        return sorted((p for p in folder.iterdir()
                       if p.is_dir() and p.name not in SKIP and not p.name.startswith(".") and not p.is_symlink()),
                      key=lambda p: p.name.lower())
    except OSError:
        return []


def _folders(root: Path, depth: int) -> list[Path]:
    out, level = [root], [root]
    for _ in range(depth):
        level = [c for parent in level for c in _children(parent)][:250]
        out += level
    return out[:500]


def _relative(path: Path, root: Path) -> str:
    return "." if path == root else path.relative_to(root).as_posix()


def _env_file(folder: Path, root: Path) -> str | None:
    for name in (".env.local", ".env"):
        if (folder / name).is_file():
            return _relative(folder / name, root)
    return None


def _port_in(text: str) -> int | None:
    match = (re.search(r"""["']--port["'][^)\n]*\bdefault\s*=\s*(\d{2,5})\b""", text)
             or re.search(r"""^\s*[A-Z_]*PORT\s*=\s*[^\n]{0,60}?\b(\d{4,5})\b""", text, re.M)
             or re.search(r"(?:--port[ =]|-p |\bPORT=|\bport\s*[:=]\s*)(\d{2,5})\b", text)
             or re.search(r"PORT\s*(?:\|\||\?\?)\s*(\d{4,5})\b", text)
             or re.search(r"\.listen\(\s*(\d{4,5})\b", text))
    return int(match[1]) if match and 0 < int(match[1]) < 65536 else None


def _unique(name: str, taken: set[str]) -> str:
    name = re.sub(r"[^A-Za-z0-9 _-]+", "-", name).strip(" -_")[:36] or "service"
    candidate, n = name, 2
    while candidate.lower() in taken:
        candidate, n = f"{name}-{n}", n + 1
    taken.add(candidate.lower())
    return candidate


def _digest(text: str) -> str:
    return hashlib.sha1(re.sub(r"\s+", "", text).encode("utf-8", "replace")).hexdigest()


# -- 1. collect ---------------------------------------------------------------

def _node_entry(folder: Path, command: str, package: dict) -> Path | None:
    """The file a Node server script runs, to see how it picks its port."""
    match = re.search(r"\b(?:node|nodemon|tsx|ts-node|bun)(?:\s+watch)?\s+(?:--\S+\s+)*([\w./\\-]+\.(?:m?js|cjs|ts|mts))", command)
    for name in ([match[1]] if match else []) + [package.get("main") or "", "server.js", "index.js", "src/server.ts",
                                                    "src/index.ts", "src/server.js", "src/index.js", "app.js"]:
        if name and (folder / name).is_file():
            return folder / name
    return None


def _node_service(folder: Path, root: Path, taken: set[str]) -> dict | None:
    try:
        package, scripts = read_package(folder), npm_scripts(folder)
    except LaunchError:
        return None
    script = next((s for s in SCRIPT_ORDER if s in scripts), None)
    if not script:
        return None
    command = scripts[script]
    packages = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
    port, kind, adjust = _port_in(command), "Node app", None
    configs = " ".join(_read(p) for p in folder.glob("vite.config.*"))
    fixed = bool(re.search(r"(?:--port|\s-p)[ =]?\d", command))
    if re.search(r"\bvite\b", command) or ("vite" in packages and "vite" in command):
        port, kind = port or _port_in(configs) or (4173 if script == "preview" else 5173), "Vite website"
        adjust = "vite" if re.match(r"\s*vite(\s+(dev|serve|preview))?(\s+--\S+)*\s*$", command) and not fixed else None
    elif re.search(r"\bnext\b", command):
        port, kind = port or 3000, "Next.js website"
        adjust = "next" if re.match(r"\s*next\s+(dev|start)\b", command) and not fixed else None
    elif "react-scripts" in command:
        port, kind, adjust = port or 3000, "React website", "env"
    elif re.search(r"\bastro\b", command):
        port, kind = port or 4321, "Astro website"
        adjust = "flag" if re.match(r"\s*astro\s+(dev|preview)\b", command) and not fixed else None
    elif re.search(r"\bnuxt\b", command):
        port, kind = port or 3000, "Nuxt website"
        adjust = "flag" if re.match(r"\s*nuxt\s+dev\b", command) and not fixed else None
    elif re.search(r"\bng\b", command):
        port, kind = port or 4200, "Angular website"
        adjust = "flag" if re.match(r"\s*ng\s+serve\b", command) and not fixed else None
    elif any(p in packages for p in ("react-native", "expo")):
        kind = "Phone app"
    elif "electron" in packages and "electron" in command:
        kind = "Desktop app"
    elif any(p in packages for p in ("express", "fastify", "koa", "@nestjs/core", "hono", "socket.io", "ws")):
        kind = "Node server"
    entry = _node_entry(folder, command, package)
    text = _read(entry) if entry else ""
    if kind in ("Node server", "Node app") and text:
        port = port or _port_in(text)
        if READS_PORT_JS.search(text) and not fixed:
            adjust = "env"
    manager = "npm"
    for place in (folder, root):
        if (place / "pnpm-lock.yaml").is_file():
            manager = "pnpm"
        elif (place / "yarn.lock").is_file():
            manager = "yarn"
    website = "website" in kind
    name = "web" if website else ("server" if kind == "Node server" else folder.name)
    service = {"name": _unique(name, taken), "runner": "npm", "target": script, "package_manager": manager,
               "cwd": _relative(folder, root), "port": port}
    if kind == "React website":
        service["env"] = {"BROWSER": "none"}  # Omni opens the browser itself, once everything is ready
    return {"kind": kind, "why": f"package.json script '{script}': {command}", "website": website,
            "service": service, "_entry": f"{folder.resolve()}::{script}", "_folder": folder, "_command": command,
            "_packages": packages, "_text": text, "_adjust": adjust, "_digest": _digest(_read(folder / "package.json"))}


def _python_service(folder: Path, root: Path, taken: set[str]) -> dict | None:
    for filename in ENTRY_FILES:
        path = folder / filename
        for candidate in (path, folder / "app" / filename, folder / "src" / filename):
            if candidate.is_file():
                break
        else:
            continue
        if item := _describe_python(candidate, folder, root, taken):
            return item
    return None


def _describe_python(candidate: Path, folder: Path, root: Path, taken: set[str]) -> dict | None:
    """The service one Python file makes when it's run from a folder."""
    filename, text = candidate.name, _read(candidate)
    # A file inside a package (a folder with __init__.py) is started with -m from the folder above the
    # package, or its relative imports such as "from . import x" fail.
    package = candidate.parent
    while (package / "__init__.py").is_file() and package.parent != package and root in package.parents:
        package = package.parent
    packaged = package != candidate.parent
    if packaged:
        folder = package
    base = {"runner": "python", "cwd": _relative(folder, root), "env_file": _env_file(folder, root) or _env_file(root, root)}
    relative = candidate.relative_to(folder)
    dotted = ".".join(relative.with_suffix("").parts)
    port = _port_in(text) or (_port_nearby(candidate, folder) if packaged else None)
    where = _relative(candidate, root)
    extra = {"_entry": str(candidate.resolve()), "_folder": candidate.parent, "_text": text, "_digest": _digest(text)}
    env_port = "env" if READS_PORT_PY.search(text) else None
    asgi = re.search(r"^(\w+)\s*(?::[^=]+)?=\s*(?:fastapi\.)?(FastAPI|Starlette)\(", text, re.M)
    if asgi:
        return {"kind": "FastAPI service" if asgi[2] == "FastAPI" else "Starlette service",
                "why": f"{where} creates a {asgi[2]} app", "website": False, "_adjust": "--port",
                "_docs": asgi[2] == "FastAPI" and not OWN_PAGE.search(text),
                "service": {**base, "name": _unique("api", taken), "target": "uvicorn", "module": True,
                            "args": [f"{dotted}:{asgi[1]}", "--port", str(port or 8000)], "port": port or 8000}, **extra}
    if filename == "manage.py" and "django" in text.lower():
        return {"kind": "Django site", "why": f"{where} is a Django manage.py", "website": True, "_adjust": "django",
                "service": {**base, "name": _unique("django", taken), "target": relative.as_posix(),
                            "args": ["runserver", "8000", "--noreload"], "port": 8000}, **extra}
    if re.search(r"^\s*import streamlit|^\s*from streamlit", text, re.M):
        return {"kind": "Streamlit app", "why": f"{where} imports Streamlit", "website": True, "_adjust": "--server.port",
                "service": {**base, "name": _unique("streamlit", taken), "target": "streamlit", "module": True,
                            "args": ["run", relative.as_posix(), "--server.port", "8501", "--server.headless", "true"],
                            "port": 8501}, **extra}
    flask = re.search(r"^(\w+)\s*=\s*Flask\(", text, re.M)
    if flask:
        return {"kind": "Flask app", "why": f"{where} creates a Flask app", "website": True, "_adjust": "--port",
                "service": {**base, "name": _unique("flask", taken), "target": "flask", "module": True,
                            "args": ["--app", f"{dotted}:{flask[1]}", "run", "--port", str(port or 5000)],
                            "port": port or 5000}, **extra}
    serves = "run(" in text or "listen" in text or "uvicorn" in text or "serve_forever" in text
    if packaged and MAIN_GUARD.search(text):
        return {"kind": "Python program", "why": f"{where} is part of the {relative.parts[0]} package, so it runs as a module",
                "website": False, "_adjust": env_port,
                "service": {**base, "name": _unique(relative.parts[0], taken), "target": dotted, "module": True,
                            "port": port if port and serves else None}, **extra}
    if "__main__" in text or filename in ("agent.py", "bot.py", "worker.py", "run.py"):
        return {"kind": "Python script", "why": f"{where} can be run directly", "website": False, "_adjust": env_port,
                "service": {**base, "name": _unique(candidate.stem if folder == root else folder.name, taken),
                            "target": relative.as_posix(), "port": port if port and serves else None}, **extra}
    return None


WEB_APP = re.compile(r"^\w+\s*(?::[^=]+)?=\s*(?:\w+\.)?(FastAPI|Starlette|Flask)\(", re.M)
MAIN_GUARD = re.compile(r"^if\s+__name__\s*==\s*[\"']__main__[\"']", re.M)
ONE_OFF = re.compile(r"(check|test|help|version|export|import|migrat|init|setup|install|seed|list|dry)", re.I)


def _aside(folder: Path, root: Path) -> str | None:
    """The part of the path that says a folder holds tests or samples instead of the program itself."""
    for part in folder.relative_to(root).parts:
        low = part.lower()
        if low in ASIDE or low.startswith(("test-", "test_", "tests-", "example-", "sample-")):
            return part
    return None


def _documented(root: Path) -> list[tuple[Path, str, list[str]]]:
    """Commands like ``python -m shop.server --live`` in the README that run the project's own files."""
    out = []
    for readme in sorted(root.glob("README*"))[:3]:
        for module, rest in re.findall(r"\bpython(?:3|\.exe)?\s+-m\s+([A-Za-z_][\w.]*)([^\n`|]*)", _read(readme)):
            path = root.joinpath(*module.split("."))
            path = next((p for p in (path.with_name(path.name + ".py"), path / "__main__.py") if p.is_file()), None)
            args = [a.strip("\"'") for a in rest.split("#")[0].split()]
            if path and not any(re.search(r"[<>&;$]", a) for a in args) and not ONE_OFF.search(" ".join([module, *args])):
                out.append((path, module, args))
    return out


def _deep_python(root: Path, taken: set[str]) -> dict | None:
    """The main program of a package whose entry file sits deeper than the usual places."""
    documented = _documented(root)
    files = [path for path, _, _ in documented]
    for folder in _folders(root, 5):
        if not _aside(folder, root):
            files += [folder / name for name in (*ENTRY_FILES, "__main__.py") if (folder / name).is_file()]
    runnable = [(path, _read(path)) for path in dict.fromkeys(files)]
    runnable = [(path, text) for path, text in runnable
                if WEB_APP.search(text) or MAIN_GUARD.search(text) or path.name == "__main__.py"]
    if not runnable:
        return None
    path, text = next(((p, t) for p, t in runnable if WEB_APP.search(t)), runnable[0])
    # In a src layout the packages are imported from src, unless the code or the README says otherwise.
    command = next((c for c in documented if c[0] == path), None)
    base, parts = root, path.relative_to(root).parts
    if not command and len(parts) > 2 and re.search(rf"^\s*(?:from|import)\s+{re.escape(parts[1])}\b", text, re.M):
        base = root / parts[0]
    web = WEB_APP.search(text)
    if web and not MAIN_GUARD.search(text) and path.name != "__main__.py":
        return _describe_python(path, base, root, taken)
    relative = path.relative_to(base)
    dotted = ".".join((relative.parent if path.name == "__main__.py" else relative.with_suffix("")).parts)
    if not dotted:
        return None
    args = command[2] if command else []
    port = _port_in(" ".join(args)) or _port_in(text) or (None if not web else 5000 if web[1] == "Flask" else 8000)
    why = f"{_relative(path, root)} " + (f"creates a {web[1]} app" if web else "can be run directly")
    return {"kind": f"{web[1]} service" if web else "Python program", "website": False,
            "why": why + (", started the way the README says" if command else ""),
            "_entry": str(path.resolve()), "_folder": path.parent, "_text": text, "_digest": _digest(text),
            "_adjust": "env" if READS_PORT_PY.search(text) and not command else None,
            "_docs": bool(web and web[1] == "FastAPI" and not OWN_PAGE.search(text)),
            "service": {"runner": "python", "cwd": _relative(base, root), "env_file": _env_file(root, root),
                        "name": _unique("api" if web else root.name, taken), "target": dotted, "module": True, "args": args,
                        "port": port if web or "listen" in text else None}}


def _port_nearby(entry: Path, top: Path) -> int | None:
    """A port set in the package's own settings file, such as config.py."""
    for folder in dict.fromkeys([entry.parent, *[p for p in entry.parents if top in p.parents]]):
        for name in ("config.py", "settings.py", "constants.py", "conf.py"):
            if (folder / name).is_file() and (port := _port_in(_read(folder / name))):
                return port
    return None


def _batch_files(root: Path, taken: set[str]) -> list[dict]:
    out = []
    for path in sorted([*root.glob("*.bat"), *root.glob("*.cmd")]):
        if re.search(r"(start|run|serve|dev|launch)", path.stem, re.I):
            out.append({"kind": "Batch file", "why": f"{path.name} in the project folder", "website": False,
                        "_entry": str(path.resolve()), "_folder": root, "_skip": "A launcher script. Omni prefers to start "
                        "each service itself, so it can watch and stop them one by one.",
                        "service": {"name": _unique(path.stem, taken), "runner": "executable", "target": path.name}})
    return out[:3]


def _collect(root: Path, taken: set[str]) -> list[dict]:
    found: list[dict] = []
    for folder in _folders(root, 2):
        for item in (_node_service(folder, root, taken) if (folder / "package.json").is_file() else None,
                     _python_service(folder, root, taken)):
            if item:
                found.append(item)
        if len(found) >= MAX_FOUND:
            break
    return found


# -- 2. sort out --------------------------------------------------------------

def _copy_of_project(top: Path, root: Path) -> str | None:
    """Why a top-level folder looks like a second copy of the project, if it does."""
    if top == root:
        return None
    if (root / ".git").is_dir() and (top / ".git").is_dir():
        return f"{top.name} is a separate git repository inside this one."
    if COPY_NAME.search(top.name):
        return f"{top.name} looks like a copy of the project."
    mine = {c.name.lower() for c in _children(root)}
    theirs = {c.name.lower() for c in _children(top)}
    if root.name.lower() in top.name.lower() and len(mine & theirs) >= 2:
        return f"{top.name} looks like a second copy of this project."
    return None


def _sort_out(found: list[dict], root: Path) -> list[dict]:
    # Exact duplicates: the same entry reached from two folders.
    seen: dict[str, dict] = {}
    for item in found:
        seen.setdefault(item["_entry"], item)
    found = list(seen.values())

    copies: dict[str, str | None] = {}
    for item in found:
        if item.get("_skip"):
            continue
        folder: Path = item["_folder"]
        if aside := _aside(folder, root):
            item["_skip"] = f"It's in {aside}, which looks like tests or samples."
            continue
        parts = folder.relative_to(root).parts
        if parts:
            top = root / parts[0]
            if top.name not in copies:
                copies[top.name] = _copy_of_project(top, root)
            if copies[top.name]:
                item["_skip"] = copies[top.name]
                continue
        if item["kind"] == "Phone app":
            item["_skip"] = "A phone app. It runs in Expo or an emulator rather than as a local server."

    # The same code twice, as in a copied folder under another name.
    kept: dict[str, dict] = {}
    for item in found:
        if item.get("_skip"):
            continue
        twin = kept.get(item["_digest"])
        if twin and len(item["_text"]) > 200:
            item["_skip"] = f"The same code as {twin['service']['name']} in {twin['service'].get('cwd', '.')}."
        else:
            kept.setdefault(item["_digest"], item)

    live = [i for i in found if not i.get("_skip")]
    # A root script that only starts a workspace member, which is listed on its own.
    for item in live:
        if item["service"]["runner"] != "npm" or item["service"]["cwd"] != ".":
            continue
        command = item["_command"]
        members = [i for i in live if i is not item and i["service"]["runner"] == "npm" and i["service"]["cwd"] != "."]
        named = [m for m in members if m["service"]["cwd"] in command.replace("\\", "/")
                 or re.search(rf"\b{re.escape(Path(m['service']['cwd']).name)}\b", command)]
        if named and DELEGATES.search(command):
            item["_skip"] = f"It only starts {', '.join(m['service']['name'] for m in named)}, which Omni starts itself."
        elif members and RUNS_ALL.search(command):
            for member in members:
                member["_skip"] = f"Started by {item['service']['name']} through {RUNS_ALL.search(command)[1]}."
    live = [i for i in found if not i.get("_skip")]

    # A backend that serves the built website makes the dev server optional.
    for site in [i for i in live if i["website"] and i["service"]["runner"] == "npm"]:
        name = Path(site["service"]["cwd"]).name
        if name in (".", ""):
            continue
        pattern = re.compile(rf"\b{re.escape(name)}\b[^\n]{{0,60}}\b(dist|build)\b|\b(dist|build)\b[^\n]{{0,60}}\b{re.escape(name)}\b")
        server = next((i for i in live if not i["website"] and i is not site and pattern.search(i["_text"])), None)
        if server:
            site["_skip"] = (f"{server['service']['name']} already serves the built website from {name}. "
                             "Include it to work on the website with live reload.")

    return found


# -- 3. wire ------------------------------------------------------------------

def _mentions(folder: Path, limit: int = 300) -> set[int]:
    """Loopback ports written in a service's own files: proxies, CORS lists, API addresses."""
    ports: set[int] = set()
    count = 0
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith(".")]
        if len(Path(base).relative_to(folder).parts) > 4:
            dirs[:] = []
        for name in files:
            path = Path(base) / name
            if (path.suffix.lower() in CODE_SUFFIXES or name.startswith(".env")) and path.stat().st_size < 200_000:
                ports |= {int(p) for p in LOOPBACK_PORT.findall(_read(path)[:100_000])}
                count += 1
                if count >= limit:
                    return ports
    return ports


def _wire(items: list[dict]) -> None:
    for item in items:
        item["_mentions"] = _mentions(item["_folder"])
    backends = [i for i in items if not i["website"] and i["service"].get("port")]
    for site in [i for i in items if i["website"]]:
        targets = [b for b in backends if b["service"]["port"] in site["_mentions"]]
        if not targets and len(backends) == 1 and site["service"]["runner"] == "npm":
            targets = backends
        site["service"]["depends_on"] = [b["service"]["name"] for b in targets if b is not site]


# -- 4. ports -----------------------------------------------------------------

def _retarget(item: dict, port: int) -> bool:
    """Move a service to another port the way its framework expects. False when it can't be moved."""
    how, service = item.get("_adjust"), item["service"]
    args = service.setdefault("args", [])
    if how in ("--port", "--server.port"):
        if how in args and args.index(how) + 1 < len(args):
            args[args.index(how) + 1] = str(port)
        else:
            return False
    elif how == "django":
        args[1] = str(port)
    elif how == "vite":
        service["args"] = ["--port", str(port), "--strictPort"]
    elif how == "next":
        service["args"] = ["-p", str(port)]
    elif how == "flag":
        service["args"] = ["--port", str(port)]
    elif how == "env":
        service["env"] = {**service.get("env", {}), "PORT": str(port)}
    else:
        return False
    service["port"] = port
    return True


def _pin_ports(items: list[dict]) -> None:
    """Vite and Next.js move to another port by themselves when theirs is busy, which would leave Omni
    watching the wrong one. Pass the port explicitly so a clash fails clearly instead."""
    for item in items:
        if item["service"].get("port") and (item.get("_adjust") in ("vite", "next") or item["kind"] == "React website"):
            _retarget(item, item["service"]["port"])


def _assign_ports(items: list[dict], elsewhere: dict[int, str]) -> None:
    """Give every service its own port. elsewhere: ports other projects or programs already use."""
    referenced: dict[int, list[str]] = {}
    for item in items:
        if item.get("_skip"):
            continue  # what isn't run can't break when a port moves
        for port in item["_mentions"]:
            referenced.setdefault(port, []).append(item["service"]["name"])
    here: dict[int, str] = {}

    def pinned(item: dict) -> list[str]:
        return [n for n in referenced.get(item["service"]["port"], []) if n != item["service"]["name"]]

    def free(start: int) -> int:
        port = start + 1
        while port in here or port in elsewhere or port in BROWSER_BLOCKED_PORTS or net.port_reserved_by_windows(port):
            port += 1
        return port

    # Fixed and referenced ports claim theirs first; the ones that can move, move.
    order = sorted((i for i in items if i["service"].get("port")),
                   key=lambda i: (bool(i.get("_skip")), bool(i.get("_adjust")) and not pinned(i)))
    for item in order:
        service, port = item["service"], item["service"]["port"]
        skipped = bool(item.get("_skip"))
        clash = here.get(port) or elsewhere.get(port)
        if clash:
            # A reference to a port means whoever claimed it first; a second claimant in the same project moves.
            refs = pinned(item) if port not in here else []
            if not refs and _retarget(item, free(port)):
                item["note"] = f"Port {port} is used by {clash}, so Omni runs it on {service['port']}."
            elif port in here and not skipped:
                item["_skip"] = f"It also wants port {port}, which {clash} uses, and its port can't be changed safely."
                skipped = True
            elif not skipped:
                why = (f"{' and '.join(refs)} point{'s' if len(refs) == 1 else ''} to it" if refs
                       else "the port is set in its own code")
                item["note"] = f"Port {port} is also used by {clash}. It stays on {port} because {why}, so the two can't run at the same time."
        here.setdefault(service["port"], service["name"] + (" (not included)" if skipped else ""))


def _occupied(skip: set[int]) -> dict[int, str]:
    """Ports something on this PC is listening on right now."""
    out: dict[int, str] = {}
    for listener in net.listeners():
        if listener.port not in skip and listener.port not in out and 1024 <= listener.port < 49152:
            out[listener.port] = "a program that's running now"
    return out


# -- putting it together ------------------------------------------------------

def inspect(root_path: str, elsewhere: dict[int, str] | None = None, live: bool = False) -> dict:
    """Suggest a definition for one folder.

    elsewhere: ports other Omni projects use, by port, with who uses them.
    live: also steer clear of ports something is listening on now.
    """
    root = Path(root_path)
    taken: set[str] = set()
    found = _collect(root, taken)
    found = _sort_out(found, root) if found else []
    documented = {str(path.resolve()) for path, _, _ in _documented(root)}
    if not [i for i in found if not i.get("_skip")] or any(i["_entry"] in documented for i in found):
        # The README's own way of starting a file beats a guess about the same file.
        if deep := _deep_python(root, taken):
            same = next((i for i in found if i["_entry"] == deep["_entry"]), None)
            deep["_skip"] = same.get("_skip") if same else None
            found = [deep, *[i for i in found if i is not same]]
    if found and all(i.get("_skip") for i in found):
        # Never leave nothing to run when something was found.
        best = next((i for i in found if i["kind"] not in ("Phone app", "Batch file")), found[0])
        best["_skip"] = None
    if not found:
        found = _batch_files(root, taken)
        for item in found[:1]:
            item["_skip"] = None

    _wire(found)
    _pin_ports(found)
    busy = dict(elsewhere or {})
    if live:
        busy = {**_occupied(set(busy)), **busy}
    _assign_ports(found, busy)
    included = [i for i in found if not i.get("_skip")]
    for item in included:
        service = item["service"]
        service["depends_on"] = [d for d in service.get("depends_on", []) if any(d == i["service"]["name"] for i in included)]
    for item in found:
        service = item["service"]
        if service["runner"] == "python":
            service["runtime"] = needs.choose_runtime(Service.model_validate({**service, "runtime": "-"}), root.resolve())

    sites = [i for i in included if i["website"]]
    front = next((i for i in [*sites, *included] if i["service"].get("port")), None)
    url = None
    if front:
        url = f"http://localhost:{front['service']['port']}" + ("/docs" if not sites and front.get("_docs") else "")
    suggestion = {
        "name": root.name, "open_browser": bool(front), "open_editor": False, "url": url,
        "services": [i["service"] for i in included],
    }
    shown = [{"kind": i["kind"], "why": i["why"], "website": i["website"], "optional": bool(i.get("_skip")),
              "skipped": i.get("_skip"), "note": i.get("note"), "service": i["service"],
              "role": "website" if i["website"] else "server" if i["service"].get("port") else "program"}
             for i in [*included, *[i for i in found if i.get("_skip")]]]
    result = {"root": str(root), "suggestion": suggestion, "found": shown, "needs": [],
              "interpreters": needs.interpreters(), "existing": None, "existing_error": None}
    if (root / YAML_NAME).is_file():
        try:
            result["existing"] = read_yaml(str(root)).model_dump()
        except ApiError as error:
            result["existing_error"] = error.message
    wanted = result["existing"] or (suggestion if included else None)
    if wanted:
        try:
            result["needs"] = needs.survey(str(root), Definition.model_validate(wanted)).items
        except ValueError:
            pass  # two services on one port, say: the form explains that better
    return result


def scan(root_path: str, registered: set[str]) -> list[dict]:
    """Find likely projects under a folder the user picked."""
    out: list[dict] = []
    marks = {"omni.yaml": "Omni definition", "package.json": "Node", "pyproject.toml": "Python",
             "requirements.txt": "Python", "Pipfile": "Python", "manage.py": "Django",
             # A plain script project has no package file, only its entry point.
             "main.py": "Python", "app.py": "Python", "server.py": "Python", "streamlit_app.py": "Python"}

    def visit(folder: Path, depth: int) -> None:
        kinds = sorted({label for name, label in marks.items() if (folder / name).is_file()})
        children = _children(folder)
        nested = [c for c in children if any((c / name).is_file() for name in marks)]
        # A folder holding only a frontend and a backend is one project, not two.
        paired = depth > 0 and {c.name.lower() for c in nested} & {
            "frontend", "backend", "api", "web", "ui", "client", "server", "engine"}
        if kinds or (folder / ".git").exists() or paired:
            if not kinds:
                kinds = sorted({label for c in nested for name, label in marks.items() if (c / name).is_file()})
            if kinds:
                out.append({"path": str(folder), "name": folder.name, "kinds": kinds,
                            "registered": str(folder).lower() in registered})
                return
        if depth < 4 and len(out) < 100:
            for child in children:
                visit(child, depth + 1)

    visit(Path(root_path), 0)
    return out


def browse(path: str | None) -> dict:
    """Folder names for the picker. Files are never listed."""
    if not path:
        drives = [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")]
        return {"path": None, "parent": None, "folders": [{"name": d, "path": d} for d in drives],
                "home": str(Path.home())}
    folder = Path(path)
    if not folder.is_absolute() or not folder.is_dir():
        raise ApiError(422, "bad_folder", f"There's no folder at {path}.")
    folder = folder.resolve()
    entries = []
    try:
        with os.scandir(folder) as listing:
            for entry in listing:
                try:
                    if entry.is_dir() and not entry.name.startswith(("$", ".")) and entry.name not in SKIP:
                        entries.append({"name": entry.name, "path": entry.path})
                except OSError:
                    continue
    except PermissionError:
        raise ApiError(403, "no_access", "Windows doesn't let you open that folder.") from None
    parent = str(folder.parent) if folder.parent != folder else None
    return {"path": str(folder), "parent": parent, "home": str(Path.home()),
            "folders": sorted(entries, key=lambda e: e["name"].lower())}
