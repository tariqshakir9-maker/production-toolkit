"""Clearline: cleans up and upscales AI-generated or old footage (and stills) to 4K.

The sister app to Scriptline. See clearline/DESIGN.md for how the parts fit together.
"""
from __future__ import annotations

APP_NAME = "Clearline"

try:  # the release build writes the version number into _version.py
    from ._version import __version__  # type: ignore
except Exception:  # running from the source code
    __version__ = "dev"
