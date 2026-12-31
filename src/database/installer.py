"""PocketBase automated platform detection, download, and installation."""
from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import zipfile
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urljoin

from src.shared.android_platform import is_android_device
from src.shared.file_io import run_worker
from src.shared.paths import shared_data_dir
from src.shared.pocketbase_release import DEFAULT_POCKETBASE_VERSION, Release, install_archive, platform_asset, release
from src.shared.update_channels import version_parts

from .errors import PocketBaseError

logger = logging.getLogger(__name__)


def resolve_platform(
    os_name: str | None = None,
    machine: str | None = None,
) -> tuple[str, str, str]:
    try:
        return platform_asset(os_name or platform.system(), machine or platform.machine())
    except ValueError as error:
        raise PocketBaseError(str(error)) from error


def _release(version, os_name, machine) -> Release:
    try:
        return release(os_name or platform.system(), machine or platform.machine(), version)
    except ValueError as error:
        raise PocketBaseError(str(error)) from error


def get_pocketbase_download_url(
    version: str = DEFAULT_POCKETBASE_VERSION,
    os_name: str | None = None,
    machine: str | None = None,
) -> tuple[str, str]:
    """Return a release URL only when the application knows its checksum."""
    asset = _release(version, os_name, machine)
    return asset.url, asset.binary


def check_system_path() -> Path | None:
    """Return the path to a PocketBase binary found on PATH, or None."""
    if is_android_device():
        return None
    binary_name = "pocketbase.exe" if sys.platform == "win32" else "pocketbase"
    which = shutil.which(binary_name) or shutil.which("pocketbase")
    if which:
        candidate = Path(which).resolve()
        if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
            return candidate
    return None


def get_default_bin_dir() -> Path:
    """Return the platform-appropriate directory for user-installed binaries."""
    return shared_data_dir() / "bin"


def legacy_bin_dir() -> Path:
    """Search the previous install location without moving an existing binary."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "Porn Fetch" / "bin"


def verify_pocketbase_binary(binary_path: Path, *, expected_version: str | None = None) -> str:
    """Run `pocketbase --version` to ensure the binary is functional and compatible."""
    if not binary_path.is_file():
        raise PocketBaseError(f"PocketBase binary file does not exist: {binary_path}")
    if sys.platform != "win32" and not os.access(binary_path, os.X_OK):
        raise PocketBaseError(f"PocketBase binary is not executable: {binary_path}")

    try:
        creation_flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        proc = subprocess.run(
            [str(binary_path.absolute()), "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            text=True,
            check=False,
            creationflags=creation_flags,
        )
    except (OSError, UnicodeError, subprocess.SubprocessError) as error:
        raise PocketBaseError("Could not run the PocketBase version check.") from error
    if proc.returncode != 0:
        raise PocketBaseError(f"PocketBase check failed with code {proc.returncode}.")
    output = proc.stdout.strip()
    match = re.fullmatch(r"pocketbase(?:\.exe)? version v?([0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6})", output, re.I)
    if not match or version_parts(match[1]) < (0, 40):
        raise PocketBaseError("Expected PocketBase version 0.40 or newer.")
    if expected_version and match[1] != expected_version:
        raise PocketBaseError("PocketBase executable version differs from the requested release.")
    return output


@contextmanager
def _download_response(url: str, *, stop: threading.Event | None = None):
    """Keep the selected route active through streaming and the final installation check."""
    from curl_cffi import requests

    from src.shared.network_policy import require_https
    from src.shared.tor_transport import auxiliary_connection

    connection = auxiliary_connection()

    def check():
        if stop is not None and stop.is_set():
            raise asyncio.CancelledError
        if connection.guard:
            connection.guard.check()

    headers = {"User-Agent": "Porn-Fetch-Installer", "Accept-Encoding": "identity"}
    try:
        with requests.Session(**connection.session_options(), verify=True) as session:
            for _ in range(6):
                check()
                require_https(url)
                # Reapply DNS and proxy policy to the GitHub asset redirect too.
                with connection.resolve(url, session) as resolver, session.stream(
                    "GET", url, headers=headers, allow_redirects=False, proxy=connection.request_proxy,
                    timeout=30, **resolver,
                ) as response:
                    if response.status_code in {301, 302, 303, 307, 308} and response.headers.get("Location"):
                        url = urljoin(url, response.headers["Location"])
                        continue
                    if response.status_code != 200:
                        raise PocketBaseError(f"PocketBase download failed (HTTP {response.status_code}).")
                    yield response, check
                    return
        raise PocketBaseError("Too many redirects downloading PocketBase.")
    except requests.exceptions.RequestException:
        raise PocketBaseError("Could not download PocketBase. Check your connection settings.") from None


def download_and_extract_pocketbase(
    target_dir: Path | None = None,
    version: str = DEFAULT_POCKETBASE_VERSION,
    os_name: str | None = None,
    machine: str | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
    *,
    stop: threading.Event | None = None,
) -> Path:
    """Download via the selected route. Validate the archive and binary before replacement."""
    if is_android_device():
        raise PocketBaseError("Android uses the embedded PocketBase runtime from the APK.")
    asset = _release(version, os_name, machine)
    destination = (target_dir or get_default_bin_dir()).resolve()
    try:
        with _download_response(asset.url, stop=stop) as (response, check):
            return install_archive(
                asset, destination, response.iter_content(chunk_size=65536),
                length=response.headers.get("Content-Length"), progress=progress_callback,
                verify=verify_pocketbase_binary, check=check,
            )
    except (ValueError, zipfile.BadZipFile, OSError) as error:
        raise PocketBaseError(f"Could not install PocketBase: {error}") from error


def install_pocketbase(
    force_download: bool = False,
    target_dir: Path | None = None,
    version: str = DEFAULT_POCKETBASE_VERSION,
    progress_callback: Callable[[int, int], None] | None = None,
    *,
    stop: threading.Event | None = None,
) -> tuple[Path, str]:
    """Check PATH first (unless force_download=True); otherwise download and install.

    Returns:
        tuple[Path, str]: (binary_path, "path" | "downloaded")
    """
    if not force_download:
        if path_binary := check_system_path():
            try:
                verify_pocketbase_binary(path_binary)
                return path_binary, "path"
            except PocketBaseError as exc:
                logger.warning("PocketBase on PATH was found at %s but failed verification: %s", path_binary, exc)

    installed_binary = download_and_extract_pocketbase(
        target_dir=target_dir,
        version=version,
        progress_callback=progress_callback,
        stop=stop,
    )
    return installed_binary, "downloaded"


async def install_pocketbase_async(*, force_download: bool = False) -> tuple[Path, str]:
    """Keep terminal interaction responsive and join the installer on cancellation."""
    stop = threading.Event()
    return await run_worker(install_pocketbase, force_download=force_download, stop=stop, on_cancel=stop.set)
