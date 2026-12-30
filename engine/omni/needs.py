"""What a project needs before it can run, and how to install what's missing.

Everything here is worked out by reading files: manifests, lock files, folders
of installed packages and the project's own import statements (parsed, never
run). `survey` returns what to show and, separately, the tasks that would fix
it. Those tasks only ever run when the user presses Install.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import pywintypes
import win32api
import yaml
from dotenv import dotenv_values
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from . import launch, net, paths
from .launch import LaunchError, get_var, inside, read_package, set_var, system_environment
from .models import LOOPBACK_HOSTS, SECRET_NAME, Definition, Service

MAX_TEXT = 1_000_000
MAX_SOURCES = 300
REQUIREMENT_FILES = ("requirements.txt", "requirements", "requirement.txt", "requirements/base.txt",
                     "requirements/prod.txt", "requirements/requirements.txt", "requirements.in", "reqs.txt")
EXAMPLE_FILES = (".env.example", ".env.sample", ".env.template", ".env.dist", "env.example", "example.env", "sample.env")
ENV_FILES = (".env", ".env.local", ".env.development", ".env.development.local")
LOCK_FILES = {"npm": "package-lock.json", "pnpm": "pnpm-lock.yaml", "yarn": "yarn.lock"}
PLACEHOLDER = re.compile(r"your|change.?me|replace|placeholder|todo|xxx|\.\.\.|^<.*>$|^\[.*\]$|^sk-", re.I)

# Removed from recent Pythons but never something to install by that name.
STANDARD = sys.stdlib_module_names | {"distutils", "imp", "cgi", "cgitb", "asyncore", "asynchat", "smtpd", "audioop",
                                      "telnetlib", "pipes", "crypt", "imghdr", "sndhdr", "uu", "nntplib", "msilib"}

# Which package provides an import. Only names on this list are ever installed
# from an import alone, so a typo can't fetch a stranger's package.
PROVIDERS = {
    "PIL": "pillow", "cv2": "opencv-python", "sklearn": "scikit-learn", "skimage": "scikit-image", "yaml": "pyyaml",
    "bs4": "beautifulsoup4", "dotenv": "python-dotenv", "fitz": "pymupdf", "docx": "python-docx", "pptx": "python-pptx",
    "PyPDF2": "pypdf2", "faiss": "faiss-cpu", "psycopg2": "psycopg2-binary", "psycopg": "psycopg[binary]",
    "mysql": "mysql-connector-python", "MySQLdb": "mysqlclient", "jwt": "pyjwt", "jose": "python-jose",
    "multipart": "python-multipart", "python_multipart": "python-multipart", "websocket": "websocket-client",
    "telegram": "python-telegram-bot", "discord": "discord.py", "serial": "pyserial", "dateutil": "python-dateutil",
    "sentence_transformers": "sentence-transformers", "pydantic_settings": "pydantic-settings",
    "flask_cors": "flask-cors", "flask_sqlalchemy": "flask-sqlalchemy", "flask_socketio": "flask-socketio",
    "socketio": "python-socketio", "rest_framework": "djangorestframework", "corsheaders": "django-cors-headers",
    "streamlit_option_menu": "streamlit-option-menu", "streamlit_autorefresh": "streamlit-autorefresh",
    "google.generativeai": "google-generativeai", "google.genai": "google-genai", "pandas_ta": "pandas-ta",
    "langchain_core": "langchain-core", "langchain_community": "langchain-community",
    "langchain_openai": "langchain-openai", "langchain_anthropic": "langchain-anthropic",
    "langchain_groq": "langchain-groq", "langchain_ollama": "langchain-ollama",
    "langchain_huggingface": "langchain-huggingface", "langchain_google_genai": "langchain-google-genai",
    "langchain_text_splitters": "langchain-text-splitters", "langchain_chroma": "langchain-chroma",
    "win32api": "pywin32", "win32con": "pywin32", "win32gui": "pywin32", "win32com": "pywin32", "pythoncom": "pywin32",
    **{name: name for name in (
        "requests httpx aiohttp urllib3 websockets numpy pandas polars pyarrow matplotlib seaborn plotly altair scipy "
        "statsmodels xgboost lightgbm catboost joblib networkx torch torchvision torchaudio tensorflow keras "
        "transformers datasets accelerate diffusers tokenizers spacy nltk gensim easyocr pytesseract pdfplumber pypdf "
        "openpyxl xlsxwriter lxml flask fastapi starlette uvicorn gunicorn django streamlit gradio dash jinja2 "
        "pydantic sqlalchemy alembic sqlmodel peewee redis pymongo motor pymysql pyodbc aiosqlite asyncpg duckdb "
        "openai anthropic groq ollama tiktoken langchain langgraph chromadb boto3 stripe twilio tweepy praw "
        "tqdm rich typer click loguru tenacity schedule apscheduler celery selenium playwright pyautogui psutil "
        "watchdog cryptography bcrypt passlib orjson ujson pytz tzdata yfinance ta kiteconnect ccxt feedparser "
        "markdown pytest humanize tabulate colorama emoji pyperclip reportlab fpdf qrcode geopy folium shap optuna "
        "mlflow wandb onnxruntime pydub moviepy librosa soundfile sounddevice pdf2image graphviz pyspark").split()},
}

# Python packages that only wrap a program which has to be installed separately.
PROGRAMS = {
    "pytesseract": ("Tesseract OCR", "tesseract.exe", r"Tesseract-OCR"),
    "pdf2image": ("Poppler", "pdftoppm.exe", None),
    "pydub": ("FFmpeg", "ffmpeg.exe", r"ffmpeg\bin"),
    "ffmpeg-python": ("FFmpeg", "ffmpeg.exe", r"ffmpeg\bin"),
    "openai-whisper": ("FFmpeg", "ffmpeg.exe", r"ffmpeg\bin"),
    "graphviz": ("Graphviz", "dot.exe", r"Graphviz\bin"),
    "pyspark": ("Java", "java.exe", None),
    "tabula-py": ("Java", "java.exe", None),
}
SERVERS = {"postgres": ("PostgreSQL", 5432), "postgresql": ("PostgreSQL", 5432), "mysql": ("MySQL", 3306),
           "mariadb": ("MariaDB", 3306), "mongodb": ("MongoDB", 27017), "mongo": ("MongoDB", 27017),
           "redis": ("Redis", 6379), "amqp": ("RabbitMQ", 5672), "rabbitmq": ("RabbitMQ", 5672),
           "mssql": ("SQL Server", 1433), "elasticsearch": ("Elasticsearch", 9200), "qdrant": ("Qdrant", 6333)}


@dataclass
class Task:
    """One thing Install does. Either a command or a file to copy."""
    key: str
    label: str
    display: str
    cmdline: str = ""
    application: str | None = None
    cwd: str = ""
    copy: tuple[Path, Path] | None = None


@dataclass
class Survey:
    items: list[dict] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)
    stamps: dict[str, int] = field(default_factory=dict)

    def see(self, *paths: Path) -> None:
        """Remember how a file looked, to notice later that it changed."""
        for path in paths:
            self.stamps[str(path)] = _stamp(path)

    def changed(self) -> bool:
        return any(_stamp(Path(p)) != was for p, was in self.stamps.items())

    def add(self, kind: str, key: str, title: str, status: str, detail: str = "", services=(), missing=(), **extra):
        """status: ready, install (Omni can fix it) or you (only the user can)."""
        self.items.append({"id": f"{kind}:{key}", "kind": kind, "title": title, "status": status, "detail": detail,
                           "missing": list(missing), "services": list(services), **extra})


def _stamp(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _text(path: Path) -> str:
    """File text in whatever encoding Windows tools left it in."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_TEXT)
    except OSError:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):  # PowerShell's `pip freeze > requirements.txt`
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def _toml(path: Path) -> dict:
    try:
        return tomllib.loads(_text(path))
    except tomllib.TOMLDecodeError:
        return {}


