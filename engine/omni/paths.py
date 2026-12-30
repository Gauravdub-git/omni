"""Where Omni keeps things.

Everything lives inside the Omni folder itself (``omni/data``), so nothing is
written elsewhere on the machine. ``OMNI_DATA_DIR`` and ``OMNI_INSTANCE`` exist
so tests can run beside the real engine without touching its data.
"""

from __future__ import annotations

import os
from pathlib import Path

HOME = Path(__file__).resolve().parents[2]
UI_DIST = Path(os.environ.get("OMNI_UI_DIST") or HOME / "ui" / "dist")
DATA = Path(os.environ.get("OMNI_DATA_DIR") or HOME / "data")
LOGS = DATA / "logs"
BACKUPS = DATA / "backups"
DB_FILE = DATA / "omni.db"
ENGINE_LOG = DATA / "engine.log"
INSTANCE = os.environ.get("OMNI_INSTANCE") or "main"
# One package store for every project, beside Omni: each project's .venv and node_modules link to it.
PACKAGES = Path(os.environ.get("OMNI_PACKAGES") or HOME.parent / ".packages")
# Tests turn this off, so they don't open a browser for every start.
TAKE_PICTURES = os.environ.get("OMNI_PICTURES") != "0"
DEFAULT_PORT = int(os.environ.get("OMNI_PORT") or 5050)


def ensure() -> None:
    for folder in (DATA, LOGS, BACKUPS):
        folder.mkdir(parents=True, exist_ok=True)
