"""Run the real GUI startup in a disposable, offline build-test environment."""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path


def _close_smoke_logs(directory: Path) -> None:
    """Release only files in this run's log directory before Windows removes it."""
    root = logging.getLogger()
    for logger in (root, *root.manager.loggerDict.values()):
        if not isinstance(logger, logging.Logger):
            continue
        for handler in tuple(logger.handlers):
            if isinstance(handler, logging.FileHandler):
                if Path(handler.baseFilename).is_relative_to(directory):
                    logger.removeHandler(handler)
                    handler.close()
            elif isinstance(handler, logging.StreamHandler):
                # A detached Windows console can fall back to a real file.
                if getattr(handler.stream, "name", None) == str(directory / "console.log"):
                    logger.removeHandler(handler)
                    handler.stream.close()
                    handler.close()


def run_isolated_smoke() -> int:
    from src.backend.app_constants import SMOKE_WORKSPACE

    if SMOKE_WORKSPACE is None or "--smoke-test" not in sys.argv:
        raise RuntimeError("Start a fresh process with --smoke-test before importing GUI settings.")

    # The settings manager already opens an explicit INI inside this workspace.
    # Do not change Qt's process-wide settings format or native search paths.
    with SMOKE_WORKSPACE as temporary:
        root = Path(temporary).resolve()
        overrides = {
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_STATE_HOME": str(root / "state"),
            "PORN_FETCH_LOG_DIR": str(root / "logs"),
            "QT_QUICK_BACKEND": os.environ.get("QT_QUICK_BACKEND", "software"),
            "QML_DISK_CACHE_PATH": str(root / "cache" / "qml"),
        }
        keys = (*overrides, "PORN_FETCH_TEST_ENV", "QML_DISABLE_DISK_CACHE", "QT_WAYLAND_DISABLED_INTERFACES")
        previous = {key: os.environ.get(key) for key in keys}
        try:
            os.environ.pop("PORN_FETCH_TEST_ENV", None)
            os.environ.update(overrides)
            from src.backend.application_startup import main

            main()
            return 0
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            _close_smoke_logs(root / "logs")
