import asyncio
import errno
import os
import platform
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QCoreApplication, QFile, QIODevice, QObject, Signal
from tuf.api.serialization import DeserializationError

from src.backend import clients, update_cache
from src.shared.logging_setup import configure_app_logging
from src.shared.paths import get_original_executable_path, shared_data_dir
from src.shared.release import ROOT_FILE, validate_ifw_packages, verify_repository_manifest
from src.shared.service_transport import NETWORK_ERRORS, ServiceCore
from src.shared.tor_runtime import TorUnavailable
from src.shared.update_channels import (
    UpdateUnavailable,
    eligible_channels,
    newest,
    select_offer,
    validate_release,
    version_parts,
)
from src.shared.update_io import run_worker
from src.shared.version import BUILD_VERSION as __version__

logger = configure_app_logging(logger_name="PornFetch - [Update]")

DEFAULT_REPO_BASE_URL = "https://api.pornfetch.to/repo"
service_core = ServiceCore(clients.app_settings)


def _metadata_error(message):
    if service_core.tor_enabled:
        return service_core.policy.failed("metadata", detail=message)
    return ValueError(message)


def load_update_root() -> bytes:
    """Read the desktop trust anchor used by both updates and the offline smoke test."""
    resource = QFile(":/updates/root.json")
    if not resource.exists():
        return ROOT_FILE.read_bytes()
    if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
        raise ValueError("Cannot load update trust root")
    try:
        return bytes(resource.readAll())
    finally:
        resource.close()


def find_maintenance_tool() -> Path | None:
    """Locate the Qt Installer Framework maintenancetool binary in the installed application directory."""
    if env_path := os.environ.get("PORNFETCH_MAINTENANCETOOL_PATH"):
        p = Path(env_path).expanduser().resolve()
        if p.is_file() and (sys.platform == "win32" or os.access(p, os.X_OK)):
            return p

    orig = get_original_executable_path()
    if orig is None:
        return None

    name = "maintenancetool.exe" if sys.platform == "win32" else "maintenancetool"
    candidates = [
        orig.parent / name,
        orig.parent.parent / name,
        orig.parent.parent.parent.parent / "maintenancetool.app" / "Contents" / "MacOS" / "maintenancetool",
    ]
    for candidate in candidates:
        if candidate.is_file() and (sys.platform == "win32" or os.access(candidate, os.X_OK)):
            return candidate.resolve()
    return None


def launch_maintenance_tool(tool: Path, mode: str, *, repository: Path | None = None) -> None:
    """Keep IFW on local files; the app owns all repository network traffic."""
    flags = {"update": "--updater", "components": "--start-package-manager", "uninstall": "--start-uninstaller"}
    flag = flags[mode]
    uninstall = repository is None
    if uninstall:
        if mode != "uninstall":
            raise ValueError("A verified local repository is required")
        repository = update_cache.create_stage(shared_data_dir() / "verified-updates", uninstall=True)
    assert repository is not None
    try:
        if uninstall:
            # Removal needs no remote packages, even if the user switches modes.
            (repository / "Updates.xml").write_text("<Updates/>\n", encoding="utf-8")
        update_cache.launch_helper(
            repository,
            [str(tool), flag, "--set-temp-repository", repository.as_uri(), "--no-proxy"],
            cwd=str(tool.parent),
            creationflags=subprocess.DETACHED_PROCESS if sys.platform == "win32" else 0,
            start_new_session=sys.platform != "win32",
        )
    except BaseException:
        if uninstall:
            update_cache.discard_stage(repository)
        raise


class CheckUpdates:
    """Discover signed desktop and Android updates or manual iOS releases."""

    @staticmethod
    async def check(*, channel: str | None = None) -> dict | None:
        channel = channel or clients.app_settings.update_channel
        from src.shared.android_updates import check, is_android_device
        if is_android_device():
            return await run_worker(check, clients.app_settings, __version__, channel=channel)
        if sys.platform == "ios":
            return await CheckUpdates.check_ios_release(channel=channel)
        return await CheckUpdates.check_signed_repository(channel=channel)

    @staticmethod
    async def check_ios_release(*, channel: str | None = None) -> dict | None:
        """Discover published IPAs for manual sideloading, without an installer feed."""
        response = await service_core.request(url="https://pornfetch.to/download/catalog.json")
        response.raise_for_status()
        channel = channel or clients.app_settings.update_channel
        releases = [
            release for release in response.json()["releases"]
            if release["channel"] in eligible_channels(channel) and any(artifact["platform"] == "ios" and artifact["kind"] == "ipa"
                   and artifact["arch"] == "arm64" for artifact in release["artifacts"])
        ]
        release = newest(releases)
        if release is None or version_parts(release["version"]) <= version_parts(__version__):
            return None
        artifact = next(artifact for artifact in release["artifacts"]
                        if artifact["platform"] == "ios" and artifact["kind"] == "ipa"
                        and artifact["arch"] == "arm64")
        return {
            "version": release["version"], "channel": release["channel"], "source": "ios_catalog", "install_allowed": False,
            "download_size": artifact.get("size", 0),
            "release_url": "https://pornfetch.to/download/ios" + ("?channel=beta" if release["channel"] == "beta" else ""),
            "changelog": release.get("notes", ""), "changelog_format": "markdown",
        }

    @staticmethod
    async def check_signed_repository(*, include_current: bool = False, channel: str | None = None) -> dict | None:
        selected = channel or clients.app_settings.update_channel
        releases = []
        failure = None
        for feed in eligible_channels(selected):
            try:
                update = await CheckUpdates._check_repository(feed, include_current=include_current)
            except TorUnavailable:
                raise
            except (UpdateUnavailable, *NETWORK_ERRORS) as error:
                failure = error
                continue
            if update is not None:
                releases.append(update)
        result = select_offer(releases, failure)
        if include_current and result is None:
            raise ValueError("The component repositories are older than this installation or unavailable. Try again after its release repository is published.")
        return result

    @staticmethod
    async def _check_repository(channel: str, *, include_current: bool = False) -> dict | None:
        tag = platform.system().lower() + "_" + {"x86_64": "amd64", "x64": "amd64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
        url = DEFAULT_REPO_BASE_URL + "/" + channel + "/" + tag + "/"
        response = await service_core.request(url=url + "release.json", allow_redirects=False)
        if response.status_code == 404 and channel == "beta":
            # A beta repository may not have been published yet.
            return None
        if response.status_code == 404 or (response.status_code >= 400 and not service_core.tor_enabled):
            raise UpdateUnavailable(f"{channel} update repository returned HTTP {response.status_code}")
        if response.status_code != 200:
            raise _metadata_error(f"The update metadata request returned HTTP {response.status_code}; expected HTTP 200.")
        root_bytes = load_update_root()
        try:
            metadata, release = await run_worker(verify_repository_manifest, response.content, root_bytes, tag)
        except DeserializationError as error:
            content_type = response.headers.get("Content-Type", "unspecified")
            logger.error("Unreadable signed update metadata from %s (HTTP %s, Content-Type %s)",
                         url + "release.json", response.status_code, content_type)
            raise _metadata_error("The update server returned a response that could not be read as signed JSON metadata.") from error
        validate_release(release, channel)
        if service_core.tor_enabled:
            service_core.policy.metadata_verified()
        published = version_parts(release["version"])
        installed = version_parts(__version__)
        if published < installed or (published == installed and not include_current):
            return None
        if changelog_path := release.get("changelog_path"):
            try:
                notes = await service_core.fetch_bytes(
                    url + quote(changelog_path, safe="/"), allow_redirects=False,
                )
                await run_worker(metadata.signed.targets[changelog_path].verify_length_and_hashes, notes)
                release = {**release, "changelog": notes.decode("utf-8"), "changelog_format": "markdown"}
            except Exception:
                logger.warning("Could not fetch the verified release changelog; using the signed manifest's notes.")
        # Staging downloads every signed target, including optional components.
        download_size = sum(target.length for target in metadata.signed.targets.values())
        return {**release, "metadata": metadata, "repository_url": url, "source": "signed_repository",
                "download_size": download_size}


def _validate_stage(stage, update):
    xml = ET.parse(stage / "Updates.xml")
    validate_ifw_packages(xml, update["version"], update["release_timestamp"])
    if any(el.tag in {"DownloadableArchives", "UpdateFile"} and "://" in (el.text or "") for el in xml.iter()):
        raise ValueError("External update content is not permitted")


def _progress_reporter(emit):
    """Limit GUI notifications to ten per second, retaining endpoints."""
    last = float("-inf")

    def report(current, total):
        nonlocal last
        now = time.monotonic()
        if current == 0 or current == total or now - last >= 0.1:
            emit(current, total)
            last = now

    return report


class AutoUpdater(QObject):
    """Prepare a verified update and hand it off to the platform installer."""

    statusReport = Signal(str)
    updateProgress = Signal(float, float)
    handoffStarted = Signal()
    finished = Signal()
    outcome = Signal(str, str)

    def __init__(
        self,
        parent: QObject | None = None,
        before_update: Callable[[], Awaitable[None]] | None = None,
        request_shutdown: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.before_update = before_update
        self.request_shutdown = request_shutdown
        self._running = False

    async def run(self, mode: str = "update", update: dict | None = None) -> None:
        if self._running:
            return
        self._running = True
        try:
            await self._run(mode, update)
        except asyncio.CancelledError:
            message = self.tr("Update cancelled.")
            self.updateProgress.emit(0, 0)
            self.statusReport.emit(message)
            self.outcome.emit("info", message)
            raise
        except Exception as error:
            logger.exception("Update launch failed")
            if isinstance(error, OSError) and error.errno == errno.ENOSPC:
                message = self.tr("Not enough free space for the update. Free up space and try again.")
            else:
                message = self.tr("Could not prepare the update: %s: %s") % (type(error).__name__, error)
            self.statusReport.emit(message)
            self.outcome.emit("error", message)
        finally:
            self._running = False
            self.finished.emit()

    async def _run(self, mode: str = "update", update: dict | None = None) -> None:
        if mode not in {"update", "components"}:
            raise ValueError(f"Unsupported maintenance mode: {mode}")
        from src.shared.android_updates import is_android_device, prepare_install, request_install
        if is_android_device():
            self.statusReport.emit(self.tr("Downloading and verifying the Android update…"))
            cancel = threading.Event()
            report = _progress_reporter(self.updateProgress.emit)

            def progress(current, total):
                if not cancel.is_set():
                    report(current, total)

            command = await run_worker(prepare_install, clients.app_settings, __version__, progress, cancel, update,
                                       on_cancel=cancel.set)
            # A cancelled worker must never be able to publish an install request.
            self.handoffStarted.emit()
            request_install(command)
            message = self.tr("APK verified. Waiting for Android's installation confirmation…")
            self.statusReport.emit(message)
            self.outcome.emit("info", message)
            return
        tool = find_maintenance_tool()
        if not tool:
            message = self.tr("Automatic updates require the Qt Maintenance Tool. Download the latest build from the website instead.")
            self.statusReport.emit(message)
            self.outcome.emit("warning", message)
            return

        if update is None:
            update = await CheckUpdates.check_signed_repository(include_current=mode == "components")
        if update is None:
            message = self.tr("No update available.")
            self.statusReport.emit(message)
            self.outcome.emit("info", message)
            return
        repository = await self._stage_repository(update)

        try:
            self.statusReport.emit(self.tr("Preparing the verified update…"))
            if self.before_update:
                await self.before_update()
            self.handoffStarted.emit()
            self.statusReport.emit(self.tr("Launching Qt Maintenance Tool…"))
            logger.info("Launching maintenancetool: %s (%s, verified local repository)", tool, mode)
            launch_maintenance_tool(tool, mode, repository=repository)
        except BaseException:
            await run_worker(update_cache.discard_stage, repository)
            raise

        self.statusReport.emit(self.tr("Updater launched. Closing Porn Fetch…"))
        if self.request_shutdown:
            # Use the same cooperative download/recovery teardown as a normal
            # window close. Only start it after the installer was opened.
            self.request_shutdown()
        else:
            QCoreApplication.quit()

    async def _stage_repository(self, update):
        """Pin ALL IFW metadata and payload bytes before handing control to IFW."""
        metadata = update["metadata"]
        total = sum(target.length for target in metadata.signed.targets.values())
        cache = shared_data_dir() / "verified-updates"
        stage = update_cache.create_stage(cache, size=total)
        try:
            completed = 0
            progress = _progress_reporter(self.updateProgress.emit)
            self.statusReport.emit(self.tr("Downloading and verifying the update…"))
            progress(0, total)
            for name, target in metadata.signed.targets.items():
                path = stage / name
                path.parent.mkdir(parents=True, exist_ok=True)
                await service_core.download_verified(
                    update["repository_url"] + quote(name, safe="/"), target, path,
                    on_progress=lambda size: progress(completed + size, total),
                )
                completed += target.length
            await run_worker(_validate_stage, stage, update)
            return stage
        except BaseException:
            await run_worker(update_cache.discard_stage, stage)
            raise
