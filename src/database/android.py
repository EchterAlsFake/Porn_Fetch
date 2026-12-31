"""In-process Android PocketBase, using the same client, schema and repository.

The APK contains a source-built Go shared library in its native library folder.
No executable is downloaded or launched from writable application storage.
"""
from __future__ import annotations

import ctypes
import json
import re
import threading
from pathlib import Path

from src.shared.android_platform import is_android_device, native_library_path
from src.shared.file_io import run_worker

from .client import PocketBaseClient
from .constants import SUPERUSER_EMAIL
from .errors import PocketBaseError
from .service import PocketBaseService

# Go shared libraries must remain loaded for the lifetime of the Python process.
_libraries: dict[str, ctypes.CDLL] = {}
_load_lock = threading.Lock()


def native_library() -> Path:
    try:
        path = native_library_path("libpornfetch_pocketbase.so")
    except (OSError, ValueError, RuntimeError) as error:
        raise PocketBaseError("Android PocketBase platform configuration is unavailable or invalid.") from error
    if not path.is_file():
        raise PocketBaseError("This APK does not contain PocketBase for its Android architecture. Rebuild it with scripts/build_android.py.")
    return path


class AndroidPocketBaseService(PocketBaseService):
    """One native instance for the tracker and creator library; history stays off."""

    def __init__(self, data_directory, *, library_path=None):
        super().__init__(data_directory)
        self.library_path = library_path
        self._native = None
        self._running = False

    @property
    def is_running(self):
        return self._running

    def _load(self):
        if self._native is not None:
            return
        # A custom host build is supported for integration tests only.
        path = native_library() if is_android_device() or not self.library_path else Path(self.library_path)
        try:
            key = str(path.resolve(strict=True))
            with _load_lock:
                library = _libraries.get(key)
                if library is None:
                    library = ctypes.CDLL(key)
                    library.PFStart.argtypes = [ctypes.c_char_p] * 4
                    library.PFStart.restype = ctypes.c_void_p
                    library.PFStop.argtypes = []
                    library.PFStop.restype = ctypes.c_void_p
                    library.PFFree.argtypes = [ctypes.c_void_p]
                    library.PFFree.restype = None
                    _libraries[key] = library
                self._native = library
        except (AttributeError, OSError, ValueError) as error:
            raise PocketBaseError("Could not load the embedded PocketBase runtime. Check the APK and device architecture.") from error

    def _call(self, name, *arguments):
        self._load()
        native = self._native
        assert native is not None  # _load either initializes the runtime or raises.
        pointer = getattr(native, name)(*arguments)
        if not pointer:
            raise PocketBaseError("PocketBase returned an empty native result")
        try:
            result = json.loads(ctypes.string_at(pointer))
        except (ValueError, RecursionError):
            raise PocketBaseError("Invalid response from the embedded PocketBase runtime.") from None
        finally:
            native.PFFree(pointer)
        if not isinstance(result, dict):
            raise PocketBaseError("Invalid response from the embedded PocketBase runtime.")
        if result.get("error"):
            action = "start" if name == "PFStart" else "stop"
            raise PocketBaseError(f"The embedded PocketBase runtime could not {action}.")
        return result

    async def _launch(self, root: Path, password: str) -> PocketBaseClient:
        def launch():
            result = self._call("PFStart", *[
                str(value).encode("utf-8") for value in
                (self.data_directory, root / "migrations", SUPERUSER_EMAIL, password)])
            self._running = True
            endpoint = result.get("endpoint")
            if not isinstance(endpoint, str) or not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", endpoint):
                raise PocketBaseError("Invalid endpoint from the embedded PocketBase runtime.")
            return endpoint

        return PocketBaseClient(await run_worker(launch))

    def _shutdown(self) -> None:
        if self._running:
            try:
                self._call("PFStop")
            finally:
                self._running = False
