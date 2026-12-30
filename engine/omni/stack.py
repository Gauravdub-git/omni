"""What each service is built with, in the words people use: Vite, FastAPI, Streamlit.

Read from the project's own files and never by running anything. Answers are kept until
the files behind them change, because every view of a project asks for this.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import needs
from .models import Definition, Service

# The first match names the service, so what sits on top comes before what it's made of.
NODE = [("next", "Next.js"), ("nuxt", "Nuxt"), ("astro", "Astro"), ("@remix-run/dev", "Remix"), ("@sveltejs/kit", "SvelteKit"),
        ("@angular/core", "Angular"), ("electron", "Electron"), ("expo", "Expo"), ("react-scripts", "React"), ("vite", "Vite"),
        ("@nestjs/core", "NestJS"), ("fastify", "Fastify"), ("express", "Express"), ("koa", "Koa")]
BESIDE = [("react", "React"), ("vue", "Vue"), ("svelte", "Svelte"), ("solid-js", "Solid"), ("preact", "Preact")]
PYTHON = [("streamlit", "Streamlit"), ("gradio", "Gradio"), ("dash", "Dash"), ("fastapi", "FastAPI"), ("flask", "Flask"),
          ("django", "Django"), ("starlette", "Starlette"), ("aiohttp", "aiohttp"), ("tornado", "Tornado")]
TOOLS = {"streamlit": "Streamlit", "gradio": "Gradio", "flask": "Flask", "jupyter": "Jupyter", "http.server": "Python"}
NAMES = {"npm": "Node.js", "node": "Node.js", "python": "Python", "executable": "Program"}

_kept: dict[tuple, tuple[tuple, list[str]]] = {}


def _stamp(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _node(folder: Path) -> list[str]:
    try:
        package = json.loads((folder / "package.json").read_text("utf-8-sig"))
        names = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
    except (OSError, ValueError, AttributeError, TypeError):
        return []
    out = next(([label] for key, label in NODE if key in names), [])
    return out + next(([label] for key, label in BESIDE if key in names and label not in out), [])


def _python(service: Service, entry: Path | None) -> list[str]:
    if service.module and service.target in TOOLS:
        return [TOOLS[service.target]]
    try:
        text = entry.read_text("utf-8", errors="replace")[:200_000] if entry else ""
    except OSError:
        text = ""
    imported = set(re.findall(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", text, re.M))
    if entry and entry.name == "manage.py" and "django" in text:
        return ["Django"]
    return next(([label] for key, label in PYTHON if key in imported), [])


def labels(service: Service, root: str) -> list[str]:
    """One or two words for a service, such as ["Vite", "React"]."""
    base = Path(root)
    folder = base / service.cwd
    entry = None
    if service.runner == "python":
        try:
            entry = needs.entry_file(service, base)
        except (OSError, ValueError):
            entry = None
    watched = entry or folder / "package.json"
    key, stamp = (root, service.name), (service.runner, service.target, service.module, service.cwd, str(watched), _stamp(watched))
    if (held := _kept.get(key)) and held[0] == stamp:
        return held[1]
    found = _python(service, entry) if service.runner == "python" else _node(folder) if service.runner in ("npm", "node") else []
    out = found or [NAMES[service.runner]]
    _kept[key] = (stamp, out)
    return out


def of(definition: Definition, root: str) -> dict[str, list[str]]:
    return {s.name: labels(s, root) for s in definition.services}
