"""Clearline's own settings folder (separate from Scriptline's).

Windows: %APPDATA%/Clearline, Mac: ~/Library/Application Support/Clearline,
Linux: ~/.config/Clearline. The environment variable CLEARLINE_HOME points it
somewhere else (the tests use this so they never touch the real folder).
It holds settings.json, memory.json (what the app has learned), last_error.txt
and, on a Mac, cache/coreml (the model as compiled for the Apple chip).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def app_home() -> Path:
    """The folder, created if needed."""
    if os.environ.get("CLEARLINE_HOME"):
        home = Path(os.environ["CLEARLINE_HOME"])
    elif sys.platform.startswith("win"):
        home = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Clearline"
    elif sys.platform == "darwin":
        home = Path.home() / "Library" / "Application Support" / "Clearline"
    else:
        home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Clearline"
    try:
        home.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return home


def settings_file() -> Path:
    return app_home() / "settings.json"


def load_settings() -> dict:
    """The saved settings, or {} when there are none yet (or the file is damaged)."""
    try:
        data = json.loads(settings_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    """Save settings safely: write a new file, then swap it in, so a crash never leaves half a file."""
    path = settings_file()
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass
