"""QML-facing application state, signals and service coordination."""
import asyncio
import os
import shutil
import sys
from logging import FileHandler
from pathlib import Path
from threading import Event
from typing import AsyncIterator

from base_api.modules.config import IteratorConfig, make_iterator_config
from PySide6.QtCore import (
    Property,
    QCoreApplication,
    QLocale,
    QObject,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtQuick import QQuickTextDocument
from tuf.api.exceptions import RepositoryError

from src.backend import account_controller as accounts
from src.backend import clients, update_cache
from src.backend import library_controller as library
from src.backend import network_controller as network
from src.backend.android_storage import (
    SHARED_DOWNLOADS,
    copy_to_folder,
    folder_destination,
    picker_folder,
    save_shared_download,
    set_downloads_active,
    shared_downloads_available,
)
from src.backend.app_constants import SMOKE_WORKSPACE
from src.backend.application_startup import _native_android, is_android, is_ios, is_mobile
from src.backend.application_startup import main as main
from src.backend.config import (
    IS_SOURCE_RUN,
    TEMP_DIRECTORY,
    TEMP_DIRECTORY_SEGMENTS,
    TEMP_DIRECTORY_STATES,
    __version__,
    app_settings,
)
from src.backend.download_executor import DownloadExecutor, OutputFolderError
from src.backend.download_manager import DownloadListModel, DownloadManager
from src.backend.license_bridge import LicenseBridge
from src.backend.login_manager import (
    provider_is_logged_in,
)
from src.backend.notifications import NotificationCenter
from src.backend.preparation import VideoPreparation, allowed_download_quality
from src.backend.update_service import AutoUpdater, CheckUpdates, find_maintenance_tool, launch_maintenance_tool
from src.backend.video_processor import ProcessVideos
from src.database.bridge import DatabaseBridge
from src.shared.access import (
    FREE_COLLECTION_PREVIEW,
    bulk_video_requires_premium,
    download_parallelism,
    public_collection_items,
)
from src.shared.account_capabilities import ACCOUNT_PROVIDERS, account_provider_key
from src.shared.error_reporting import ERROR_REPORT_DISCLOSURE, ERROR_REPORT_EXAMPLE, report_exception
from src.shared.errors import SNILeak
from src.shared.ffmpeg import has_ffmpeg
from src.shared.file_io import media_export_name
from src.shared.logging_setup import configure_app_logging
from src.shared.media import VideoFilters, VideoObject, quality_requires_premium
from src.shared.network_policy import Connection
from src.shared.paths import shared_data_dir
from src.shared.provider_accounts import account_list_name, history_browser
from src.shared.provider_routing import ContentKind, container_stream, resolve_container, route_url
from src.shared.release import GITHUB_RELEASES_URL
from src.shared.route_guard import ProtectedTransfer
from src.shared.service_transport import TorServiceFailure
from src.shared.session_vault import Passphrase, SessionVault
from src.shared.session_vault.hardware import validate_pin
from src.shared.tor_runtime import TorUnavailable
from src.shared.tor_transport import configure as configure_tor_transport
from src.shared.update_channels import UpdateUnavailable

FORCE_DISABLE_AV = not has_ffmpeg()


def _select_windows_file(path: Path) -> bool:
    """Explorer /select can lose the selection on the first visit to a folder."""
    import ctypes

    try:
        shell = ctypes.WinDLL("shell32")
        ole = ctypes.WinDLL("ole32")
        if ole.CoInitialize(None) < 0:
            return False
        item = ctypes.c_void_p()
        try:
            if shell.SHParseDisplayName(ctypes.c_wchar_p(str(path)), None, ctypes.byref(item), 0, None) < 0:
                return False
            # With a count of zero the absolute item ID identifies the file.
            return shell.SHOpenFolderAndSelectItems(item, 0, None, 0) == 0
        finally:
            if item:
                ole.CoTaskMemFree(item)
            ole.CoUninitialize()
    except OSError:
        return False


class DownloadStopEvent(asyncio.Event):
    """An asyncio stop flag whose identity survives API config copies."""
    def __deepcopy__(self, memo: dict[int, object]) -> "DownloadStopEvent":
        memo[id(self)] = self
        return self


class Backend(QObject):
    showMessage = Signal(str)
    loginStateChanged = Signal()
    accountStateChanged = Signal()
    vaultMethodsChanged = Signal()
    accountFetchStateChanged = Signal()
    cleanupChanged = Signal()
    queueUndoChanged = Signal()
    queueResult = Signal(str, str, bool)
    lookupFinished = Signal(str)
    downloadsChanged = Signal()
    busyChanged = Signal()
    activityChanged = Signal()
    inputErrorsChanged = Signal()
    preparationStatusChanged = Signal()
    updateAvailable = Signal("QVariantMap")
    updateProgress = Signal(float, float)
    updateStatus = Signal(str)
    updateFinished = Signal()
    updateHandoffStarted = Signal()
    updateCheckStarted = Signal()
    proxyTestSucceeded = Signal(str, "QVariantMap")
    proxyTestFailed = Signal(str, str)
    proxySslError = Signal(str, str)
    proxyApplied = Signal(bool)
    privacyCheckChanged = Signal()
    shutdownStarted = Signal()
    shutdown_complete = Signal()
    libraryExportChanged = Signal()
    libraryPreviewReady = Signal(str)
    libraryExportFinished = Signal(str)

    def __init__(self, parent: QObject | None = None, *, mobile_layout: bool = False,
                 recover_queue: bool = True, load_saved_accounts: bool = True,
                 notifications: NotificationCenter | None = None):
        super().__init__(parent)
        self._init_runtime_state(notifications)
        self._init_account_operations(load_saved_accounts=load_saved_accounts)
        configure_tor_transport(app_settings)
        log_level = app_settings.log_level_map.get(app_settings.log_level)
        self.logger = configure_app_logging(logger_name="Porn Fetch - [Backend]", level=log_level, log_file="PornFetch.log")
        self.auto_updater = AutoUpdater(self, request_shutdown=self.initiate_shutdown)
        self.auto_updater.updateProgress.connect(self.updateProgress)
        self.auto_updater.statusReport.connect(self.updateStatus)
        self.auto_updater.handoffStarted.connect(self.updateHandoffStarted)
        self.auto_updater.outcome.connect(self._update_outcome)
        self.showMessage.connect(self.handle_message)
        app_settings.restartRequired.connect(self.setting_requires_restart)
        app_settings.movePocketBaseData.connect(self.pocketbase_data_changed)
        self.ensure_temp()

        # Apply saved routing before the first provider client is requested.
        self.load_clients()
        self.bind_runtime_settings()
        if recover_queue and (not mobile_layout or is_android):
            self.bind_download_recovery()

    def _init_runtime_state(self, notifications: NotificationCenter | None = None):
        """Set up in-memory state, models and signals without starting application services."""
        self._background_tasks: set[asyncio.Task[object]] = set()
        self._library_task: asyncio.Task | None = None
        self._library_selection = None
        self._library_pending = {}
        self._activity_active = False
        self._account_fetch_task: asyncio.Task[object] | None = None
        self._account_fetch_in_progress = False
        self._fetch_stop = asyncio.Event()
        self._video_fetch_task: asyncio.Task[object] | None = None
        self._input_errors = {}
        self._init_queue_state()
        self._prepared_items = 0
        self._preparation_had_errors = False
        from src.shared.proxy_consent import ProxyConsent
        self._proxy_consent = ProxyConsent()
        self._proxy_candidate = None
        self._proxy_test_task: asyncio.Task[object] | None = None
        self._privacy_task = None
        self._privacy_result = ""
        self._update_check_task: asyncio.Task[object] | None = None
        self._update_check_requested = False
        self._update_check_manual = False
        self._available_update = None
        self._verified_update = None
        self._services_started = False
        self._auto_update_task: asyncio.Task[object] | None = None
        self._shutdown_task: asyncio.Task[None] | None = None
        self._download_tasks: dict[str, asyncio.Task[object]] = {}
        self._download_stop_events: dict[str, asyncio.Event] = {}
        self._client_refresh_pending = False
        self._route_restarts = set()
        self._download_semaphore = asyncio.Semaphore(1)
        self._free_download_semaphore = asyncio.Semaphore(1)
        self._license_bridge: LicenseBridge | None = None
        self._restart_warning_shown = False
        self._downloads_model = DownloadListModel(self, premium_access=self.has_premium_access)
        self.download_manager = DownloadManager(self._downloads_model)
        self._preparation = VideoPreparation(self)
        self.download_manager.video_added.connect(self.video_added_signal)
        self.notifications = notifications if notifications is not None else NotificationCenter(app_settings, self)
        self._init_decisions()
        self.creator_bridge = None
        self.database_bridge: DatabaseBridge | None = None
        self._database_directory = Path(app_settings.pocketbase_data_path).expanduser().resolve()
        self._pending_pocketbase_move: tuple[Path, Path] | None = None
        self._is_shutting_down = False

    def has_premium_access(self) -> bool:
        bridge = getattr(self, "_license_bridge", None)
        return bool(bridge and bridge.isPremium)

    @Slot(str, result="QVariantList")
    def matchingWebsites(self, query: str) -> list[dict]:
        from src.shared.supported_websites import supported_websites

        sites = supported_websites(query)
        for site in sites:
            for field in ("details", "notice"):
                if site[field]:
                    site[field] = QCoreApplication.translate("SupportedWebsitesPage", site[field])
        return sites

    @Property(str, constant=True)
    def errorReportDisclosure(self) -> str:
        return QCoreApplication.translate("ErrorReporting", ERROR_REPORT_DISCLOSURE)

    @Property(str, constant=True)
    def errorReportExample(self) -> str:
        return ERROR_REPORT_EXAMPLE

    @Property(bool, notify=loginStateChanged)
    def loginInProgress(self) -> bool:
        return bool(self._account_tasks)

    @Property(bool, notify=accountFetchStateChanged)
    def accountFetchInProgress(self) -> bool:
        return self._account_fetch_in_progress

    @Property(bool, notify=busyChanged)
    def busy(self) -> bool:
        return self._video_fetch_task is not None

    @Property("QVariantMap", notify=inputErrorsChanged)
    def inputErrors(self):
        return dict(self._input_errors)

    @Slot(str)
    def clear_input_error(self, field):
        if self._input_errors.pop(field, None) is not None:
            self.inputErrorsChanged.emit()

    @Property(str, notify=preparationStatusChanged)
    def preparationStatus(self):
        return self.tr("Preparing your download list. Items added: %s") % self._prepared_items

    @Property(bool, notify=activityChanged)
    def activityActive(self) -> bool:
        return self._activity_active

    @Slot()
    def _update_activity(self) -> None:
        active = bool(
            self._background_tasks
            or (self._license_bridge is not None and self._license_bridge.busy)
            or (self.database_bridge is not None and self.database_bridge.busy)
            or (getattr(self, "creator_bridge", None) is not None and self.creator_bridge.activity)
            or self._is_shutting_down
        )
        if active != self._activity_active:
            self._activity_active = active
            self.activityChanged.emit()

    def _init_account_operations(self, directory=None, *, load_saved_accounts=True):
        self._login_task = None
        self._account_tasks = {}
        self._account_states = {}
        self._account_generation = {}
        self._account_jobs = {}
        self._account_lists = {}
        self._active_account_source = None
        if not load_saved_accounts:
            # Public provider checks need route state, but no vault or key discovery.
            self._vault = None
            self._saved_methods = {}
            return
        if directory is None:
            if SMOKE_WORKSPACE is not None:
                directory = Path(SMOKE_WORKSPACE.name)
            elif _native_android and os.environ.get("ANDROID_PRIVATE"):
                directory = Path(os.environ["ANDROID_PRIVATE"]).parent / "no_backup"
            elif is_ios:
                directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
            else:
                directory = shared_data_dir()
        self._vault = SessionVault(directory / "account-sessions")
        self._saved_methods = {key: self._vault.method(key) for key in ACCOUNT_PROVIDERS}

    @Property(str, constant=True)
    def lastAccountProvider(self):
        return app_settings.account_provider

    @Slot(str)
    def select_account_provider(self, key):
        if key in ACCOUNT_PROVIDERS:
            app_settings.account_provider = key

    def _connection(self, key):
        if key in self._account_states:
            return self._account_states[key]
        if self._saved_methods.get(key):
            return {"phase": "locked", "configured": True}
        client = clients.existing_account_client(key)
        if client is None:
            return {"phase": "disconnected", "configured": False}
        live = provider_is_logged_in(key)
        configured = live or bool(any(getattr(client, "credentials", {}).values()))
        # A pre-existing handle or identifier is configuration, not proof that
        # this connection was authenticated by the adapter.
        return {"phase": "pending" if configured else "disconnected", "configured": configured}

    @Property("QVariantMap", notify=accountStateChanged)
    def accountStates(self):
        states = {key: dict(self._connection(key), savedMethod=self._saved_methods.get(key, ""))
                  for key in ACCOUNT_PROVIDERS}
        for key, provider in ACCOUNT_PROVIDERS.items():
            if any(source.local_input for source in provider.collections):
                states[key]["browserHistory"] = (history_browser(clients.existing_account_client(key)) or "").title()
        return states

    @Property("QStringList", notify=vaultMethodsChanged)
    def vaultMethods(self):
        return list(self._vault.methods) if self._vault is not None else []

    @Slot(str, str, result=bool)
    def valid_vault_input(self, method, secret):
        """Check the same input rules as enrollment without opening a session."""
        try:
            if method == "passphrase":
                Passphrase.validate(secret)
            elif method in ("pin", "tpm"):
                validate_pin(secret)
            else:
                return False
        except ValueError:
            return False
        return True

    def _refresh_ios_biometrics(self):
        if is_ios and self._vault is not None and self._vault.refresh_biometrics():
            self.vaultMethodsChanged.emit()

    @Property("QVariantMap", notify=accountFetchStateChanged)
    def accountSources(self):
        sources = {}
        for key, jobs in self._account_jobs.items():
            sources[key] = {}
            for source, job in jobs.items():
                sources[key][source] = dict(job)
                items = self._account_lists.get(key, {}).get(source)
                if items is not None:
                    sources[key][source]["choices"] = [account_list_name(item) for item in items]
        return sources

    @Property("QVariantList", constant=True)
    def accountProviders(self) -> list[dict]:
        return [
            {
                "key": provider.key,
                "icon": provider.icon,
                "name": provider.name,
                "login": provider.login or "",
                "browserImport": provider.browser_import or "",
                "creatorImport": provider.creator_import,
                "emailRequired": provider.email_required,
                "collections": [
                    {"key": collection.key, "label": collection.label, "urlHint": collection.url_hint,
                     "chooseList": collection.choose_list, "localInput": collection.local_input or "",
                     "requiresLocalInput": collection.requires_local_input}
                    for collection in provider.collections
                ],
            }
            for provider in ACCOUNT_PROVIDERS.values()
        ]

    @Property("QVariantMap", notify=accountStateChanged)
    def accountLoginStatus(self) -> dict[str, bool]:
        return {
            provider.name: self._connection(provider.key)["phase"] == "connected"
            for provider in ACCOUNT_PROVIDERS.values()
        }

    def account_operation_succeeded(self, key: str) -> bool:
        """A failed replacement can leave the previous account connected."""
        state = self._account_states.get(key, {})
        return state.get("phase") == "connected" and not state.get("error")

    @Slot(str, str)
    def _update_outcome(self, severity: str, message: str) -> None:
        self.notifications.publish(message, self.tr("App updates"), severity, key="update-install")

    @Slot(str)
    def _license_rejected(self, message: str) -> None:
        self.notifications.publish(message, self.tr("License rejected"), "error", key="license")

    @Slot(bool, str)
    def _license_imported(self, success: bool, message: str) -> None:
        self.notifications.publish(
            message, self.tr("License imported") if success else self.tr("License import failed"),
            "success" if success else "error", key="license-import")

    @Slot(str)
    def _license_operation_failed(self, message: str) -> None:
        self.notifications.publish(message, self.tr("License"), "error", key="license-operation")

    @Slot()
    def _refresh_creator_access(self) -> None:
        if (creators := getattr(self, "creator_bridge", None)) is not None:
            creators.refreshAccess()

    def set_license_bridge(self, license_bridge: LicenseBridge) -> None:
        self._license_bridge = license_bridge
        license_bridge.licenseRejected.connect(self._license_rejected)
        license_bridge.importFinished.connect(self._license_imported)
        license_bridge.operationFailed.connect(self._license_operation_failed)
        license_bridge.entitlementChanged.connect(self._enforce_quality_access)
        license_bridge.entitlementChanged.connect(self._apply_premium_quality_default)
        license_bridge.entitlementChanged.connect(self._enforce_parallel_access)
        license_bridge.busyChanged.connect(self._update_activity)
        license_bridge.entitlementChanged.connect(self._refresh_creator_access)
        self._enforce_quality_access()
        self._apply_premium_quality_default()
        self._enforce_parallel_access()
        self._update_activity()

    def _apply_premium_quality_default(self) -> None:
        if self.has_premium_access():
            app_settings.apply_premium_quality_default()

    def _enforce_quality_access(self) -> None:
        if not app_settings.set_premium_quality_available(self.has_premium_access()):
            # Access can change the available streams even when the default stays the same.
            self._downloads_model.enforce_quality_access()

    @Slot(int)
    def set_default_quality(self, quality_index: int) -> None:
        quality = app_settings.mappings_quality.get(quality_index)
        if quality is None:
            return
        if quality_requires_premium(quality) and not self.has_premium_access():
            self.logger.warning("Rejected locked default quality: %s", quality)
            return
        app_settings.quality = quality_index

    # Slots / Signals connected to the Configuration / Settings

    @Slot(QObject, bool, bool)
    def highlight_title_format(self, document: QQuickTextDocument, dark, high_contrast):
        from src.backend.title_highlighter import TitleFormatHighlighter

        highlighter = self._title_highlighters.get(document)
        if highlighter is None:
            highlighter = TitleFormatHighlighter(document.textDocument(), dark, high_contrast)
            self._title_highlighters[document] = highlighter
            document.destroyed.connect(lambda: self._title_highlighters.pop(document, None))
        else:
            highlighter.set_theme(dark, high_contrast)

    @Property(str, constant=True)
    def installed_release(self):
        from src.shared.version import BUILD_CHANNEL, BUILD_VERSION
        return f"{BUILD_VERSION} {BUILD_CHANNEL.title()}"

    @Slot()
    def check_for_updates(self) -> None:
        """Request an update check, deferring it until QtAsyncio is running."""
        self._request_update_check(manual=True)

    @Slot()
    def check_for_updates_background(self) -> None:
        self._request_update_check()

    def _startup_allowed(self) -> bool:
        return (not self._is_shutting_down and not app_settings.smoke_test
                and not app_settings.network_choice_pending and bool(app_settings.setup_completed))

    def _request_update_check(self, *, manual=False) -> None:
        if not self._startup_allowed():
            return
        if manual:
            self._update_check_manual = True
        self._update_check_requested = True
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._start_update_check()

    def start_async_services(self) -> None:
        """Start deferred services from inside the running QtAsyncio loop."""
        clients.schedule_retired_session_cleanup()
        if self._update_check_requested:
            self._start_update_check()

    @Slot()
    def start_configured_services(self) -> None:
        """First-use setup must finish before licensing, history or update requests."""
        if self._is_shutting_down:
            self._schedule_shutdown()
            return
        if self._services_started or not self._startup_allowed():
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # Startup's coroutine will retry after QtAsyncio begins.
        self._services_started = True
        if not is_mobile and SMOKE_WORKSPACE is None:
            self._spawn(asyncio.to_thread(update_cache.prune_stages, shared_data_dir() / "verified-updates"),
                        name="update-cache-cleanup", report_errors=False)
        if self._license_bridge is not None:
            self._license_bridge.start()
        if self.database_bridge is not None:
            self.database_bridge.start()
        if getattr(self, "creator_bridge", None) is not None:
            self.creator_bridge.start()
        self.start_async_services()

    def _start_update_check(self) -> None:
        self._update_check_requested = False
        # Keep the selected offer and Android metadata cache stable until the worker exits.
        if self._auto_update_task is not None and not self._auto_update_task.done():
            self._update_check_manual = False
            return
        if self._update_check_task is not None and not self._update_check_task.done():
            return

        self._available_update = None
        self._verified_update = None
        self.updateCheckStarted.emit()

        self._update_check_task = self._spawn(
            self._check_for_updates(),
            name="update-check",
        )

    async def _check_for_updates(self) -> None:
        try:
            while True:
                channel = app_settings.update_channel
                update = await CheckUpdates.check(channel=channel)
                if channel == app_settings.update_channel:
                    break
        except Exception as error:
            self.logger.exception("Update check failed")
            if isinstance(error, TorUnavailable):
                message = str(error)
            elif isinstance(error, UpdateUnavailable):
                message = self.tr("The update repository is unavailable. Try again later.")
            elif isinstance(error, (ValueError, KeyError, RepositoryError)):
                message = self.tr("Could not verify the update information. No update was installed.")
            else:
                message = self.tr("The update check failed. Check your connection and try again later.")
            self.updateStatus.emit(message)
            self.notifications.publish(message, self.tr("App updates"), "error", key="update-check",
                                       quiet=not self._update_check_manual,
                                       direct=self._update_check_manual and not isinstance(error, TorServiceFailure))
            self._update_check_manual = False
            return
        if update is None:
            message = self.tr("No newer update is available on the selected channel. Stable subscribers receive only newer Stable releases.")
            self.updateStatus.emit(message)
            if self._update_check_manual:
                self.notifications.publish(message, self.tr("App updates"), "info", key="update-check", direct=True)
            self._update_check_manual = False
            return

        install_allowed = False
        message = update.get("entitlement_message", "Release metadata could not be authenticated.")
        if update.get("source") in {"signed_repository", "signed_android"}:
            install_allowed = True
            message = self.tr("Updates are free for everyone.")
            if update.get("source") == "signed_repository":
                install_allowed = not IS_SOURCE_RUN and find_maintenance_tool() is not None
                message = (self.tr("Porn Fetch will save download progress and close. The installer will guide you through the update.")
                           if install_allowed else self.tr("Download the latest version from the releases page to update this copy."))
        if is_ios:
            install_allowed = False
            message = self.tr("Download the latest IPA and install it with your sideloading tool.")
        if update.get("partial_check"):
            message += "\n" + self.tr("One channel was unavailable. A newer release may exist there.")
        details = {
            "automatic": not self._update_check_manual,
            "install_allowed": install_allowed,
            "entitlement_message": message,
            "version": str(update.get("version", "")),
            "channel": str(update.get("channel", "")),
            "download_size": update.get("download_size", 0),
            "release_url": str(update.get("release_url") or GITHUB_RELEASES_URL),
            "important_info": str(update.get("important_info", "")),
            "changelog": str(update.get("changelog") or "Release notes are available on the GitHub releases page."),
            "changelog_format": str(update.get("changelog_format") or ""),
        }
        self._update_check_manual = False
        self._verified_update = update
        self._available_update = details
        self.logger.info("New update found: %s", details["version"])
        self.updateAvailable.emit(details)
        if details["automatic"]:
            self.notifications.publish(self.tr("Version %s is available.") % details["version"],
                                       self.tr("App updates"), "info", key="update-check", action="updates")

    @Slot()
    def review_update(self):
        if self._auto_update_task is not None and not self._auto_update_task.done():
            return
        if self._available_update:
            self.updateAvailable.emit({**self._available_update, "automatic": False})

    @Slot(str, result=str)
    def download_error_details(self, job_id: str) -> str:
        if app_settings.anonymous_mode:
            return self.tr("Turn off Hide sensitive details on screen to view the Python traceback and video URL.")
        return self._downloads_model.error_details(job_id) or self.tr("No error details are available for this download.")

    @Slot()
    def cancel_update(self) -> None:
        if self._auto_update_task is not None and not self._auto_update_task.done():
            self._auto_update_task.cancel()

    @Slot()
    def auto_update(self) -> None:
        """Download and install the available update without blocking QML."""
        from src.shared.android_updates import is_android_device

        if self._is_shutting_down:
            return

        # Android APKs embed Python sources and do not use the desktop installer.
        if IS_SOURCE_RUN and not is_android_device():
            message = self.tr("Automatic updates are only available in installed builds. Use the download link instead.")
            self.updateStatus.emit(message)
            self.notifications.publish(message, self.tr("App updates"), "warning", key="update-install")
            self.updateFinished.emit()
            return

        if self._auto_update_task is not None and not self._auto_update_task.done():
            return

        self._auto_update_task = self._spawn(
            self.auto_updater.run(update=self._verified_update),
            name="auto-update",
        )

    def _record_result(self, job_id, path, *, skipped=False):
        if is_mobile:
            # The export destination can differ from this private staging file.
            self._downloads_model.record_result(job_id, "", skipped)
            return
        # Job IDs can be reused after removal. Earlier session rows must still reveal their own file.
        result_id = job_id if job_id not in self._result_paths else f"{job_id}:{len(self._result_paths)}"
        self._result_paths[result_id] = path.resolve()
        self._downloads_model.record_result(job_id, path.name, skipped, result_id=result_id)
        self.queueResult.emit(result_id, path.name, skipped)

    @Slot(str)
    def show_in_folder(self, result_id):
        from PySide6.QtCore import QProcess
        from PySide6.QtGui import QDesktopServices

        path = self._result_paths.get(result_id)
        if not path:
            return
        folder = QUrl.fromLocalFile(str(path.parent))
        if sys.platform == "darwin":
            program, arguments = "/usr/bin/open", ["-R", str(path)]
        elif sys.platform.startswith("linux") and shutil.which("dbus-send"):
            program = "dbus-send"
            arguments = ["--session", "--print-reply", "--reply-timeout=3000",
                         "--dest=org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                         "org.freedesktop.FileManager1.ShowItems", "array:string:" + path.as_uri(), "string:"]
        else:
            if sys.platform == "win32":
                if _select_windows_file(path) or QProcess.startDetached("explorer", ["/select,", str(path)])[0]:
                    return
            QDesktopServices.openUrl(folder)
            return

        # The helper can launch successfully and still fail to select a moved file.
        process = QProcess(self)

        def finished(code, status):
            if code or status == QProcess.ExitStatus.CrashExit:
                QDesktopServices.openUrl(folder)
            process.deleteLater()

        def failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                QDesktopServices.openUrl(folder)
                process.deleteLater()

        process.finished.connect(finished)
        process.errorOccurred.connect(failed)
        process.start(program, arguments)

    @Slot()
    def open_output_folder(self) -> None:
        from PySide6.QtGui import QDesktopServices

        destination = app_settings.android_output_folder if is_android else ""
        if destination == SHARED_DOWNLOADS:
            self.notifications.publish(self.tr("Completed files are in shared Downloads/Porn Fetch. Open them in a file manager or media player."),
                                       self.tr("Output folder"), "info", key="output-folder", direct=True)
            return
        try:
            folder = QUrl(destination) if destination else app_settings.path_to_file_url(app_settings.output_path)
        except (OSError, RuntimeError, ValueError):
            folder = QUrl()
        if not folder.isValid() or not QDesktopServices.openUrl(folder):
            self.notifications.publish(self.tr("Open the configured output folder using your file manager."),
                                       self.tr("Output folder"), "warning", key="output-folder", direct=True)

    @Slot()
    def open_log_folder(self) -> None:
        from PySide6.QtGui import QDesktopServices

        # FileHandler keeps the absolute path used at startup, even for relative log files.
        folder = next((Path(handler.baseFilename).parent for handler in self.logger.handlers
                       if isinstance(handler, FileHandler)), None)
        if folder and folder.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            return
        self.notifications.publish(
            self.tr("Search for PornFetch.log in your file manager."),
            self.tr("Could not open the log folder"), "warning", key="log-folder", direct=True,
        )

    @Slot()
    def retry_failed_downloads(self) -> None:
        for item in tuple(self._downloads_model._items):
            if item.get("status") == "failed":
                self.download_video(item["jobId"])

    @Slot(str, result=str)
    def set_android_output_folder(self, folder_url: str) -> str:
        folder = picker_folder(folder_url)
        if not folder:
            message = self.tr("Could not use that folder. Choose another folder and try again.")
            if app_settings.setup_completed:
                self.handle_message(message)
            return message
        app_settings.android_output_folder = folder
        return ""

    @Property(bool, constant=True)
    def android_shared_downloads_available(self) -> bool:
        return is_android and shared_downloads_available()

    @Slot()
    def use_android_shared_downloads(self) -> None:
        if self.android_shared_downloads_available:
            app_settings.android_output_folder = SHARED_DOWNLOADS

    async def _save_to_output_folder(self, source: Path, destination: str | None = None,
                                     *, stop_event: asyncio.Event | None = None) -> None:
        destination = destination or app_settings.android_output_folder
        if is_ios and not destination:
            # With “Use app storage”, the verified file is already in the app's shared Documents.
            return
        try:
            name = await asyncio.to_thread(media_export_name, source)
        except OSError as error:
            raise OutputFolderError("Cannot read the completed download") from error
        if destination == SHARED_DOWNLOADS:
            try:
                await save_shared_download(source, app_settings.skip_existing_files, display_name=name,
                                           stop_event=stop_event)
            except Exception as error:
                self.logger.exception("Could not save download to Android shared Downloads")
                raise OutputFolderError("Android shared Downloads is unavailable") from error
            return
        folder_url = QUrl(destination)
        if not folder_url.isValid() or folder_url.scheme() not in ("content", "file"):
            raise OutputFolderError("Choose a download destination in Settings")
        target_path = folder_destination(folder_url, name)
        try:
            await copy_to_folder(source, target_path, app_settings.skip_existing_files, stop_event)
        except Exception as error:
            self.logger.exception("Could not save download to the configured output folder")
            raise OutputFolderError("Configured output folder is unavailable") from error

    @staticmethod
    def _restart_settings():
        return (app_settings.track_videos, app_settings.pocketbase_data_path, app_settings.core_style, app_settings.language)

    @Slot()
    def setting_requires_restart(self) -> None:
        if self.sender() is app_settings and self._restart_settings() == self._startup_settings:
            self._restart_warning_shown = False
            self.notifications.clear_restart()
        elif not self._restart_warning_shown:
            self._restart_warning_shown = True
            self.notifications.require_restart()

    @Slot()
    def restart_application(self) -> None:
        if is_mobile or self._is_shutting_down:
            return
        if (self.busy or any(not task.done() for task in self._download_tasks.values())
                or self.libraryExportBusy or (self.creator_bridge and self.creator_bridge.activity)
                or (self._auto_update_task and not self._auto_update_task.done())):
            self.notifications.publish(self.tr("Finish or stop active work before restarting."),
                                       self.tr("Restart later"), "warning", direct=True)
            return
        self._restart_requested = True
        self.initiate_shutdown()

    @Slot(str)
    def handle_message(self, message: str) -> None:
        self.notifications.publish(message, severity="error", key="operation-error",
                                   quiet=app_settings.supress_errors)

    @Slot(str, str)
    def pocketbase_data_changed(self, old_path: str, new_path: str) -> None:
        # Always move from the directory in use, even after several edits.
        self._pending_pocketbase_move = None
        source = self._database_directory
        destination = Path(new_path).expanduser().resolve()
        if destination == source:
            return
        if destination.is_relative_to(source):
            self.notifications.publish(
                self.tr("Choose a folder outside the current PocketBase directory to move existing history."))
            return
        if destination.exists():
            self.notifications.publish(
                self.tr("The selected PocketBase data directory already exists. It will be used after restart, "
                        "but the current data will not be moved into it.")
            )
            return
        self._pending_pocketbase_move = (source, destination)
        self.notifications.publish(self.tr("The PocketBase data directory will be moved after the application shuts down."))

    @Slot()
    def cancel_fetching(self):
        self._fetch_stop.set()
        if self._video_fetch_task is not None:
            self._video_fetch_task.cancel()

    def _init_decisions(self):
        self._cleanup_busy = False
        self._cleanup_plan = None
        self.notifications.decisionAccepted.connect(self._accept_decision)
        self.notifications.decisionRejected.connect(self._reject_decision)

    @Slot(str)
    def _reject_decision(self, action):
        if action == "clear-temporary-files":
            self._cleanup_plan = None

    @Property(bool, notify=cleanupChanged)
    def cleanupBusy(self):
        return self._cleanup_busy

    @Slot()
    def clear_temporary_files(self):
        self._start_cleanup(False)

    def _start_cleanup(self, confirmed):
        if self._cleanup_busy or self._is_shutting_down:
            return
        if any(not task.done() for task in self._download_tasks.values()):
            self.notifications.publish(self.tr("Finish or stop downloads before cleaning up."), direct=True)
            return
        if confirmed and not self._cleanup_plan:
            return
        self._cleanup_busy = True
        self.cleanupChanged.emit()
        self._spawn(self._cleanup(confirmed), name="download-cleanup")

    async def _cleanup(self, confirmed):
        from src.backend.download_cleanup import clean, plan_cleanup

        stop = Event()
        title = self.tr("Free up space")
        try:
            if confirmed:
                files, self._cleanup_plan = self._cleanup_plan, None
                if not files:
                    return
                freed = await clean(files, stop)
                message = self.tr("Space freed: %s") % QLocale().formattedDataSize(freed)
                if freed < sum(item.size for item in files):
                    message += " " + self.tr("Some files could not be verified or removed.")
                self.notifications.publish(message, self.tr("Cleanup complete"), key="cleanup")
                return

            private = None
            if _native_android:
                private = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)) / "downloads"
            self._cleanup_plan = await asyncio.to_thread(
                plan_cleanup, Path(TEMP_DIRECTORY), Path(app_settings.output_path).expanduser(),
                private, app_settings.android_output_folder)
            if not self._cleanup_plan:
                self.notifications.publish(self.tr("No temporary downloads found."), title, direct=True)
                return
            size = QLocale().formattedDataSize(sum(item.size for item in self._cleanup_plan))
            self.notifications.request_decision(
                "clear-temporary-files", title,
                self.tr("Remove up to %s of download parts and verified duplicate copies? "
                        "Some downloads will restart from the beginning. Your queue and exported files stay.") % size)
        except OSError:
            self.notifications.publish(self.tr("Some files could not be verified or removed."), title, "warning", direct=True)
        finally:
            stop.set()
            self._cleanup_busy = False
            self.cleanupChanged.emit()

    @Slot()
    def reset_pornfetch(self):
        self.notifications.request_decision(
            "reset-settings",
            self.tr("Reset settings to defaults?"),
            self.tr("This clears saved preferences, including proxy, Tor and DNS settings. "
                    "Your downloaded files and error reporting choice stay intact. "
                    "Restart Porn Fetch afterwards to apply all changes."),
        )

    @Property(bool, constant=True)
    def maintenance_available(self) -> bool:
        return not is_mobile and find_maintenance_tool() is not None

    @Slot(str)
    def open_maintenance(self, mode: str) -> None:
        if mode not in {"components", "uninstall"} or self._is_shutting_down:
            return
        if not self.maintenance_available:
            self.notifications.publish(
                self.tr("This copy has no Qt Maintenance Tool. Use an official installer to manage an installation. For a portable or source copy, remove its application folder when it is no longer needed."),
                self.tr("Installation"), "info", key="maintenance")
            return
        self.notifications.request_decision(
            "maintenance-" + mode, self.tr("Open Qt Maintenance Tool?"),
            self.tr("Porn Fetch will close and save download progress. The maintenance tool will let you choose what to change or remove."))

    @Slot(str)
    def _accept_decision(self, action):
        if action == "clear-temporary-files":
            self._start_cleanup(True)
        elif action == "clear-download-list":
            self._clear_download_list()
        elif action == "reset-settings":
            if app_settings.reset():
                self.notifications.require_restart()
                self.notifications.publish(
                    self.tr("Settings have been reset to their defaults. Restart the application to apply them."),
                    key="settings-reset",
                )
        elif action in {"maintenance-components", "maintenance-uninstall"}:
            pending = self._auto_update_task
            if pending is not None and not pending.done():
                return
            if action == "maintenance-components":
                self.notifications.publish(
                    self.tr("Downloading and verifying installation components. Qt Maintenance Tool will open when they are ready."),
                    self.tr("Installation"), "info", key="maintenance")
                self._auto_update_task = self._spawn(
                    self.auto_updater.run("components"), name="component-manager")
                return
            tool = find_maintenance_tool()
            if tool is None:
                self.notifications.publish(self.tr("The Qt Maintenance Tool could not be found."),
                                           severity="error", key="maintenance")
                return
            try:
                launch_maintenance_tool(tool, action.removeprefix("maintenance-"))
            except OSError:
                self.logger.exception("Could not open Qt Maintenance Tool")
                self.notifications.publish(self.tr("The Qt Maintenance Tool could not be opened. Try opening it from the installation folder."),
                                           severity="error", key="maintenance")
                return
            self.initiate_shutdown()

    @Slot(object)
    def load_clients(self, _locale: str | None = None) -> None:
        if self._is_shutting_down:
            return
        self.cancelPrivacyCheck()
        if clients.route_changed():
            self._change_route()
            return
        if any(not task.done() for task in self._background_tasks):
            self._client_refresh_pending = True
            self.logger.info("Deferring client refresh until active tasks finish")
            return

        self._client_refresh_pending = False
        clients.refresh_clients()
        self.logger.setLevel(app_settings.log_level_map.get(app_settings.log_level, "INFO"))
        self.accountStateChanged.emit()

    @Slot()
    def startPrivateSession(self):
        from src.shared.download_recovery import new_checkpoint_session
        new_checkpoint_session(Path(TEMP_DIRECTORY_STATES))
        self._change_route(new_identity=True)
        self.notifications.publish(self.tr("Website cookies cleared. Saved logins are locked."), key="private-session")

    def _change_route(self, *, new_identity=False):
        return network.change_route(self, app_settings, new_identity=new_identity)

    def connectionChanged(self, *_):
        # Reconnect through the selected route. Never probe a third-party host.
        if is_ios and app_settings.service_transport in {"tor", "tor_all"}:
            from src.shared.tor_runtime import runtime
            runtime.network_changed()
            if app_settings.service_transport == "tor_all":
                self._change_route()
                return
        if app_settings.require_protected_connection:
            self._change_route()

    def _android_network_changed(self, *_):
        if self._is_shutting_down:
            return
        mode = app_settings.service_transport
        if mode in {"tor", "tor_all"}:
            from src.shared.tor_runtime import runtime
            runtime.network_changed()
        if mode == "tor_all" or app_settings.require_protected_connection:
            self._change_route()

    def _watch_android_network(self) -> bool:
        # Qt can report the last available transport instead of Android's
        # default one, especially when the cellular network stays connected.
        private = os.environ.get("ANDROID_PRIVATE")
        if not _native_android or not private:
            return False
        from PySide6.QtCore import QFileSystemWatcher
        watcher = QFileSystemWatcher(self)
        if not watcher.addPath(str(Path(private) / "default-network.signal")):
            watcher.deleteLater()
            return False
        watcher.fileChanged.connect(self._android_network_changed)
        self._network_watcher = watcher
        return True

    @Slot()
    def update_logging(self) -> None:
        # Logging preferences take effect even while a transfer is active.
        if not self._is_shutting_down:
            clients.configure_client_logging()
            self.logger.setLevel(app_settings.log_level_map.get(app_settings.log_level, "INFO"))

    @Slot(str)
    def _service_transport_changed(self, mode: str) -> None:
        if mode == "direct":
            from src.shared.tor_runtime import runtime
            try:
                asyncio.get_running_loop().run_in_executor(None, runtime.stop)
            except RuntimeError:
                runtime.stop()

    @Slot(str)
    def _settings_save_failed(self, message: str) -> None:
        self.notifications.publish(message, severity="error", key="settings-save", direct=True)

    def bind_runtime_settings(self) -> None:
        """Use the same runtime wiring for normal startup and diagnostics."""
        app_settings.reloadClients.connect(self.load_clients)
        app_settings.serviceTransportChanged.connect(self._service_transport_changed)
        app_settings.saveFailed.connect(self._settings_save_failed)
        app_settings.debugModeChanged.connect(self.update_logging)
        app_settings.logLevelChanged.connect(self.update_logging)
        app_settings.parallelDownloadsChanged.connect(self.update_parallel_downloads)
        from PySide6.QtNetwork import QNetworkInformation
        if not self._watch_android_network() and QNetworkInformation.loadDefaultBackend():
            info = QNetworkInformation.instance()
            changed = self._android_network_changed if _native_android else self.connectionChanged
            info.transportMediumChanged.connect(changed)
            info.reachabilityChanged.connect(changed)
        # Some systems resume without reporting a transport change.
        import time
        self._last_tick = time.time()
        self._wake_timer = QTimer(self, interval=5000)
        self._wake_timer.timeout.connect(self._check_wake)
        self._wake_timer.start()

    def _check_wake(self):
        import time
        now = time.time()
        if now - self._last_tick > 15:
            self.connectionChanged()
        self._last_tick = now

    def bind_database_bridge(self, bridge: DatabaseBridge) -> None:
        """Connect download history and activity to the desktop database consumer."""
        self.database_bridge = bridge
        bridge.busyChanged.connect(self._update_activity)
        bridge.initializationFailed.connect(self.handle_message)
        self.download_manager.video_added.connect(bridge.on_video_updated)
        self.download_manager.video_updated.connect(bridge.on_video_updated)

    def bind_download_recovery(self) -> None:
        from src.backend.download_recovery import DownloadRecovery
        self._download_recovery = DownloadRecovery(self, Path(TEMP_DIRECTORY) / "download-queue.json")
        self._download_recovery.restore()
        self._restored_count = self._downloads_model.rowCount()

    @Property(int, constant=True)
    def restoredCount(self):
        return self._restored_count

    def _enforce_parallel_access(self) -> None:
        app_settings.set_premium_parallel_available(self.has_premium_access())

    @Slot(int)
    def set_parallel_downloads(self, limit: int) -> None:
        if not self.has_premium_access():
            if limit > 1:
                self.notifications.publish(
                    self.tr("Parallel downloads require an active premium license. Free use allows one download at a time."),
                    self.tr("Premium feature"), "info", key="parallel-license")
            return
        app_settings.parallel_downloads = limit

    @Slot(int)
    def update_parallel_downloads(self, limit: int) -> None:
        limit = download_parallelism(limit, self.has_premium_access())
        if any(not task.done() for task in self._download_tasks.values()):
            self._pending_parallel_limit = limit
            return
        self._pending_parallel_limit = None
        self._download_semaphore = asyncio.Semaphore(limit)

    def _spawn(self, coro, *, name: str, report_errors: bool = True) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        if self._is_shutting_down:
            task.cancel()
        self._background_tasks.add(task)
        task.add_done_callback(lambda done: self._background_task_done(done, report_errors=report_errors))
        self._update_activity()
        return task

    def _background_task_done(self, task: asyncio.Task, *, report_errors: bool = True) -> None:
        self._background_tasks.discard(task)
        # A cancellation before the coroutine starts also needs to reset the dialog.
        if task is self._auto_update_task:
            self.updateFinished.emit()

        if task.cancelled():
            self.logger.debug("Background task cancelled: %s", task.get_name())
        else:
            try:
                task.result()
            except Exception as error:
                self.logger.exception(
                    "Background task failed: %s",
                    task.get_name(),
                )
                if report_errors and not self._is_shutting_down:
                    self._spawn(
                        report_exception(
                            error,
                            operation="run GUI background task",
                            location="Backend._background_task_done",
                            context={"task_name": task.get_name()},
                            enabled=app_settings.enable_logging,
                            include_traceback=app_settings.error_reporting_full_traceback,
                            version=__version__,
                        ),
                        name=f"report-{task.get_name()}", report_errors=False,
                    )

        # Keep the activity indicator steady when a failed task hands off to its report.
        self._update_activity()
        if not self._is_shutting_down and self._client_refresh_pending and not any(
            not pending_task.done() for pending_task in self._background_tasks
        ):
            self.load_clients()

    @Property(bool, notify=privacyCheckChanged)
    def privacyCheckBusy(self):
        return self._privacy_task is not None

    @Property(str, notify=privacyCheckChanged)
    def privacyCheckResult(self):
        return self._privacy_result

    @Slot()
    def cancelPrivacyCheck(self):
        task, self._privacy_task = self._privacy_task, None
        if task is not None:
            task.cancel()
        if task is not None or self._privacy_result:
            self._privacy_result = ""
            self.privacyCheckChanged.emit()

    @Slot()
    def checkPrivacy(self):
        if self._privacy_task or self._is_shutting_down or app_settings.network_choice_pending:
            return
        if self._client_refresh_pending:
            self._privacy_result = self.tr("Finish active work to apply the new connection settings.")
        else:
            self._privacy_result = ""
            self._privacy_task = self._spawn(network.check_privacy(self, app_settings), name="privacy-check")
        self.privacyCheckChanged.emit()

    @Slot(str, QUrl, result=bool)
    def selectProxyCertificate(self, proxy, source):
        return network.select_certificate(self, proxy, source)

    @Slot()
    def closeProxyEditor(self):
        self.cancelProxyWarning()
        self._proxy_candidate = None
        self.cancelProxyTest()

    @Slot()
    def cancelProxyTest(self):
        task, self._proxy_test_task = self._proxy_test_task, None
        if task is not None and not task.done():
            task.cancel()

    def _proxy_ca(self, proxy_url):
        if self._proxy_candidate and self._proxy_candidate[0] == proxy_url:
            return self._proxy_candidate[1]
        return None

    @Slot(str)
    def beginProxyWarning(self, proxy_url):
        self._proxy_consent.begin(proxy_url)

    @Slot(str, result=int)
    def proxyWarningSeconds(self, proxy_url):
        return self._proxy_consent.remaining(proxy_url)

    @Slot()
    def cancelProxyWarning(self):
        self._proxy_consent.reset()

    @Slot(str, bool)
    def testProxy(self, proxy_url: str, verify_ssl: bool) -> None:
        """Test a proxy asynchronously without blocking the QML render thread."""
        self.cancelProxyTest()
        if verify_ssl:
            self.cancelProxyWarning()
        elif not self._proxy_consent.start_retry(proxy_url):
            self.proxyTestFailed.emit(proxy_url, self.tr("Review the certificate warning and wait 30 seconds."))
            return

        self._proxy_test_task = self._spawn(
            network.test_proxy(self, app_settings, proxy_url, verify_ssl),
            name="proxy-connectivity-test",
        )

    @Slot(str, bool)
    def applyProxy(self, proxy_url: str, verify_ssl: bool) -> None:
        return network.apply_proxy(self, app_settings, proxy_url, verify_ssl)

    @Slot(str, str)
    def update_video_quality(self, job_id: str, new_quality: str):
        if not self._downloads_model.set_video_quality(job_id, new_quality):
            self.logger.warning("Rejected unavailable or locked quality: %s", new_quality)
            return

        self.logger.info(f"User changed quality for {job_id} to {new_quality}")

        video = self.download_manager.get_video(job_id)
        if video:
            video.selected_quality = new_quality
            self._preparation.request(job_id, quality_changed=True)
            self.logger.info(f"Updated backend quality for: {job_id} to: {new_quality}")

    @Slot(str)
    def remove_video(self, job_id: str) -> None:
        """Remove a queue entry, cooperatively stopping active work first."""
        job_id = str(job_id)
        task = self._download_tasks.get(job_id)
        if task is not None and not task.done():
            self.stop_download(job_id)
            task.add_done_callback(lambda _: self.remove_video(job_id))
            return
        self._preparation.cancel(job_id)
        self._downloads_model.remove_video(job_id)
        self.download_manager.remove_video(job_id)

    def _init_queue_state(self):
        self._removed_rows = []
        self._undo_timeout = QTimer(self, singleShot=True, interval=15000)
        self._undo_timeout.timeout.connect(self._forget_removed)
        self._result_paths = {}
        self._restored_count = 0
        self._restart_requested = False
        self._startup_settings = self._restart_settings()
        self._title_highlighters = {}

    @Property(bool, notify=queueUndoChanged)
    def canUndoRemoval(self):
        return bool(self._removed_rows)

    def _forget_removed(self):
        self._removed_rows = []
        self.queueUndoChanged.emit()

    @Slot(str)
    def remove_prepared(self, job_id):
        """Keep active transfers intact, including jobs waiting for a slot."""
        rows = self._downloads_model.take_prepared(job_id, self._download_tasks)
        if not rows:
            return
        self._removed_rows = rows
        for _, row in rows:
            self._preparation.cancel(row["jobId"])
            row["loading"] = False
            self.download_manager.remove_video(row["jobId"])
        self._undo_timeout.start()
        self.queueUndoChanged.emit()

    @Slot()
    def undo_removal(self):
        rows = [(i, row) for i, row in self._removed_rows
                if not self._downloads_model.get_video(row["jobId"])]
        self._undo_timeout.stop()
        self._forget_removed()
        for _, row in rows:
            self.download_manager.restore_video(row["_video"])
        self._downloads_model.restore_rows(rows)

    @Slot()
    def clear_download_list(self) -> None:
        if self._is_shutting_down:
            return
        if any(not task.done() for task in self._download_tasks.values()):
            self.notifications.request_decision(
                "clear-download-list", self.tr("Stop downloads and clear the list?"),
                self.tr("Running and queued downloads will stop, and all video rows will be removed. Completed files and download history will be kept."))
            return
        self._clear_download_list()

    def _clear_download_list(self) -> None:
        if self.busy:
            self.cancel_fetching()
        active = {job for job, task in self._download_tasks.items() if not task.done()}
        for job in self._downloads_model.remove_inactive(active):
            self._preparation.cancel(job)
            self.download_manager.remove_video(job)
        for job in active:
            self.remove_video(job)  # Stop each writer before detaching its row.

    @Slot(str, bool)
    def set_video_selected(self, job_id: str, selected: bool) -> None:
        if not self._downloads_model.set_selected(job_id, selected):
            return
        if selected:
            self._preparation.request(job_id)
        else:
            self._preparation.deselect(job_id)

    @Slot(str)
    def prepare_quality(self, job_id: str) -> None:
        self._preparation.request(job_id)

    @Slot(bool)
    def select_all_videos(self, selected: bool) -> None:
        if not selected:
            for job in self._downloads_model.selected_job_ids():
                self._preparation.deselect(job)
        self._downloads_model.set_all_selected(selected)
        if selected:
            # Only prepare the front of a bulk selection. Other rows resolve as
            # their transfer slots open, so their playback URLs stay fresh.
            for job in self._downloads_model.selected_job_ids()[:self._preparation.limit]:
                self._preparation.request(job)

    @Slot(bool)
    def download_selected_videos(self, cleanup_on_stop: bool = False) -> None:
        for job_id in self._downloads_model.selected_job_ids():
            self.download_video(job_id, cleanup_on_stop)

    @Slot(str, bool)
    def download_video(self, job_id: str, cleanup_on_stop: bool = False) -> None:
        from src.shared.public_media import RESTRICTED_MESSAGE

        if self._is_shutting_down:
            return
        if getattr(self, "_cleanup_busy", False):
            self.notifications.publish(self.tr("Cleanup in progress…"), key="cleanup")
            return
        if getattr(self, "creator_bridge", None) is not None and self.creator_bridge.transferBusy:
            self.notifications.publish(self.tr("Wait for the library storage operation to finish before downloading."))
            return
        if is_android and not app_settings.android_output_folder:
            settings_label = QCoreApplication.translate("AndroidMain", "Settings")
            downloads_label = QCoreApplication.translate("AndroidSettingsPage", "Downloads")
            self.notifications.publish(
                #: The placeholders are the Android Settings and Downloads menu labels.
                self.tr(
                    "Choose an output folder in %(settings)s → %(downloads)s before downloading. "
                    "Android's private app directory cannot be opened by normal file managers or video players."
                ) % {"settings": settings_label, "downloads": downloads_label},
                self.tr("Output folder required"), "warning", key="output-folder", direct=True)
            return
        job_id = str(job_id)
        existing_task = self._download_tasks.get(job_id)
        if existing_task is not None and not existing_task.done():
            return

        video = self._downloads_model.get_video(job_id)
        if video is None:
            self.logger.warning("Cannot download unknown video: %s", job_id)
            return
        if getattr(video, "provider_restricted", False):
            self.showMessage.emit(RESTRICTED_MESSAGE)
            return
        if bulk_video_requires_premium(video) and not self.has_premium_access():
            self.notifications.publish(
                self.tr("Downloading beyond the first %s videos of a public model, channel or playlist requires an active premium license.")
                % FREE_COLLECTION_PREVIEW,
                self.tr("Bulk downloading"), "info", key="bulk-preview")
            return
        allowed_quality = allowed_download_quality(video, self.has_premium_access())
        if not allowed_quality and getattr(video, "is_from_account", False) and not video.qualities:
            allowed_quality = str(video.selected_quality or "best")
        # Restored rows have no native source. Only fresh metadata can establish
        # whether an unlabelled stream is usable under the current entitlement.
        needs_lookup = video.source_video is None and not video.qualities
        if not allowed_quality and not video.pending_template and not needs_lookup:
            self.logger.warning("No permitted quality is available for this download")
            if isinstance(video.source_video, clients.pt_Image):
                self.showMessage.emit(self.tr("PornTrex only offers the original image. This resolution requires Premium."))
            else:
                self.showMessage.emit(self.tr("No permitted quality is available for this video."))
            return
        if allowed_quality and allowed_quality != str(video.selected_quality or ""):
            video.selected_quality = allowed_quality
            self._downloads_model.set_video_quality(job_id, allowed_quality, explicit=False)

        is_resume = self._downloads_model.get_status(job_id) in {"cancelled", "failed"}
        stop_event = DownloadStopEvent()
        self._download_stop_events[job_id] = stop_event
        self._downloads_model.set_error(job_id, "")
        self._downloads_model.set_status(job_id, "queued")
        if not is_resume:
            self._downloads_model.update_progress(job_id, 0)

        task = self._spawn(
            self._run_transfer(job_id, video, stop_event, cleanup_on_stop, is_resume),
            name=f"video-download-{job_id}",
        )
        self._download_tasks[job_id] = task
        if _native_android and len(self._download_tasks) == 1:
            set_downloads_active(True)
        task.add_done_callback(
            lambda completed_task, current_job_id=job_id: self._download_task_finished(
                current_job_id, completed_task
            )
        )

    @Slot(str, bool)
    def resume_download(self, job_id: str, cleanup_on_stop: bool = False) -> None:
        """Retry a row using its existing output and HLS resume state."""
        self.download_video(job_id, cleanup_on_stop)

    def _download_task_finished(self, job_id: str, task: asyncio.Task[object]) -> None:
        if self._download_tasks.get(job_id) is task:
            # A queued task can be cancelled before its coroutine first runs.
            # In that case _download_video cannot publish its final status.
            if task.cancelled() and self._downloads_model.get_status(job_id) in {"queued", "stopping"}:
                self._downloads_model.set_status(job_id, "cancelled")
                self.download_manager.update_status(job_id, "cancelled")
            self._download_tasks.pop(job_id, None)
            self._download_stop_events.pop(job_id, None)
            if _native_android and not self._download_tasks:
                set_downloads_active(False)
            pending_limit = getattr(self, "_pending_parallel_limit", None)
            if pending_limit is not None and not self._download_tasks:
                self.update_parallel_downloads(pending_limit)

    @Slot(str)
    def stop_download(self, job_id: str) -> None:
        job_id = str(job_id)
        self._route_restarts.discard(job_id)
        stop_event = self._download_stop_events.get(job_id)
        if stop_event is None:
            return
        status = self._downloads_model.get_status(job_id)
        # A failed task can still be reporting its error when a late Stop arrives.
        if not status or not self._downloads_model.is_active(status) or status in {"finishing", "stopping"}:
            return
        was_queued = status == "queued"
        stop_event.set()
        self._downloads_model.set_status(job_id, "stopping")
        if was_queued:
            # No writer has started. Cancel the semaphore wait immediately;
            # active downloads still use the cooperative stop event above.
            task = self._download_tasks.get(job_id)
            if task is not None and not task.done():
                task.cancel()

    async def _run_transfer(self, job, video, stop, cleanup, resuming):
        protection = ProtectedTransfer(stop)
        try:
            while not self._is_shutting_down:
                stop.protection = protection
                blocked = False
                if app_settings.require_protected_connection and app_settings.service_transport != "tor_all":
                    try:
                        Connection.from_settings(app_settings)
                    except SNILeak:
                        blocked = True
                if not blocked:
                    with protection.attempt():
                        await self._download_video(job, video, stop, cleanup, resuming=resuming)
                    if self._downloads_model.get_status(job) is None:
                        return
                if job not in self._route_restarts:
                    if not blocked and self._downloads_model.get_status(job) != "waiting":
                        return
                    self._downloads_model.set_status(job, "waiting")
                    self.download_manager.update_status(job, "waiting")
                    if await protection.retry():
                        resuming = not blocked or resuming
                        continue
                if job not in self._route_restarts:
                    break
                self._route_restarts.discard(job)
                stop = DownloadStopEvent()
                self._download_stop_events[job] = stop
                protection = ProtectedTransfer(stop)
                # Re-resolve public metadata and signed URLs on the new route.
                resuming = True
                self._downloads_model.set_status(job, "queued")
            self._downloads_model.set_status(job, "cancelled")
            self.download_manager.update_status(job, "cancelled")
        finally:
            self._route_restarts.discard(job)

    async def _download_video(
        self,
        job_id: str,
        video: VideoObject,
        stop_event: asyncio.Event,
        cleanup_on_stop: bool,
        *,
        resuming: bool = False,
    ) -> None:
        executor = DownloadExecutor(
            backend=self, settings=app_settings, state_path=Path(TEMP_DIRECTORY_STATES) / job_id,
            segment_dir=Path(TEMP_DIRECTORY_SEGMENTS) / job_id, mobile=is_mobile,
            can_remux=not FORCE_DISABLE_AV, report_error=report_exception,
        )
        await executor.run(job_id, video, stop_event, cleanup_on_stop, resuming=resuming)

    @Property(QObject, notify=downloadsChanged)
    def downloads(self):
        return self._downloads_model

    @Property(QObject, constant=True)
    def sessionDownloads(self):
        return self._downloads_model.session_history

    @Slot(object)
    def video_added_signal(self, video):
        quality = str(app_settings.mappings_quality.get(app_settings.quality))
        self._downloads_model.add_video(video=video, preferred_quality=quality)
        self._prepared_items += 1
        self.preparationStatusChanged.emit()

    def on_download_progress(self, video_id: str, percentage: int):
        self._downloads_model.update_progress(video_id, percentage)

    def _start_video_fetch(self, coroutine, *, name: str) -> asyncio.Task | None:
        if self.busy or self._is_shutting_down:
            coroutine.close()
            return None
        self._fetch_stop.clear()
        self._prepared_items = 0
        self._preparation_had_errors = False
        self.preparationStatusChanged.emit()
        self._video_fetch_task = self._spawn(coroutine, name=name)
        self._video_fetch_task.add_done_callback(self._video_fetch_finished)
        self.busyChanged.emit()
        return self._video_fetch_task

    def _video_fetch_finished(self, task: asyncio.Task) -> None:
        if self._video_fetch_task is task:
            self._video_fetch_task = None
            self.busyChanged.emit()
            direct = task.get_name() in {"single-video-processing", "model-video-processing", "playlist-video-processing"}
            stopped = self._fetch_stop.is_set() or task.cancelled()
            failed = self._preparation_had_errors or (not stopped and task.exception() is not None)
            if direct and not self._is_shutting_down:
                outcome = ("stopped" if stopped else "added" if self._prepared_items else
                           "failed" if failed else "empty")
                self.lookupFinished.emit(outcome)
            if not self._is_shutting_down and not failed and not task.get_name().startswith("browse-account-"):
                message = (self.tr("Loading stopped. Items added: %s") if self._fetch_stop.is_set()
                           else self.tr("Loading finished. Items added: %s")) % self._prepared_items
                self.notifications.publish(message, self.tr("Download list"), "info", key="preparation",
                                           quiet=self._preparation_had_errors)
        if self._account_fetch_task is task:
            source = self._active_account_source
            self._active_account_source = None
            if source and task.cancelled() and source[0] in self._account_jobs:
                self._account_jobs[source[0]][source[1]] = {"phase": "cancelled", "count": self._prepared_items}
            self._account_fetch_in_progress = False
            self.accountFetchStateChanged.emit()

    def _start_filtered_fetch(self, operation, url: str, custom_options: str, values: dict, name: str) -> bool:
        from src.shared.download_options import title_template
        error_field = "filters"
        try:
            filters = VideoFilters(**values)
            filters.validate()
            error_field = "template"
            title_template(custom_options)
        except (ValueError, TypeError) as error:
            self._input_errors[error_field] = str(error)
            self.inputErrorsChanged.emit()
            self.showMessage.emit(str(error))
            return False
        field = "video" if name.startswith("single") else "model" if name.startswith("model") else "playlist"
        try:
            container_kind = {"model": ContentKind.PROFILE, "playlist": ContentKind.COLLECTION}.get(field)
            route = route_url(url, container_kind=container_kind)
            allowed = {"video": {ContentKind.VIDEO, ContentKind.GALLERY}, "model": {ContentKind.PROFILE},
                       "playlist": {ContentKind.COLLECTION}}
            if route.kind not in allowed[field]:
                raise ValueError("Wrong content type")
        except ValueError:
            message = {"video": self.tr("Enter a supported video, channel or playlist link."),
                       "model": self.tr("Enter a supported profile or channel URL."),
                       "playlist": self.tr("Enter a supported public playlist or collection URL.")}[field]
            self._input_errors[field] = message
            self.inputErrorsChanged.emit()
            self.showMessage.emit(message)
            return False
        self._input_errors.clear()
        self.inputErrorsChanged.emit()
        return self._start_video_fetch(operation(url, custom_options, filters), name=name) is not None

    @Property(bool, notify=libraryExportChanged)
    def libraryExportBusy(self):
        return self._library_task is not None and not self._library_task.done()

    @Slot()
    def clear_library_preview(self):
        self._library_selection = None
        self.libraryPreviewReady.emit("")

    @Slot(str, result=bool)
    def save_jellyfin_api_key(self, token):
        if is_mobile:
            return False
        return library.save_key(self, token)

    @Slot(str, str)
    def preview_library_export(self, filename, source_url):
        if is_mobile:
            return
        return library.preview(self, app_settings, filename, source_url)

    @Slot()
    def export_library_metadata(self):
        if is_mobile:
            return
        return library.export_selection(self, app_settings)

    @Slot()
    def retry_library_exports(self):
        if is_mobile:
            return
        return library.retry_failed(self, app_settings)

    @Slot(str, result=str)
    def link_kind(self, url):
        try:
            kind = route_url(url.strip()).kind
        except ValueError:
            return ""
        return {ContentKind.PROFILE: "model", ContentKind.COLLECTION: "playlist"}.get(kind, "video")

    @Slot(str, str, dict, result=bool)
    def process_single_url(self, url: str, custom_options: str, filters: dict):
        """
        This function processes either a single Video or a Short depending on the platform.
        """
        return self._start_filtered_fetch(self._process_single_url, url, custom_options, filters, "single-video-processing")

    async def _process_single_url(self, url: str, custom_options: str, filters: VideoFilters):
        self.logger.info("Preparing a video for download")

        async def single_url_stream():
            yield url

        await self.process_videos(iterator=single_url_stream(), custom_options=custom_options, filters=filters, direct=True)

    async def process_videos(self, iterator: AsyncIterator, custom_options: str, filters: VideoFilters,
                             origin_iterator_url: str | None = None,
                             origin_iterator_name: str | None = None, *, listing_provider: str | None = None,
                             direct: bool = False, propagate_stream_errors: bool = False):
        """Stream rows in provider order, deferring player requests for public cards."""
        process_videos = ProcessVideos(iterator=iterator, custom_path_options=custom_options,
                                       video_filters=filters, download_manager=self.download_manager, direct=direct,
                                       stop_flag=self._fetch_stop, origin_iterator_url=origin_iterator_url,
                                       origin_iterator_name=origin_iterator_name, listing_provider=listing_provider,
                                       prepare_url=self._preparation.single if direct and not filters.needs_metadata else None)
        def preparation_error(message):
            self._preparation_had_errors = True
            self.notifications.publish(message, self.tr("Lookup failed"), "error",
                                       key="lookup-failed", quiet=app_settings.supress_errors)
        process_videos.error_signal.connect(preparation_error)
        await process_videos.start_processing(propagate_stream_errors=propagate_stream_errors)

        self.logger.info("Finished preparing videos for the download list")

    @Slot(str, str, dict, result=bool)
    def process_model_url(self, url: str, custom_options: str, filters: dict):
        """
        This function loads all the videos of a model, channel, creator or user object and loads them into the
        ListView to allow the user to individually select the videos for download
        """
        return self._start_filtered_fetch(self._process_model_url, url, custom_options, filters, "model-video-processing")

    async def _process_model_url(self, url: str, custom_options: str, filters: VideoFilters,
                                 *, pages: int = 30, iterator_config: IteratorConfig | None = None,
                                 resolved_profile=None):
        try:
            route = route_url(url, container_kind=ContentKind.PROFILE)
            if route.kind != ContentKind.PROFILE:
                raise ValueError("Please enter a supported profile or channel URL.")
            listing = resolved_profile is None and iterator_config is None and not filters.needs_metadata
            options = make_iterator_config(load_specific_sources=()) if listing else iterator_config
            target = resolved_profile
            if target is None:
                target = await resolve_container(clients.client_for(route.provider), route, pages=pages,
                                                 iterator_config=options, listing_only=listing)
            if options is None and route.provider == "eporner":
                sources = ("html",) if app_settings.strict_enforcement else ("api", "html")
                options = IteratorConfig(load_specific_sources=sources)
            mode = {0: "both", 1: "uploads", 2: "videos"}.get(app_settings.model_videos, "videos")
            videos = container_stream(target, pages=pages, provider=route.provider,
                                      profile_mode=route.profile_mode or mode, iterator_config=options)
        except ValueError as error:
            self._preparation_had_errors = True
            self.notifications.publish(str(error), self.tr("Lookup failed"), "error", key="lookup-failed")
            return
        premium = self.has_premium_access()
        if not premium:
            self.notifications.collection_preview()
        await self.process_videos(
            iterator=public_collection_items(videos, premium), custom_options=custom_options, filters=filters,
            origin_iterator_url=url,
            origin_iterator_name=self._iterator_display_name(target, url, "model / channel"),
            listing_provider=route.provider if listing else None,
            propagate_stream_errors=iterator_config is not None,  # Diagnostics inspect the original feed error.
        )

    @Slot(str, str, dict, result=bool)
    def process_playlist_url(self, url: str, custom_options: str, filters: dict):
        return self._start_filtered_fetch(self._process_playlist_url, url, custom_options, filters, "playlist-video-processing")

    async def _process_playlist_url(self, url: str, custom_options: str, filters: VideoFilters):
        try:
            route = route_url(url, container_kind=ContentKind.COLLECTION)
            if route.kind != ContentKind.COLLECTION:
                raise ValueError("Please enter a supported public playlist or collection URL.")
            options = None if filters.needs_metadata else make_iterator_config(load_specific_sources=())
            target = await resolve_container(clients.client_for(route.provider), route, pages=30,
                                             iterator_config=options, listing_only=options is not None)
            videos = container_stream(target, pages=30, provider=route.provider, iterator_config=options)
        except ValueError as error:
            self._preparation_had_errors = True
            self.notifications.publish(str(error), self.tr("Lookup failed"), "error", key="lookup-failed")
            return
        premium = self.has_premium_access()
        if not premium:
            self.notifications.collection_preview()
        await self.process_videos(
            iterator=public_collection_items(videos, premium), custom_options=custom_options, filters=filters,
            origin_iterator_url=url,
            origin_iterator_name=self._iterator_display_name(target, url, "playlist / collection"),
            listing_provider=route.provider if options is not None else None,
        )

    @Slot(str, str, str)
    def fetch_account_videos(
        self,
        provider: str,
        collection: str,
        playlist_url: str = "",
    ) -> None:
        return accounts.fetch_account_videos(self, provider, collection, playlist_url)

    async def _run_fetch_account_videos(self, provider, collection, playlist_url=""):
        return await accounts.run_fetch_account_videos(self, provider, collection, playlist_url)

    def _begin_account_operation(self, key, phase, run):
        return accounts.begin_account_operation(self, key, phase, run)

    @Slot(str, str, str, bool)
    def login_account(self, provider, identity, secret, from_cookies=False):
        key = account_provider_key(provider)
        if self._saved_methods.get(key):
            return
        self._begin_account_operation(key, "authenticating", lambda generation, previous:
            accounts.authenticate(self, key, identity, secret, from_cookies, generation, previous))

    @Slot(str, str, str, bool)
    def login_temporary_account(self, key, identity, secret, from_cookies):
        if not self._saved_methods.get(key) or self._connection(key)["phase"] != "locked":
            return
        self._begin_account_operation(key, "authenticating", lambda generation, previous:
            accounts.authenticate(self, key, identity, secret, from_cookies, generation, previous))

    @Slot(str, str, str)
    def save_account_session(self, key, method, secret):
        if is_ios and method == "biometric":
            self._refresh_ios_biometrics()
            if self._vault is not None and method not in self._vault.methods and key in ACCOUNT_PROVIDERS:
                self._account_states[key] = dict(self._connection(key), error="biometric_unavailable")
                self.accountStateChanged.emit()
                return
        if (self._vault is not None and key in ACCOUNT_PROVIDERS and self._connection(key)["phase"] == "connected"
                and not self._saved_methods.get(key) and method in self._vault.methods):
            self._begin_account_operation(key, "saving", lambda generation, previous:
                accounts.save_account_session(self, key, method, secret, generation, previous))

    @Slot(str, str)
    def unlock_account_session(self, key, secret):
        method = self._saved_methods.get(key)
        if (self._vault is not None and key in ACCOUNT_PROVIDERS
                and (method in self._vault.methods or (is_ios and method == "biometric"))
                and self._connection(key)["phase"] == "locked"):
            self._begin_account_operation(key, "unlocking", lambda generation, previous:
                accounts.unlock_account_session(self, key, secret, generation))

    @Slot(str)
    def lock_account_session(self, key):
        if (self._saved_methods.get(key) and self._connection(key)["phase"] not in ("locked", "removing")
                and not self._is_shutting_down):
            self._drop_account_client(key)

    def lock_saved_accounts_on_suspend(self, state):
        if is_ios and state == Qt.ApplicationState.ApplicationActive:
            self._refresh_ios_biometrics()
        if state == Qt.ApplicationState.ApplicationActive and getattr(self, "_network_suspended", False):
            self._network_suspended = False
            self.connectionChanged()
        if state == Qt.ApplicationState.ApplicationSuspended:
            self._network_suspended = True
            for key, method in self._saved_methods.items():
                if method:
                    self.lock_account_session(key)

    @Slot(str)
    def verify_account(self, key):
        if key in ACCOUNT_PROVIDERS and self._connection(key)["configured"] and self._connection(key)["phase"] != "locked":
            self._begin_account_operation(key, "checking", lambda generation, previous:
                accounts.verify_connection(self, key, generation, previous))

    @Slot(str)
    def cancel_account_operation(self, key):
        return accounts.cancel_account_operation(self, key)

    @Slot(str)
    def disconnect_account(self, key):
        return accounts.disconnect_account(self, key)

    def _drop_account_client(self, key):
        return accounts.drop_account_client(self, key)

    @staticmethod
    def _iterator_display_name(iterator_object, url: str, source_kind: str) -> str:
        """Prefer an API-provided iterator name and never expose its URL in the UI."""
        from src.shared.public_media import listed_value
        if iterator_object is not None:
            for attribute in ("name", "title", "display_name", "username"):
                value = listed_value(iterator_object, attribute)
                if value and not callable(value):
                    return str(value)

        platform_names = {
            "porn.com": "Porn.com",
            "pornhub": "Pornhub",
            "eporner": "Eporner",
            "xnxx": "XNXX",
            "xvideos": "XVideos",
            "youporn": "YouPorn",
            "spankbang": "SpankBang",
            "xhamster": "xHamster",
            "porntrex": "PornTrex",
            "porndoe": "Porndoe",
            "pornhat": "Pornhat",
            "redgifs": "RedGIFs",
            "bellesa": "Bellesa",
            "youjizz": "YouJizz",
        }
        normalized_url = url.lower()
        platform = next((name for key, name in platform_names.items() if key in normalized_url), "Unknown")
        return f"{platform} {source_kind}"

    @Property(bool, notify=shutdownStarted)
    def shuttingDown(self) -> bool:
        return self._is_shutting_down

    @Slot()
    def initiate_shutdown(self):
        """Called by QML when the user clicks the close button."""
        if self._is_shutting_down:
            return

        self._is_shutting_down = True
        self.shutdownStarted.emit()
        self.notifications.begin_shutdown()
        self._update_activity()
        self.logger.info("Application closing. Initiating async teardown...")
        self._schedule_shutdown()

    def _schedule_shutdown(self) -> None:
        if self._shutdown_task is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # The first window can be closed before QtAsyncio takes over.
            # The launcher's start_configured_services call resumes teardown.
            return
        self._shutdown_task = loop.create_task(
            self._teardown_routine(),
            name="application-teardown",
        )

    async def _teardown_routine(self):
        """Stop writers, persist recovery/history, then close their transports."""
        from src.backend.application_shutdown import shutdown_services

        try:
            await shutdown_services(self, app_settings)
        finally:
            self.logger.info("Application teardown finished. Exiting...")
            self.shutdown_complete.emit()
            asyncio.get_running_loop().stop()

    @staticmethod
    def ensure_temp():
        os.makedirs(TEMP_DIRECTORY, exist_ok=True)
        os.makedirs(TEMP_DIRECTORY_STATES, exist_ok=True)
        os.makedirs(TEMP_DIRECTORY_SEGMENTS, exist_ok=True)


if __name__ == "__main__":
    main()
