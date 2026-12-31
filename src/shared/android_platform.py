"""Read the application identity and native library directory published by Android."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def is_android_device() -> bool:
    return sys.platform == "android" or hasattr(sys, "getandroidapilevel") or bool(os.environ.get("ANDROID_ARGUMENT"))


def android_private() -> Path:
    value = os.environ.get("ANDROID_PRIVATE")
    if not value or not Path(value).is_absolute():
        raise RuntimeError("Android app-private storage is unavailable")
    return Path(value)


def platform_info() -> dict:
    value = json.loads((android_private() / "pornfetch-platform.json").read_text(encoding="utf-8"))
    if (not isinstance(value, dict) or value.get("package") != "to.pornfetch.app"
            or value.get("abi") not in ("arm64-v8a", "armeabi-v7a", "x86", "x86_64")):
        raise ValueError("Unsupported Android application identity")
    return value


def native_library_path(name: str) -> Path:
    """Use the installed APK directory, never a relative or writable fallback."""
    directory = os.environ.get("PORNFETCH_ANDROID_NATIVE_LIB_DIR") or platform_info().get("nativeLibraryDir")
    if not isinstance(directory, str) or not Path(directory).is_absolute() or Path(name).name != name:
        raise ValueError("Invalid Android native library path")
    folder = Path(directory)
    path = folder / name
    if (".." in folder.parts or folder.is_symlink() or path.is_symlink()
            or os.access(folder, os.W_OK) or os.access(path, os.W_OK)):
        raise ValueError("Expected an installed Android native library")
    return path
