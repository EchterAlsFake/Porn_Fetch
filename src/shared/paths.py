from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Porn Fetch"
APP_AUTHOR = "EchterAlsFake"


def get_original_executable_path() -> Path | None:
    """Find the application file used to locate tools beside an installation."""
    # Nuitka supplies __compiled__ as a module global, including in onefile builds.
    original = getattr(globals().get("__compiled__"), "original_argv0", None)
    for candidate in (original, os.environ.get("APPIMAGE"), sys.argv[0] if sys.argv else None):
        if not candidate:
            continue
        try:
            path = Path(candidate)
            if path.is_file():
                return path.resolve(strict=True)
        except (OSError, TypeError, ValueError):
            continue
    return None


def _platform_path(kind: str) -> Path:
    try:
        from platformdirs import user_config_path, user_data_path
        function = user_config_path if kind == "config" else user_data_path
        return Path(function(APP_NAME, APP_AUTHOR))
    except ImportError:
        if os.name == "nt":
            base = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
        elif sys_platform() == "darwin":
            base = Path.home() / "Library/Application Support"
        else:
            variable = "XDG_CONFIG_HOME" if kind == "config" else "XDG_DATA_HOME"
            fallback = ".config" if kind == "config" else ".local/share"
            base = Path(os.environ.get(variable, Path.home() / fallback))
        return base / APP_NAME


def sys_platform() -> str:
    return sys.platform


def config_dir() -> Path:
    return _platform_path("config") / "cli"


def data_dir() -> Path:
    return _platform_path("data") / "cli"


def shared_data_dir() -> Path:
    """Data shared by the GUI and CLI, notably the licensing database."""
    preferred = _platform_path("data")
    # Older GUI builds used QStandardPaths (author/app and Roaming on Windows).
    # Reuse that database in place so upgrading never consumes another machine.
    if os.name == "nt":
        legacy = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / APP_AUTHOR / APP_NAME
    elif sys_platform() == "darwin":
        legacy = Path.home() / "Library/Application Support" / APP_AUTHOR / APP_NAME
    else:
        legacy = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / APP_AUTHOR / APP_NAME
    if not (preferred / "licensing.sqlite3").exists() and (legacy / "licensing.sqlite3").exists():
        return legacy
    return preferred

