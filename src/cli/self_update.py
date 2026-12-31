"""Verified updates for standalone, frozen CLI builds."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import certifi
from filelock import FileLock, Timeout
from platformdirs import user_cache_dir
from rich.filesize import decimal
from tuf.api.metadata import TargetFile
from tuf.ngclient import Updater

from src.shared import update_cache
from src.shared.error_reporting import redact_log_text
from src.shared.file_integrity import file_fingerprint
from src.shared.release import release_time
from src.shared.update_channels import (
    UpdateUnavailable,
    eligible_channels,
    select_offer,
    validate_release,
    version_parts,
)
from src.shared.update_feeds import lookup_target
from src.shared.update_io import require_space, run_worker

from . import prompts, update_installer
from .terminal import make_download_progress, terminal_console
from .update_installer import check_cancelled

if TYPE_CHECKING:
    from src.shared.service_transport import ServiceFetcher

UPDATE_REPO_URL = "https://api.pornfetch.to/repo/cli"
REPOSITORY_URL = os.environ.get("PORNFETCH_CLI_UPDATE_REPO_URL", UPDATE_REPO_URL).rstrip("/") + "/"
ROOT_FILE = Path(__file__).with_name("update_root.json")
BUILD_FILE = Path(__file__).with_name("update_build.json")


def target_name(system: str | None = None, machine: str | None = None) -> str:
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    if system not in {"linux", "windows", "darwin"}:
        raise ValueError(f"No CLI update target for {system}/{machine}")
    aliases = {"x86_64": "amd64", "x64": "amd64", "aarch64": "arm64", "i386": "x86", "i686": "x86"}
    machine = aliases.get(machine, machine)
    if system == "linux" and machine == "x86":
        machine = "x32"
    allowed = {
        "linux": {"amd64", "arm64", "x32", "riscv64", "s390x", "ppc64le"},
        "windows": {"amd64", "arm64", "x86"},
        "darwin": {"amd64", "arm64"},
    }
    if machine not in allowed[system]:
        raise ValueError(f"No CLI update target for {system}/{machine}")
    return f"{system}/{machine}.zip"


def _installation_path() -> Path:
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Source and package-manager installations must be updated with their original installer")
    executable = Path(sys.executable)
    if executable.is_symlink() or executable.is_junction() or not executable.is_file():
        raise RuntimeError("The installed CLI must be a regular file")
    executable = executable.resolve()
    restricted = ("/usr/", "/bin/", "/sbin/", "/opt/", "/Applications/", "/System/")
    if sys.platform == "win32":
        program_files = [os.environ.get("ProgramFiles", "C:\\Program Files"), os.environ.get("ProgramFiles(x86)", "C:\\Program Files (x86)")]
        if any(executable.is_relative_to(Path(directory).resolve()) for directory in program_files):
            raise RuntimeError("This installation is managed by an installer; update it with that installer")
    elif str(executable).startswith(restricted):
        raise RuntimeError("This installation is managed by the system; update it with the system package manager")
    if not os.access(executable.parent, os.W_OK):
        raise RuntimeError(f"The install directory is not writable: {executable.parent}")
    return executable


def _download_update(updater: Updater, target: TargetFile, fetcher: ServiceFetcher, *,
                     filepath: Path | None = None, cancel=None) -> Path:
    with make_download_progress(terminal_console(stderr=True)) as progress:
        task = progress.add_task("Downloading update", total=target.length, unit="bytes")

        def advance(size):
            check_cancelled(cancel)
            progress.advance(task, size)

        fetcher.on_chunk = advance
        try:
            path = updater.download_target(target, filepath=str(filepath) if filepath else None)
            check_cancelled(cancel)
            progress.update(task, verified=True)
            return Path(path)
        finally:
            fetcher.on_chunk = None


def _find_offer(channel, pq_mode, cancel):
    from src.cli.settings import SettingsStore
    from src.shared.service_transport import ServiceFetcher

    settings = SettingsStore().load()
    if pq_mode is not None:
        settings = settings.overridden(pq_mode=pq_mode)
    build = json.loads(BUILD_FILE.read_text(encoding="utf-8"))
    current = build["version"]
    name = build.get("target") or target_name()
    selected = channel or settings.update_channel
    if getattr(sys, "frozen", False) and not (os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR")):
        os.environ["SSL_CERT_FILE"] = certifi.where()
    offers = []
    failure = None
    for feed in eligible_channels(selected):
        check_cancelled(cancel)
        cache = Path(user_cache_dir("PornFetch")) / "cli-update" / feed
        metadata_dir, target_dir = cache / "metadata", cache / "targets"
        metadata_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fetcher = ServiceFetcher(settings)
        fetcher.on_chunk = lambda _: check_cancelled(cancel)
        repository = (REPOSITORY_URL + feed + "/" if REPOSITORY_URL == UPDATE_REPO_URL + "/"
                      else REPOSITORY_URL.replace("{channel}", feed))
        try:
            with FileLock(cache / "metadata.lock", timeout=0):
                updater = Updater(
                    metadata_dir=str(metadata_dir), metadata_base_url=repository + "metadata/",
                    target_dir=str(target_dir), target_base_url=repository + "targets/",
                    bootstrap=ROOT_FILE.read_bytes(), fetcher=fetcher,
                )
                target = lookup_target(updater, name, feed)
        except UpdateUnavailable as error:
            failure = error
            continue
        finally:
            fetcher.on_chunk = None
        if target is None:
            continue
        custom = validate_release(target.custom or {}, feed)
        if version_parts(custom["version"]) <= version_parts(current):
            continue
        offers.append(dict(version=custom["version"], channel=feed, released=release_time(custom.get("release_timestamp")),
                           target=target, name=name, updater=updater, fetcher=fetcher, cache=target_dir))
    offer = select_offer(offers, failure)
    if offer is None:
        print(f"No newer {selected} update is available (installed: {current}).")
        return None
    if offer.get("partial_check"):
        print("One release feed was unavailable. Showing the newest verified update from the reachable feed.",
              file=sys.stderr)
    print(f"Porn Fetch CLI {offer['version']} {offer['channel'].title()}")
    print(f"Installed: {current} {build.get('channel', 'stable').title()}")
    print(f"Target: {name}")
    print(f"Download size: {decimal(offer['target'].length)}")
    return offer


def _prepare(offer, executable, stage, cancel):
    check_cancelled(cancel)
    original = file_fingerprint(executable)
    cache = offer["cache"]
    size = offer["target"].length
    # TUF verifies a temporary file before copying it to our private download.
    temporary = Path(tempfile.gettempdir())
    require_space(temporary, size)
    require_space(cache, size * (2 if temporary.stat().st_dev == cache.stat().st_dev else 1))
    with tempfile.TemporaryDirectory(dir=cache) as folder:
        archive = _download_update(offer["updater"], offer["target"], offer["fetcher"],
                                   filepath=Path(folder) / "bundle.zip", cancel=cancel)
        update_installer.stage_bundle(archive, stage, offer["name"], offer["version"], executable,
                                      offer["released"], offer["channel"], cancel=cancel)
    if file_fingerprint(executable) != original:
        raise ValueError("The installed CLI changed during the download. Restart the CLI and try again.")
    return update_installer.prepare_helper(stage, executable, cancel)


def _launch(stage: Path, executable: Path, digest: str):
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    update_cache.launch_helper(
        stage,
        [str(stage / update_installer.HELPER), "--apply-update", str(stage), str(executable), digest],
        cwd=str(stage), creationflags=flags, start_new_session=sys.platform != "win32", close_fds=True,
        env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
    )


def _safe_error(error: Exception) -> str:
    if isinstance(error, Timeout):
        return "Another CLI update is in progress."
    if isinstance(error, OSError) and error.filename:
        detail = error.strerror or type(error).__name__
    else:
        detail = str(error)
    return (redact_log_text(detail, hide_urls=True).strip() or type(error).__name__).splitlines()[0][:240]


def _recover_installation() -> None:
    try:
        installed = _installation_path()
    except RuntimeError:
        # Managed builds may still check for a release.
        return
    message = update_installer.recover_interrupted(installed)
    if message:
        print(message)
    update_installer.prune_stages(installed.parent)


async def run_self_update_async(*, check_only: bool, assume_yes: bool, on_staged: Callable[[], None] | None = None,
                                channel: str | None = None, pq_mode: str | None = None) -> int:
    cancel = threading.Event()
    try:
        # A previous helper may have been interrupted even if the latest release is now installed.
        if not check_only and getattr(sys, "frozen", False):
            await run_worker(_recover_installation)
        offer = await run_worker(_find_offer, channel, pq_mode, cancel, on_cancel=cancel.set)
        if not offer or check_only:
            return 0
        executable = _installation_path()
        if not assume_yes:
            if not sys.stdin or not sys.stdin.isatty() or not await prompts.confirm(
                "Install signed update?", default=False,
            ).ask_async():
                print("Update cancelled.")
                return 0

        stage = update_cache.create_stage(executable.parent, prefix=update_installer.PREFIX,
                                          size=executable.stat().st_size)
        try:
            digest = await run_worker(_prepare, offer, executable, stage, cancel, on_cancel=cancel.set)
            # Launch only on the owning task, after the cancellable worker has returned.
            check_cancelled(cancel)
            _launch(stage, executable, digest)
        except BaseException:
            await run_worker(update_cache.discard_stage, stage)
            raise
    except Exception as error:
        print(f"CLI update failed: {_safe_error(error)}", file=sys.stderr)
        if error.__cause__ is not None and isinstance(error.__cause__, Exception):
            print(f"Cause: {_safe_error(error.__cause__)}", file=sys.stderr)
        return 1

    # Once launched, a notification failure must never trigger a retry or clean up the helper.
    if on_staged is not None:
        try:
            on_staged()
        except Exception:
            on_staged = None
    next_step = "Closing the CLI to finish installation." if on_staged else "Exit now to finish installation."
    try:
        print(f"Update staged. {next_step} Result: {stage / 'result.txt'}")
    except OSError:
        pass
    return 0


def run_self_update(*, check_only: bool, assume_yes: bool, on_staged: Callable[[], None] | None = None,
                    channel: str | None = None, pq_mode: str | None = None) -> int:
    return asyncio.run(run_self_update_async(check_only=check_only, assume_yes=assume_yes,
                                             on_staged=on_staged, channel=channel, pq_mode=pq_mode))