def _upwards(folder: Path, root: Path) -> list[Path]:
    """The folder, then each parent, ending at the project root."""
    out = [folder]
    while out[-1] != root and root in out[-1].parents:
        out.append(out[-1].parent)
    return out


def _relative(path: Path, root: Path) -> str:
    return "." if path == root else path.relative_to(root).as_posix() if root in path.parents else str(path)


def _count(n: int, thing: str) -> str:
    return f"{n} {thing}" + ("" if n == 1 else "s")


def _listed(names: list[str], limit: int = 4) -> str:
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


# -- Python on this computer -------------------------------------------------

def file_version(path: Path) -> tuple[int, int, int] | None:
    try:
        info = win32api.GetFileVersionInfo(str(path), "\\")
    except pywintypes.error:
        return None
    high, low = info["FileVersionMS"], info["FileVersionLS"]
    return high >> 16, high & 0xFFFF, low >> 16


def _python_version(path: Path) -> Version | None:
    parts = file_version(path)
    # python.exe stores its third number as 1000 x patch level, plus a release code.
    return Version(f"{parts[0]}.{parts[1]}.{parts[2] // 1000}") if parts and parts[0] >= 3 else None


_known: tuple[float, list[dict]] = (0.0, [])
_known_lock = threading.Lock()


def interpreters() -> list[dict]:
    """Installed Pythons, newest first: {label, path, version}."""
    global _known
    with _known_lock:
        if _known[1] and time.monotonic() - _known[0] < 60:
            return _known[1]
        search = get_var(system_environment(), "PATH")
        found: list[tuple[str, str]] = []
        try:
            done = subprocess.run([shutil.which("py.exe", path=search) or "py", "-0p"], capture_output=True, text=True,
                                  timeout=10, creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
            for line in done.stdout.splitlines():
                if match := re.match(r"\s*-V:(\S+)\s+\*?\s*(.+python\.exe)\s*$", line, re.I):
                    found.append((match[1], match[2].strip()))
        except (OSError, subprocess.SubprocessError):
            pass
        for folder in search.split(os.pathsep):
            # The WindowsApps python.exe is a link to the Store, not an interpreter.
            if folder and "WindowsApps" not in folder and os.path.isfile(os.path.join(folder, "python.exe")):
                found.append(("", os.path.join(folder, "python.exe")))
        out, seen = [], set()
        for label, path in found:
            key = os.path.normcase(os.path.normpath(path))
            version = _python_version(Path(path))
            if key in seen or not version or not os.path.isfile(path):
                continue
            seen.add(key)
            out.append({"label": f"Python {label or f'{version.major}.{version.minor}'}", "path": path, "version": str(version)})
        out.sort(key=lambda i: Version(i["version"]), reverse=True)
        _known = (time.monotonic(), out)
        return out


def _python_wanted(folders: list[Path], seen: Survey | None = None) -> tuple[SpecifierSet | None, str]:
    """(allowed versions, where that is written) for the nearest folder that says."""
    for folder in folders:
        project = _toml(folder / "pyproject.toml")
        pin = re.search(r"\d+(?:\.\d+)+", _text(folder / ".python-version") or _text(folder / "runtime.txt"))
        options = [
            ((project.get("project") or {}).get("requires-python"), "pyproject.toml"),
            (_caret((((project.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}).get("python")), "pyproject.toml"),
            (f"=={'.'.join(pin[0].split('.')[:2])}.*" if pin else None,
             ".python-version" if (folder / ".python-version").is_file() else "runtime.txt"),
            (_pipfile_python(folder), "Pipfile"),
        ]
        if seen:
            seen.see(folder / "pyproject.toml", folder / ".python-version", folder / "runtime.txt", folder / "Pipfile")
        for spec, where in options:
            if isinstance(spec, str) and spec.strip():
                try:
                    return SpecifierSet(spec), where
                except InvalidSpecifier:
                    continue
    return None, ""


def _pipfile_python(folder: Path) -> str | None:
    version = (_toml(folder / "Pipfile").get("requires") or {}).get("python_version")
    return f"=={version}.*" if isinstance(version, str) and re.fullmatch(r"\d+\.\d+", version) else None


def _caret(value) -> str | None:
    """Poetry's ^1.2 and ~1.2 in standard form."""
    if isinstance(value, dict):
        value = value.get("version")
    if not isinstance(value, str) or value.strip() in ("", "*"):
        return None
    out = []
    for part in value.split(","):
        part = part.strip()
        if part[:1] in "^~" and (numbers := re.findall(r"\d+", part)):
            keep = 1 if part[0] == "^" or len(numbers) == 1 else 2
            if part[0] == "^":
                keep = next((i + 1 for i, n in enumerate(numbers) if n != "0"), len(numbers))
            top = [*numbers[:keep - 1], str(int(numbers[keep - 1]) + 1)]
            out += [f">={'.'.join(numbers)}", f"<{'.'.join(top)}"]
        elif part[:1].isdigit():
            out.append(f"=={part}")
        else:
            out.append(part)
    return ",".join(out)


def _version_words(spec: SpecifierSet | None) -> str:
    """'3.11 or newer' for >=3.11, and so on."""
    if spec is None:
        return ""
    parts = {s.operator: s.version for s in spec}
    short = lambda v: re.sub(r"(\.0|\.\*)+$", "", v)  # noqa: E731
    if set(parts) == {">="}:
        return f" {short(parts['>='])} or newer"
    if set(parts) == {">=", "<"}:
        return f" {short(parts['>='])} or newer, below {short(parts['<'])}"
    if set(parts) == {"=="}:
        return f" {short(parts['=='])}"
    return f" {spec}"


def _allowed(spec: SpecifierSet | None, version: Version | None) -> bool:
    return spec is None or version is None or spec.contains(version, prereleases=True)


# -- what a Python service asks for ------------------------------------------

@dataclass
class Declared:
    requirements: dict[str, Requirement] = field(default_factory=dict)
    files: list[Path] = field(default_factory=list)      # handed to pip as they are
    loose: list[str] = field(default_factory=list)       # from formats pip can't read
    folder: Path | None = None
    source: str = ""


def declared_packages(folders: list[Path], version: Version | None, seen: Survey | None = None) -> Declared:
    """The nearest list of packages the project keeps."""
    environment = {"python_version": f"{version.major}.{version.minor}", "python_full_version": str(version),
                   "extra": ""} if version else {"extra": ""}

    def keep(out: Declared, text: str) -> bool:
        try:
            requirement = Requirement(text)
        except InvalidRequirement:
            return False
        if requirement.marker is None or requirement.marker.evaluate(environment):
            out.requirements[canonicalize_name(requirement.name)] = requirement
        return True

    def read(out: Declared, path: Path, depth: int = 0) -> None:
        if seen:
            seen.see(path)
        for line in re.sub(r"\\\r?\n", " ", _text(path)).splitlines():
            line = re.sub(r"(^|\s)#.*$", "", line).strip()
            if other := re.match(r"(?:-r|--requirement)[ =]\s*(.+)", line):
                if depth < 4 and (path.parent / other[1]).is_file():
                    read(out, path.parent / other[1], depth + 1)
            elif line and not line.startswith("-"):
                keep(out, re.sub(r"\s+--\w.*$", "", line))

    for folder in folders:
        out = Declared(folder=folder)
        listed = next((folder / name for name in REQUIREMENT_FILES if (folder / name).is_file()), None)
        if seen:
            seen.see(folder / "requirements.txt", folder / "pyproject.toml", folder / "Pipfile")
        if listed:
            read(out, listed)
            out.files, out.source = [listed], listed.relative_to(folder).as_posix()
            return out
        pyproject = _toml(folder / "pyproject.toml")
        entries = [d for d in (pyproject.get("project") or {}).get("dependencies") or [] if isinstance(d, str)]
        poetry = ((pyproject.get("tool") or {}).get("poetry") or {}).get("dependencies")
        pipfile = _toml(folder / "Pipfile").get("packages")
        table, source = (poetry, "pyproject.toml") if isinstance(poetry, dict) else (pipfile, "Pipfile")
        if not entries and isinstance(table, dict):
            for name, value in table.items():
                if name.lower() != "python" and not (isinstance(value, dict) and value.get("optional")):
                    extras = value.get("extras") if isinstance(value, dict) else None
                    entries.append(name + (f"[{','.join(extras)}]" if extras else "") + (_caret(value) or ""))
        elif entries:
            source = "pyproject.toml"
        if entries:
            for entry in entries:
                keep(out, entry)
            out.loose, out.source = [str(r) for r in out.requirements.values()], source
            return out
    return Declared()


@dataclass
class Sources:
    """What the code reachable from one entry file mentions."""
    imports: dict[str, str] = field(default_factory=dict)    # dotted name -> file that imports it
    variables: dict[str, str] = field(default_factory=dict)  # environment variable -> file that reads it
    files: list[Path] = field(default_factory=list)
    forms: bool = False


def read_sources(entry: Path, places: list[Path], root: Path) -> Sources:
    """Follow module-level imports through the project's own files."""
    out, queue, done = Sources(), [entry], set()

    def local(parts: list[str], bases: list[Path]) -> bool:
        for base in bases:
            path, hit = base, False
            for index, part in enumerate(parts):
                module, package = path / f"{part}.py", path / part
                if module.is_file():
                    queue.append(module)
                    return True
                if package.is_dir() and (index or any(package.glob("*.py")) or any(package.glob("*/*.py"))):
                    hit = True
                    if (package / "__init__.py").is_file():
                        queue.append(package / "__init__.py")
                    path = package
                    continue
                break
            if hit:
                return True
        return False

    def environment(node: ast.AST, where: str) -> None:
        for item in ast.walk(node):
            key = None
            if isinstance(item, ast.Subscript) and isinstance(item.ctx, ast.Load) and _dotted(item.value) in ("os.environ", "environ"):
                key = item.slice
            elif isinstance(item, ast.Call) and len(item.args) == 1 and not item.keywords \
                    and _dotted(item.func) in ("os.getenv", "getenv", "os.environ.get", "environ.get"):
                key = item.args[0]
                # Reading something that may be absent is normal, unless it's plainly a credential.
                if not (isinstance(key, ast.Constant) and isinstance(key.value, str) and SECRET_NAME.search(key.value)):
                    key = None
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]+", key.value):
                out.variables.setdefault(key.value, where)

    def walk(body: list[ast.stmt], path: Path, where: str) -> None:
        for node in body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if not local(alias.name.split("."), [path.parent, *places]):
                        out.imports.setdefault(alias.name, where)
            elif isinstance(node, ast.ImportFrom):
                parts = (node.module or "").split(".") if node.module else []
                bases = [path.parent, *places]
                if node.level:
                    bases = [path.parents[node.level - 1]] if node.level <= len(path.parents) else []
                for alias in node.names:
                    if not local([*parts, alias.name], bases) and not node.level and parts:
                        out.imports.setdefault(f"{node.module}.{alias.name}", where)
            elif isinstance(node, ast.Try | ast.TryStar):
                caught = {name for h in node.handlers for name in _caught(h.type)}
                if not caught & {"ImportError", "ModuleNotFoundError", "Exception", ""}:
                    walk(node.body, path, where)
                walk([*node.orelse, *node.finalbody], path, where)
            elif isinstance(node, ast.If):
                test = ast.unparse(node.test)
                # Only the entry file runs as __main__; its neighbours are imported.
                skipped = "TYPE_CHECKING" in test or ("__name__" in test and path != entry.resolve())
                walk([*([] if skipped else node.body), *node.orelse], path, where)
            elif isinstance(node, ast.With | ast.For | ast.While | ast.ClassDef):
                walk(node.body, path, where)

    while queue and len(done) < MAX_SOURCES:
        path = queue.pop(0).resolve()
        if path in done or (path != root and root not in path.parents):
            continue
        done.add(path)
        out.files.append(path)
        text = _text(path)
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
        where = _relative(path, root)
        out.forms |= bool(re.search(r"\b(UploadFile|Form|File)\s*[(\]=,]", text)) and "fastapi" in text
        walk(tree.body, path, where)
        environment(tree, where)
    return out


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else ""


def _caught(node: ast.expr | None) -> list[str]:
    if node is None:
        return [""]
    return [_dotted(e).rsplit(".", 1)[-1] for e in (node.elts if isinstance(node, ast.Tuple) else [node])]


def entry_file(service: Service, root: Path) -> Path | None:
    """The project file a Python service starts with."""
    try:
        folder = inside(root, service.cwd)
    except LaunchError:
        return None
    if not service.module:
        path = folder / service.target
        return path if path.is_file() else None
    for arg in [a for a in service.args if not a.startswith("-")]:
        if arg.endswith(".py") and (folder / arg).is_file():
            return folder / arg
        dotted = re.fullmatch(r"([A-Za-z_][\w.]*)(?::[\w.()]+)?", arg)
        if dotted:
            base = folder.joinpath(*dotted[1].split("."))
            for path in (base.with_name(base.name + ".py"), base / "__init__.py"):
                if path.is_file():
                    return path
    base = folder.joinpath(*service.target.split("."))
    return next((p for p in (base.with_name(base.name + ".py"), base / "__main__.py") if p.is_file()), None)


# -- what is installed -------------------------------------------------------

@dataclass
class Installed:
    """The packages one interpreter can see."""
    versions: dict[str, str] = field(default_factory=dict)
    places: list[tuple[Path, set[str]]] = field(default_factory=list)

    def has(self, requirement: Requirement) -> bool:
        version = self.versions.get(canonicalize_name(requirement.name))
        if version is None:
            return False
        try:
            return not requirement.specifier or requirement.specifier.contains(Version(version), prereleases=True)
        except InvalidVersion:
            return True

    def provides(self, module: str) -> bool:
        top, _, rest = module.partition(".")
        for place, names in self.places:
            if top in names:
                package = place / top
                # A package without __init__ is shared, as google is: look for the part that's used.
                if not rest or not package.is_dir() or any(package.glob("__init__.*")):
                    return True
                inner = rest.split(".")[0]
                if (package / inner).is_dir() or any(package.glob(f"{inner}.*")):
                    return True
        return False


def installed_packages(python: Path, venv: Path | None, seen: Survey | None = None) -> Installed:
    folders = [venv / "Lib" / "site-packages"] if venv else []
    config = _text(venv / "pyvenv.cfg") if venv else ""
    if not venv or re.search(r"include-system-site-packages\s*=\s*true", config, re.I):
        base = python.parent
        if venv and (home := re.search(r"^home\s*=\s*(.+)$", config, re.M)):
            base = Path(home[1].strip())
        folders.append(base / "Lib" / "site-packages")
        if version := _python_version(base / "python.exe"):
            roaming = get_var(system_environment(), "APPDATA")
            folders.append(Path(roaming) / "Python" / f"Python{version.major}{version.minor}" / "site-packages")
    out = Installed()
    while folders:
        place = folders.pop(0)
        if seen:
            seen.see(place)
        try:
            entries = os.listdir(place)
        except OSError:
            continue
        names = set()
        for entry in entries:
            info = re.fullmatch(r"(.+?)-([^-]+)(?:-py[\d.]+)?\.(?:dist-info|egg-info)", entry)
            if info:
                out.versions[canonicalize_name(info[1])] = info[2]
            elif entry.endswith(".pth") and len(out.places) < 20:
                for line in _text(place / entry).splitlines():
                    if line.strip() and not line.startswith(("#", "import ", "import\t")):
                        extra = place / line.strip()
                        if extra.is_dir() and all(extra != p for p, _ in out.places):
                            folders.append(extra)
            else:
                names.add(entry.split(".")[0])
        out.places.append((place, names))
    return out


def _wanted_modules(service: Service, sources: Sources) -> dict[str, str]:
    wanted = dict(sources.imports)
    if service.module:
        wanted.setdefault(service.target, "the command that starts it")
    if sources.forms:
        wanted.setdefault("python_multipart", "a FastAPI form or upload")
    return {name: where for name, where in wanted.items() if name.split(".")[0] not in STANDARD}


def _provider(module: str) -> str | None:
    two = ".".join(module.split(".")[:2])
    return PROVIDERS.get(two) or PROVIDERS.get(module.split(".")[0])


def _lacking(service: Service, sources: Sources, installed: Installed, root: Path) -> dict[str, str]:
    """Modules the code imports that this interpreter doesn't have."""
    folder = inside(root, service.cwd)
    out = {}
    for module, where in _wanted_modules(service, sources).items():
        top = module.split(".")[0]
        own = folder.joinpath(*module.split("."))
        if own.with_name(own.name + ".py").is_file() or (own / "__main__.py").is_file():
            continue  # the project's own code, in folders that may have no __init__
        if (folder / f"{top}.py").is_file() or (folder / top / "__main__.py").is_file() or installed.provides(module):
            continue
        if top in ("python_multipart", "multipart") and installed.provides("multipart"):
            continue
        out[module] = where
    return out


# -- choosing a Python for a new project -------------------------------------

def choose_runtime(service: Service, root: Path) -> str:
    """The interpreter or virtual environment a newly found service should use."""
    folder = inside(root, service.cwd)
    folders = _upwards(folder, root)
    for place in folders:
        for name in (".venv", "venv", "env"):
            if (place / name / "Scripts" / "python.exe").is_file():
                return _relative(place / name, root)
    spec, _ = _python_wanted(folders)
    entry = entry_file(service, root)
    sources = read_sources(entry, [folder], root) if entry else Sources()
    suitable = [i for i in interpreters() if _allowed(spec, Version(i["version"]))]
    for item in suitable:
        # A Python that already has everything beats installing it all again.
        installed = installed_packages(Path(item["path"]), None)
        declared = declared_packages(folders, Version(item["version"]))
        if all(installed.has(r) for r in declared.requirements.values()) and not _lacking(service, sources, installed, root):
            return item["path"]
    home = declared_packages(folders, None).folder or folder
    return _relative(home / ".venv", root)


# -- the survey --------------------------------------------------------------

def survey(root_path: str, definition: Definition, overrides: dict | None = None) -> Survey:
    root, out = Path(root_path).resolve(), Survey()
    if not root.is_dir():
        return out
    by_runtime: dict[str, list[Service]] = {}
    by_folder: dict[Path, list[Service]] = {}
    environments: dict[Path, dict] = {}
    for service in definition.services:
        try:
            folder = inside(root, service.cwd)
        except LaunchError:
            continue
        if not folder.is_dir():
            continue
        wanted = environments.setdefault(folder, {"services": [], "variables": {}, "given": set()})
        wanted["services"].append(service)
        if service.runner == "python":
            runtime = ((overrides or {}).get(service.name) or {}).get("runtime") or service.runtime or ""
            by_runtime.setdefault(runtime, []).append(service)
        elif service.runner == "npm" or (service.runner == "node" and (folder / "package.json").is_file()):
            by_folder.setdefault(folder, []).append(service)
    programs: dict[str, list[str]] = {}
    for runtime, services in by_runtime.items():
        _survey_python(out, root, runtime, services, environments, programs)
    if by_folder:
        _survey_node(out, root, by_folder)
    _survey_environment(out, root, environments)
    _survey_servers(out, root, environments)
    search = get_var(system_environment(), "PATH")
    for label, names in programs.items():
        _, exe, usual = next(p for p in PROGRAMS.values() if p[0] == label)
        places = [Path(get_var(system_environment(), v) or "C:/") / usual / exe for v in ("ProgramFiles", "LOCALAPPDATA")] if usual else []
        found = shutil.which(exe, path=search) or next((str(p) for p in places if p.is_file()), None)
        out.add("program", label, label, "ready" if found else "you",
                "Found on this PC" if found else f"Not found on this PC. {names[0]} needs it.")
    order = {"python": 0, "packages": 1, "node": 2, "modules": 3, "env": 4, "server": 5, "program": 6}
    out.items.sort(key=lambda i: order[i["kind"]])
    return out


def _survey_python(out: Survey, root: Path, runtime: str, services: list[Service], environments: dict,
                   programs: dict[str, list[str]]) -> None:
    names = [s.name for s in services]
    folder = inside(root, services[0].cwd)
    folders = _upwards(folder, root)
    spec, where = _python_wanted(folders, out)
    title = f"Python{_version_words(spec)}"
    target = Path(runtime) if os.path.isabs(runtime) else root / runtime
    try:
        python, venv = launch.python_interpreter(runtime, str(root))
    except LaunchError:
        python = venv = None
    version, installed, made = None, Installed(), False
    if python:
        config = _text(venv / "pyvenv.cfg") if venv else ""
        stated = re.search(r"^version(?:_info)?\s*=\s*(\d+\.\d+\.\d+)", config, re.M)
        version = Version(stated[1]) if stated else _python_version(python)
        home = re.search(r"^home\s*=\s*(.+)$", config, re.M)
        place = _relative(venv, root) if venv else "on this PC"
        out.see(python)
        if home and not (Path(home[1].strip()) / "python.exe").is_file():
            out.add("python", runtime, title, "you", f"{place} was made with a Python that's no longer on this PC. "
                    "Delete that folder and install again.", names)
            return
        if not _allowed(spec, version):
            out.add("python", runtime, title, "you", f"{place} has {version}, but {where} asks for another version.", names)
        else:
            out.add("python", runtime, title, "ready", f"{version} in {place}" if venv else f"{version}, found {place}", names)
        installed = installed_packages(python, venv, out)
    else:
        choice = next((i for i in interpreters() if _allowed(spec, Version(i["version"]))), None)
        creatable = root in target.resolve().parents and target.suffix.lower() != ".exe" and not target.exists()
        out.see(target / "Scripts" / "python.exe")
        if not choice:
            have = ", ".join(i["version"] for i in interpreters())
            out.add("python", runtime, title, "you",
                    f"This PC has {have}. Install the right one from python.org." if have
                    else "Python isn't on this PC. Install it from python.org.", names)
        elif not creatable:
            out.add("python", runtime, title, "you", f"There's no Python at {runtime or 'the chosen place'}.", names)
        else:
            version, venv, made = Version(choice["version"]), target, True
            python = target / "Scripts" / "python.exe"
            out.add("python", runtime, title, "ready", f"{version}, found on this PC", names)
            if uv := _uv():
                # uv links packages from the shared store instead of copying them into every project.
                argv = [uv, "venv", "--python", choice["path"], str(target)]
                display = f"uv venv {runtime}"
            else:
                argv = [choice["path"], "-m", "venv", str(target)]
                display = f"python -m venv {runtime}"
            out.tasks.append(Task(f"venv:{runtime}", f"Create {runtime}", display, subprocess.list2cmdline(argv), argv[0], str(root)))

    # What the manifests list, then anything the code imports that nobody listed.
    requirements: dict[str, Requirement] = {}
    files: list[Path] = []
    loose: list[str] = []
    sources_named: list[str] = []
    lacking: dict[str, str] = {}
    for service in services:
        place = inside(root, service.cwd)
        declared = declared_packages(_upwards(place, root), version, out)
        requirements.update(declared.requirements)
        files += [f for f in declared.files if f not in files]
        loose += [r for r in declared.loose if r not in loose]
        if declared.source and declared.source not in sources_named:
            sources_named.append(declared.source)
        entry = entry_file(service, root)
        sources = read_sources(entry, [place], root) if entry else Sources()
        out.see(*sources.files)
        environments[place]["variables"].update(sources.variables)
        lacking.update(_lacking(service, sources, installed, root))
    wrapped = {*requirements, *(canonicalize_name(p.split("[")[0]) for m in lacking if (p := _provider(m)))}
    for package in sorted(wrapped & PROGRAMS.keys()):
        programs.setdefault(PROGRAMS[package][0], []).append(package)

    missing = sorted((r.name for r in requirements.values() if not installed.has(r)), key=str.lower)
    starters = {s.target.split(".")[0] for s in services if s.module}
    extra: dict[str, str] = {}
    unknown: dict[str, str] = {}
    for module, origin in lacking.items():
        package, top = _provider(module), module.split(".")[0]
        if package and canonicalize_name(package.split("[")[0]) in requirements:
            continue
        # While listed packages are missing, they may well bring this one along.
        if missing and top not in starters:
            continue
        if package:
            extra.setdefault(package, origin)
        else:
            unknown.setdefault(top, origin)
    total = len(requirements) + len(extra)
    absent = missing + sorted(extra)
    if total:
        source = f"from {_listed(sources_named)}" if sources_named else "worked out from the code"
        if not absent:
            status, detail = "ready", f"All installed, {source}"
        elif not venv:
            # Never change a Python other programs share.
            status, detail = "you", f"Not in the Python you chose: {_listed(absent)}. Use a virtual environment to install them here."
        elif not python:
            status, detail = "you", "Waiting for Python"
        else:
            status = "install"
            detail = ("None installed yet" if len(absent) == total else f"{len(absent)} not installed") + f", {source}"
            if made and len(absent) == total:
                detail = f"{source[0].upper()}{source[1:]}. They go into {runtime} in the project."
        out.add("packages", runtime, _count(total, "Python package"), status, detail, names, absent if status != "ready" else ())
        if status == "install" and python:
            tail = [a for f in files for a in ("-r", str(f))] if missing else []
            tail += loose if missing else []
            tail += sorted(extra)
            shown = [a for f in files for a in ("-r", _relative(f, root))] if missing else []
            shown += [*(loose if missing else []), *sorted(extra)]
            out.tasks.append(_pip_task(runtime, python, installed, made, tail, shown, absent, root))
    for top, origin in unknown.items():
        out.add("packages", f"{runtime}:{top}", f"The module {top}", "you",
                f"{origin} imports it, but it isn't installed and no requirements file says which package it's from.",
                names, [top])


def _pip_task(runtime: str, python: Path, installed: Installed, made: bool, tail: list[str], shown: list[str],
              absent: list[str], root: Path) -> Task:
    label = f"Install {_count(len(absent), 'Python package')}"
    key = f"pip:{runtime}:{','.join(shown)}"
    uv = _uv()
    if uv and (made or SHARED or not installed.provides("pip")):
        argv = [uv, "pip", "install", "--python", str(python), *tail]  # environments made by uv have no pip
        display = f"uv pip install {' '.join(shown)}"
    else:
        argv = [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                "--progress-bar", "off", *tail]
        display = f"python -m pip install {' '.join(shown)}"
    return Task(key, label, display, subprocess.list2cmdline(argv), argv[0], str(root))


# -- Node --------------------------------------------------------------------

def semver_allows(wanted: str, version: tuple[int, int, int]) -> bool | None:
    """Whether an npm version range includes a version. None when it isn't a range."""
    results = []
    for option in wanted.split("||"):
        option = re.sub(r"(\S+)\s+-\s+(\S+)", r">=\1 <=\2", option.strip())
        option = re.sub(r"([<>=~^]+)\s+", r"\1", option)
        good = True
        for token in option.split() or ["*"]:
            match = re.fullmatch(r"(>=|<=|>|<|=|\^|~)?v?(\d+|[xX*])(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?(?:[-+].*)?", token)
            if not match:
                return None
            operator = match[1] or "="
            numbers = [int(g) for g in match.groups()[1:] if g and g.isdigit()]
            if not numbers:
                continue
            low = tuple([*numbers, 0, 0][:3])
            if operator in ("^", "~", "="):
                keep = {"^": next((i + 1 for i, n in enumerate(numbers) if n), len(numbers)),
                        "~": min(2, len(numbers)), "=": len(numbers)}[operator]
                high = tuple([*numbers[:keep - 1], numbers[keep - 1] + 1, 0, 0][:3])
                good &= low <= version < high
            elif operator == ">=":
                good &= version >= low
            elif operator == "<":
                good &= version < low
            elif operator == ">":
                good &= version[:len(numbers)] > tuple(numbers)
            else:
                good &= version[:len(numbers)] <= tuple(numbers)
        results.append(good)
    return any(results)


def _node_wanted(folder: Path, root: Path, package: dict) -> str | None:
    engines = package.get("engines")
    if isinstance(engines, dict) and isinstance(engines.get("node"), str):
        return engines["node"]
    for place in _upwards(folder, root):
        for name in (".nvmrc", ".node-version"):
            if re.match(r"v?\d", pin := _text(place / name).strip()):
                return pin.lstrip("v").split(".")[0]
    try:
        locked = json.loads(_text(folder / "package-lock.json")).get("packages") or {}
        for tool in ("vite", "next", "astro", "@angular/core"):
            need = (locked.get(f"node_modules/{tool}") or {}).get("engines") or {}
            if isinstance(need.get("node"), str):
                return need["node"]
    except (ValueError, AttributeError):
        pass
    return None


def _survey_node(out: Survey, root: Path, by_folder: dict[Path, list[Service]]) -> None:
    search = get_var(system_environment(), "PATH")
    for folder, services in by_folder.items():
        names = [s.name for s in services]
        where = _relative(folder, root)
        try:
            package = read_package(folder)
        except LaunchError:
            continue
        out.see(folder / "package.json", folder / ".nvmrc")
        wanted = _node_wanted(folder, root, package)
        simple = re.fullmatch(r">=\s*v?(\d+(?:\.\d+)?)(?:\.\d+)*", (wanted or "").strip())
        title = "Node.js" + (f" {simple[1].removesuffix('.0')} or newer" if simple else f" {wanted}" if wanted else "")
        try:
            node = launch.node_interpreter(services[0].runtime, str(root), search)
        except LaunchError:
            node = None
        version = file_version(node) if node else None
        shown = ".".join(map(str, version)) if version else ""
        if not node:
            entry = ("you", "Node.js isn't on this PC. Install it from nodejs.org.")
        elif wanted and version and semver_allows(wanted, version) is False:
            entry = ("you", f"This PC has {shown}. Install a newer one from nodejs.org.")
        else:
            entry = ("ready", f"{shown}, found on this PC" if shown else "Found on this PC")
        if not any(i["kind"] == "node" and i["title"] == title for i in out.items):
            out.add("node", where, title, *entry, names)

        groups = [package.get(k) for k in ("dependencies", "devDependencies")]
        packages = {n: v for g in groups if isinstance(g, dict) for n, v in g.items() if isinstance(v, str)}
        if not packages:
            continue
        places = [p / "node_modules" for p in _upwards(folder, root)]
        out.see(*places)
        missing = [] if any((p / ".pnp.cjs").is_file() for p in _upwards(folder, root)) else \
            sorted(n for n, wanted_range in packages.items() if not _node_package(n, wanted_range, places))
        if not missing:
            out.add("modules", where, _count(len(packages), "npm package"), "ready", "All installed, from package.json", names)
            continue
        manager = next((s.package_manager for s in services if s.runner == "npm"), "npm")
        home = next((p for p in _upwards(folder, root) if (p / LOCK_FILES[manager]).is_file()), folder)
        detail = "From package.json" if len(missing) == len(packages) else f"{len(missing)} not installed, from package.json"
        try:
            if not node:
                raise LaunchError("Waiting for Node.js")
            tail = ["install"] + (["--no-audit", "--no-fund", "--loglevel=http"] if manager == "npm" else [])
            application, cmdline = launch.package_command(manager, node, search, tail)
        except LaunchError as error:
            out.add("modules", where, _count(len(packages), "npm package"), "you", str(error), names, missing)
            continue
        out.add("modules", where, _count(len(packages), "npm package"), "install", detail, names, missing)
        key = f"{manager}:{_relative(home, root)}"
        if not any(t.key == key for t in out.tasks):
            out.tasks.append(Task(key, f"Install {_count(len(missing), 'npm package')}" + (f" in {where}" if where != "." else ""),
                                  f"{manager} install", cmdline, application, str(home)))


def _node_package(name: str, wanted: str, places: list[Path]) -> bool:
    for place in places:
        manifest = place / name / "package.json"
        if manifest.is_file():
            try:
                numbers = re.match(r"(\d+)\.(\d+)\.(\d+)", str(json.loads(_text(manifest)).get("version")))
            except ValueError:
                numbers = None
            return not numbers or semver_allows(wanted, tuple(map(int, numbers.groups()))) is not False
    return False


# -- environment files, databases --------------------------------------------

def _variables(path: Path) -> dict[str, str]:
    try:
        return {k: v or "" for k, v in dotenv_values(path, interpolate=False, encoding="utf-8-sig").items()}
    except (OSError, UnicodeDecodeError):
        return {}


def _survey_environment(out: Survey, root: Path, environments: dict[Path, dict]) -> None:
    system = {k.upper() for k in system_environment()}
    for folder in dict.fromkeys([*environments, root]):
        about = environments.setdefault(folder, {"services": [], "variables": {}, "given": set()})
        if not about["services"] and any(f for f in environments if f != folder):
            continue  # the root, with every service in subfolders that were covered already
        # A service may read the .env in its own folder or the one at the root.
        places = list(dict.fromkeys([folder, root]))
        example = next((p / n for p in places for n in EXAMPLE_FILES if (p / n).is_file()), None)
        files = [p / n for p in places for n in ENV_FILES if (p / n).is_file()]
        for service in about["services"]:
            if service.env_file and (path := root / service.env_file).is_file() and path not in files:
                files.append(path)
        out.see(*[p / n for p in places for n in (*EXAMPLE_FILES, *ENV_FILES)])
        given = {k: v for f in files for k, v in _variables(f).items()}
        known = {k.upper() for k, v in given.items() if v.strip() and not PLACEHOLDER.search(v)} | system
        known |= {k.upper() for s in about["services"] for k in s.env}
        sample = _variables(example) if example else {}
        blank = [k for k, v in sample.items() if not v.strip() or PLACEHOLDER.search(v)]
        unset = [k for k in dict.fromkeys([*blank, *(v for v in about["variables"] if v not in sample)]) if k.upper() not in known]
        if not example and not unset:
            continue
        target = files[0] if files else (example.parent if example else folder) / ".env"
        shown, names = _relative(target, root), [s.name for s in about["services"]]
        if any(i["kind"] == "env" and i["file"] == shown for i in out.items):
            continue
        count = len(sample) or len(unset)
        title = f"Settings in {shown}"
        if unset:
            begins = "" if files else "The file doesn't exist yet. " if not example else ""
            out.add("env", shown, title, "you", f"{begins}Fill in {_listed(unset)}.", names, unset, file=shown)
        elif not files:
            out.add("env", shown, title, "install", f"Omni copies it from {example.name}.", names, file=shown)
        else:
            out.add("env", shown, title, "ready", f"{_count(count, 'setting')} filled in", names, file=shown)
        if example and not files:
            out.tasks.append(Task(f"env:{shown}", f"Create {shown}", f"copy {example.name} {shown}", copy=(example, target)))


def _survey_servers(out: Survey, root: Path, environments: dict[Path, dict]) -> None:
    wanted: dict[int, tuple[str, str]] = {}
    for folder in dict.fromkeys([*environments, root]):
        for name in ENV_FILES:
            for key, value in _variables(folder / name).items():
                match = re.match(r"([a-z]+)(?:\+[a-z0-9]+)*://", value.strip(), re.I)
                known = SERVERS.get(match[1].lower()) if match else None
                if not known:
                    continue
                try:
                    parts = urlsplit(value.strip())
                    host, port = parts.hostname, parts.port or known[1]
                except ValueError:
                    continue
                if host in LOOPBACK_HOSTS:
                    wanted.setdefault(port, (known[0], key))
        for name in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
            path = folder / name
            if not path.is_file():
                continue
            out.see(path)
            try:
                services = (yaml.safe_load(_text(path)) or {}).get("services") or {}
                for item in services.values():
                    image = str((item or {}).get("image") or "").split("/")[-1].split(":")[0].lower()
                    known = SERVERS.get(image)
                    for published in (item or {}).get("ports") or []:
                        match = re.search(r"(?:^|:)(\d+):\d+(?:/tcp)?$", str(published))
                        if known and match:
                            wanted.setdefault(int(match[1]), (known[0], name))
            except (yaml.YAMLError, AttributeError, TypeError):
                continue
    if not wanted:
        return
    listening = {i.port for i in net.listeners()}
    for port, (label, source) in wanted.items():
        good = port in listening
        out.add("server", str(port), f"{label} on port {port}", "ready" if good else "you",
                "Answering now" if good else f"Nothing is on that port yet. Start it before this project ({source}).")


# Whether installs fetch from the shared package store. Set from Settings.
SHARED = True


def _uv() -> str | None:
    """uv, when it's on this PC: it creates environments and installs in a fraction of pip's time."""
    env = system_environment()
    search = os.pathsep.join([get_var(env, "PATH"), str(Path(get_var(env, "USERPROFILE") or Path.home()) / ".local" / "bin")])
    return shutil.which("uv.exe", path=search)


def store_environment() -> dict[str, str]:
    """Where uv, pip, npm, pnpm and Yarn keep what they download, so each package is fetched once.

    uv hard-links packages from its store into each project's .venv, and pnpm does the same for
    node_modules, so a second project gets them in a moment and without using more disk. Across
    drives a link isn't possible, and the store still saves the download.
    """
    if not SHARED:
        return {}
    store = paths.PACKAGES
    return {"UV_CACHE_DIR": str(store / "uv"), "UV_LINK_MODE": "hardlink", "PIP_CACHE_DIR": str(store / "pip"),
            "npm_config_cache": str(store / "npm"), "npm_config_store_dir": str(store / "pnpm"),
            "YARN_CACHE_FOLDER": str(store / "yarn")}


def task_environment() -> dict[str, str]:
    env = system_environment()
    for key, value in (("PYTHONUTF8", "1"), ("PYTHONUNBUFFERED", "1"), ("PIP_NO_INPUT", "1"), ("NO_COLOR", "1"),
                       ("CI", "1"), ("COREPACK_ENABLE_DOWNLOAD_PROMPT", "0"), *store_environment().items()):
        set_var(env, key, value)
    return env


def prepare_env_file(root: str, item: dict) -> Path:
    """Make sure the settings file exists and names what's missing, for editing."""
    base = Path(root).resolve()
    target = inside(base, item["file"])
    if not target.exists():
        example = next((target.parent / n for n in EXAMPLE_FILES if (target.parent / n).is_file()), None)
        if example:
            shutil.copyfile(example, target)
        else:
            target.write_text("", "utf-8")
    raw = target.read_bytes()
    if raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        present = {k.upper() for k in _variables(target)}
        lines = [f"{name}=" for name in item["missing"] if name.upper() not in present]
        if lines:
            start = "" if not raw or raw.endswith(b"\n") else "\n"
            with open(target, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(start + "\n".join(lines) + "\n")
    return target
