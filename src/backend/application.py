from contextlib import AsyncExitStack, aclosing
from logging import FileHandler
import os
import sys
import shutil
import tempfile
from threading import Event
import traceback
from pathlib import Path
import multiprocessing as mp

from PySide6.QtCore import QCoreApplication, QResource, qVersion
_native_android = (
    sys.platform == "android" or hasattr(sys, "getandroidapilevel")
    or "ANDROID_ARGUMENT" in os.environ or "ANDROID_BOOTSTRAP" in os.environ
)
_rcc_candidate = Path(__file__).resolve().parents[1] / "frontend" / "resources.rcc"
_packaged_resources = (
    "__compiled__" in globals() or getattr(sys, "frozen", False)
    or _native_android or sys.platform == "ios"
)
if not _packaged_resources:
    # Release builds leave ahead-of-time .qmlc files next to the source. Qt can
    # load these even after the .qml changes. Set this before creating any engine.
    os.environ.setdefault("QML_DISABLE_DISK_CACHE", "1")
if not (_packaged_resources and _rcc_candidate.is_file()
        and QResource.registerResource(str(_rcc_candidate))):
    import src.frontend.UI.resources  # noqa: F401 - registers the tracked Qt resources
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from src.backend.android_storage import (
    SHARED_DOWNLOADS, copy_download_file, folder_destination, save_shared_download, shared_downloads_available,
)
from src.backend.theme_manager import ThemeManager
from src.backend.app_icon import application_icon
from src.backend.splashscreen import SplashController
from src.backend.qt_logging import install_wayland_message_filter


# --- MULTIPROCESSING SAFE SPLASH SCREEN ---
# We check if this is the main process. If so, we initialize the GUI.
# If it's a child process, we skip GUI initialization and set them to None.
is_android = _native_android or "--android" in sys.argv
is_ios = sys.platform == "ios"
is_mobile = is_android or is_ios
is_main_process = mp.current_process().name == 'MainProcess' and "unittest" not in sys.modules and not os.environ.get("PORN_FETCH_TEST_ENV")

app = None
engine = None
splash = None

if is_main_process:
    install_wayland_message_filter()
    if sys.platform == "linux" and not _native_android and qVersion() == "6.12.0":
        # Qt Wayland can dereference a null wl_surface in its native swipe-begin
        # callback during the splash handoff. Our navigation uses wheel/touch
        # events. Qt reads this list when the first application is constructed.
        disabled = os.environ.get("QT_WAYLAND_DISABLED_INTERFACES", "")
        if "zwp_pointer_gestures_v1" not in disabled.split(","):
            os.environ["QT_WAYLAND_DISABLED_INTERFACES"] = (
                f"{disabled},zwp_pointer_gestures_v1" if disabled else "zwp_pointer_gestures_v1"
            )
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            ctypes.c_wchar_p("fi.echteralsfake.pornfetch")
        )
    if is_mobile:
        app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    else:
        from PySide6.QtWidgets import QApplication
        app = QGuiApplication.instance() or QApplication(sys.argv)
    app.setWindowIcon(application_icon())
    if sys.platform == "linux" and not is_mobile:
        app.setDesktopFileName("pornfetch")
    engine = QQmlApplicationEngine()
    from src.backend.config import app_settings
    from src.backend.ui_translation import UiTranslation
    engine.ui_translation = UiTranslation(app_settings, engine)
    engine.rootContext().setContextProperty("uiTranslation", engine.ui_translation)
    if not is_mobile:
        splash_qml_path = Path(__file__).resolve().parents[1] / "frontend" / "UI" / "SplashScreen.qml"
        splash = SplashController(engine, str(splash_qml_path))
        splash.splash_window.show()
        app.processEvents()

def update_splash(msg: str):
    """Safely updates the splash screen only if we are in the main GUI process."""
    if is_main_process and splash and app:
        splash.showMessage(msg)
        app.processEvents()


def style_app():
    core_style = app_settings.core_style
    is_dark = app_settings.dark_mode
    accent_color = app_settings.accent_color
    os.environ["QT_QUICK_CONTROLS_STYLE"] = core_style

    if sys.platform == "linux":
        os.environ["QT_QPA_PLATFORMTHEME"] = "xdgdesktopportal"

    if core_style == "Material":  # Material UI is modern and looks great
        os.environ["QT_QUICK_CONTROLS_MATERIAL_THEME"] = "Dark" if is_dark else "Light"
        os.environ["QT_QUICK_CONTROLS_MATERIAL_ACCENT"] = accent_color
        os.environ["QT_QUICK_CONTROLS_MATERIAL_PRIMARY"] = accent_color

    elif core_style == "Universal":  # Universal is just bad and shit, don't use it lmao
        os.environ["QT_QUICK_CONTROLS_UNIVERSAL_THEME"] = "Dark" if is_dark else "Light"
        os.environ["QT_QUICK_CONTROLS_UNIVERSAL_ACCENT"] = accent_color

def disable_nuitka_splash():
    # Turn off Nuitka's own Splash Screen (only relevant for onefile mode in binaries
    # Turn off Nuitka's native splash screen if it exists

    if "NUITKA_ONEFILE_PARENT" in os.environ:
        splash_filename = os.path.join(
            tempfile.gettempdir(),
            f"onefile_{int(os.environ['NUITKA_ONEFILE_PARENT'])}_splash_feedback.tmp"
        )
        if os.path.exists(splash_filename):
            os.unlink(splash_filename)


update_splash(QCoreApplication.translate("SplashScreen", "Importing (General)."))
import asyncio
import argparse
try:
    from rich_argparse import RichHelpFormatter
except ImportError:
    RichHelpFormatter = argparse.HelpFormatter  # type: ignore[assignment, misc]
from typing import AsyncIterator
from base_api.modules.config import IteratorConfig
from base_api import DownloadConfigHLS, DownloadConfigRAW, LoginFailed
from base_api.modules.errors import DownloadCancelled
from src.shared.logging_setup import configure_app_logging
from src.shared.remux import RemuxProgress
from src.shared.transfer_activity import Activity, observe
from src.shared.media_routing import checkpoint_scope
from src.shared.network_policy import Connection
from src.shared.route_guard import ProtectedTransfer
from src.shared.errors import SNILeak
from importlib.metadata import metadata, packages_distributions, version

update_splash(QCoreApplication.translate("SplashScreen", "Importing (Qt)"))
import PySide6.QtAsyncio as QtAsyncio # Needed because porn fetch's network backend is now async since v3.9
from PySide6.QtCore import (QUrl, Signal, Slot, Property, QLocale, QStandardPaths, QObject, Qt,
                            QTimer, QFile, QIODevice)

update_splash(QCoreApplication.translate("SplashScreen", "Importing (Backend)"))
from src.backend import clients # Singleton instance for the client objects (really important)
import src.backend.config as config
from src.backend.license_bridge import LicenseBridge, load_production_config
from src.licensing.service import create_license_service
from src.shared.paths import shared_data_dir
from src.shared.session_vault import SessionVault
from src.backend import account_session_vault
from src.shared.release import GITHUB_RELEASES_URL
from src.backend.config import (__version__, IS_SOURCE_RUN, TEMP_DIRECTORY,
                                TEMP_DIRECTORY_STATES, TEMP_DIRECTORY_SEGMENTS, app_settings)
from src.backend.shared_gui import ui_popup, set_notice_handler, Signals as Signals
from src.backend.notifications import NotificationCenter
from src.backend.helper_functions import safe_rmtree
from src.shared.error_reporting import ERROR_REPORT_DISCLOSURE, ERROR_REPORT_EXAMPLE, report_exception
from src.shared.metadata import write_tags
from src.shared.provider_routing import ContentKind, container_stream, resolve_container, route_url
from src.shared.provider_accounts import AccountSessionError, SessionExpired, SessionUnconfirmed, verify_account_session, account_list_name, account_lists
from src.backend.login_manager import (
    ACCOUNT_LOGIN_ADAPTERS,
    get_account_video_iterator,
    provider_is_logged_in,
)
from eporner_api.modules.errors import SignInRequired as EPornerSignInRequired
from xnxx_api import BrowserListUnavailable
from youjizz_api import HistoryUnavailable
from pornhub_api.modules.errors import LoginFailed as phLoginFailed
from xhamster_api.modules.errors import LoginFailed as xhLoginFailed
from src.backend.update_service import AutoUpdater, CheckUpdates, find_maintenance_tool, launch_maintenance_tool
from src.shared.tor_transport import configure as configure_tor_transport
from src.shared.tor_runtime import TorUnavailable
from src.shared.service_transport import TorServiceFailure
from src.shared.errors import CookiesNotFound, LoginError
from src.backend.download_manager import (
    DownloadManager,
    DownloadListModel,
    VideoFilters,
    VideoObject,
    quality_requires_premium,
    select_allowed_quality,
)
from src.shared.access import bulk_video_requires_premium, download_parallelism, public_collection_items
from src.shared.account_capabilities import ACCOUNT_PROVIDERS, COOKIE_ACCOUNT_PROVIDERS, account_provider_key
from src.backend.video_processor import ProcessVideos
from src.database.bridge import DatabaseBridge
from src.backend.proxy_tester import test_proxy as run_proxy_test, validate_proxy_url
from curl_cffi.requests.exceptions import SSLError

update_splash(QCoreApplication.translate("SplashScreen", "Importing (Frontend)."))
from src.shared.ffmpeg import has_ffmpeg

FORCE_DISABLE_AV = not has_ffmpeg()


stop_flag = asyncio.Event()
configure_tor_transport(app_settings)
log_level = app_settings.log_level_map.get(app_settings.log_level)


class DownloadStopEvent(asyncio.Event):
    """An asyncio stop flag whose identity survives API config copies."""
    def __deepcopy__(self, memo: dict[int, object]) -> "DownloadStopEvent":
        memo[id(self)] = self
        return self


class OutputFolderError(OSError):
    """A completed private file could not be copied to the configured folder."""


def custom_unraisable_hook(unraisable):
  # Check if the error originates from the cffi callback or your specific issue
  if unraisable.exc_type is NotImplementedError:
    print(f"Caught target exception: {unraisable.exc_value}")
    ui_popup("""
CRITICAL ERROR!

I tried doing an asynchronous operation with curl-cffi, however, Qt Asyncio raised
an issue. 

You have probably not executed the patch script in scripts/patch_qtasyncio.py
and applied it to your virtual environment.

You need to run this script, otherwise this application will NOT work!""", severity="error", key="network-runtime")

class Backend(QObject):
    showMessage = Signal(str)
    loginStateChanged = Signal()
    accountStateChanged = Signal()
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
    updateCheckStarted = Signal()
    proxyTestSucceeded = Signal(str, "QVariantMap")
    proxyTestFailed = Signal(str, str)
    proxySslError = Signal(str, str)
    proxyApplied = Signal(bool)
    privacyCheckChanged = Signal()
    shutdown_complete = Signal()
    libraryExportChanged = Signal()
    libraryPreviewReady = Signal(str)
    libraryExportFinished = Signal(str)

    def __init__(self, parent: QObject | None = None, *, mobile_layout: bool = False):
        super().__init__(parent)
        self._background_tasks: set[asyncio.Task[object]] = set()
        self._library_task = None
        self._library_selection = None
        self._library_pending = {}
        self._activity_active = False
        self._init_account_operations()
        self._account_fetch_task: asyncio.Task[object] | None = None
        self._account_fetch_in_progress = False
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
        self.logger = configure_app_logging(logger_name="Porn Fetch - [Backend]", level=log_level, log_file="PornFetch.log")
        self._downloads_model = DownloadListModel(self, premium_access=self.has_premium_access)
        self.download_manager = DownloadManager()
        self.download_manager.video_added.connect(self.video_added_signal)
        self.auto_updater = AutoUpdater(self, request_shutdown=self.initiate_shutdown)
        self.auto_updater.updateProgress.connect(self.updateProgress)
        self.auto_updater.statusReport.connect(self.updateStatus)
        self.auto_updater.finished.connect(self.updateFinished)
        self.notifications = NotificationCenter(app_settings, self)
        set_notice_handler(self.notifications.publish)
        self._init_decisions()
        self.auto_updater.outcome.connect(
            lambda severity, message: self.notifications.publish(message, self.tr("App updates"), severity,
                                                                  key="update-install"))
        self.showMessage.connect(self.handle_message)
        app_settings.restartRequired.connect(self.setting_requires_restart)
        self.creator_bridge = None
        self.database_bridge: DatabaseBridge | None = None
        self._pending_pocketbase_move: tuple[Path, Path] | None = None
        app_settings.movePocketBaseData.connect(self.pocketbase_data_changed)
        self._is_shutting_down = False
        self.ensure_temp()

        # ``clients`` creates its curl-cffi sessions during import. Apply all
        # saved request settings once the real GUI backend is initialized and
        # refresh them immediately when the content locale changes.
        self.load_clients()
        self.bind_runtime_settings()
        if not mobile_layout or is_android:
            self.bind_download_recovery()

    def has_premium_access(self) -> bool:
        return bool(getattr(self, "_license_bridge", None) and self._license_bridge.isPremium)

    @Property("QVariantList", constant=True)
    def supportedWebsites(self) -> list[dict]:
        from src.shared.supported_websites import supported_websites

        return supported_websites()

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

    def _init_account_operations(self, directory=None):
        if directory is None:
            if _native_android and os.environ.get("ANDROID_PRIVATE"):
                directory = Path(os.environ["ANDROID_PRIVATE"]).parent / "no_backup"
            elif is_ios:
                directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
            else:
                directory = shared_data_dir()
        self._vault = SessionVault(directory / "account-sessions")
        self._saved_methods = {key: self._vault.method(key) for key in ACCOUNT_PROVIDERS}
        self._login_task = None
        self._account_tasks = {}
        self._account_states = {}
        self._account_generation = {}
        self._account_jobs = {}
        self._account_lists = {}
        self._active_account_source = None

    @Property(str, constant=True)
    def lastAccountProvider(self):
        return str(app_settings._settings.value("Accounts/selectedProvider", ""))

    @Slot(str)
    def select_account_provider(self, key):
        if key in ACCOUNT_PROVIDERS:
            app_settings._settings.setValue("Accounts/selectedProvider", key)

    def _connection(self, key):
        if key in self._account_states:
            return self._account_states[key]
        if self._saved_methods.get(key):
            return {"phase": "locked", "configured": True}
        live = provider_is_logged_in(key)
        client = clients.account_client(key)
        configured = live or bool(any(getattr(client, "credentials", {}).values()))
        # A pre-existing handle or identifier is configuration, not proof that
        # this connection was authenticated by the adapter.
        return {"phase": "pending" if configured else "disconnected", "configured": configured}

    @staticmethod
    def _account_identity(key):
        if key == "pornhub":
            return getattr(clients.account_client(key).account, "name", "") or ""
        return ""

    @Property("QVariantMap", notify=accountStateChanged)
    def accountStates(self):
        states = {key: dict(self._connection(key), savedMethod=self._saved_methods.get(key, ""))
                  for key in ACCOUNT_PROVIDERS}
        for key in ("youjizz", "xnxx"):
            account = clients.account_client(key).account
            states[key]["browserHistory"] = (getattr(account, "browser", None) or "").title()
        return states

    @Property("QStringList", constant=True)
    def vaultMethods(self):
        return list(self._vault.methods)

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
                     "chooseList": collection.choose_list}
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

    def set_license_bridge(self, license_bridge: LicenseBridge) -> None:
        self._license_bridge = license_bridge
        license_bridge.licenseRejected.connect(
            lambda message: self.notifications.publish(message, self.tr("License rejected"), "error", key="license"))
        license_bridge.importFinished.connect(
            lambda success, message: self.notifications.publish(
                message, self.tr("License imported") if success else self.tr("License import failed"),
                "success" if success else "error", key="license-import"))
        license_bridge.statusChanged.connect(self._enforce_quality_access)
        license_bridge.entitlementChanged.connect(self._apply_premium_quality_default)
        license_bridge.statusChanged.connect(self._enforce_parallel_access)
        license_bridge.statusChanged.connect(self._update_activity)
        license_bridge.statusChanged.connect(
            lambda: self.creator_bridge.refreshAccess() if getattr(self, "creator_bridge", None) else None)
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
    def highlight_title_format(self, document, dark, high_contrast):
        from src.backend.title_highlighter import TitleFormatHighlighter

        highlighter = self._title_highlighters.get(document)
        if highlighter is None:
            highlighter = TitleFormatHighlighter(document.textDocument())
            self._title_highlighters[document] = highlighter
            document.destroyed.connect(lambda: self._title_highlighters.pop(document, None))
        highlighter.set_theme(dark, high_contrast)

    @Slot(bool)
    def toggle_anonymous_mode(self, value: bool) -> None:
        ...

    @Slot(bool)
    def toggle_update_checks(self, value: bool) -> None:
        ...

    @Property(str, constant=True)
    def installed_release(self):
        from src.shared.version import BUILD_VERSION, BUILD_CHANNEL
        return f"{BUILD_VERSION} {BUILD_CHANNEL.title()}"

    @Slot()
    def check_for_updates(self) -> None:
        """Request an update check, deferring it until QtAsyncio is running."""
        self._update_check_manual = True
        self._request_update_check()

    @Slot()
    def check_for_updates_background(self) -> None:
        self._request_update_check()

    def _request_update_check(self) -> None:
        if app_settings.network_choice_pending:
            return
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
        if (self._services_started or self._is_shutting_down or not app_settings.setup_completed
                or app_settings.network_choice_pending):
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # Startup's coroutine will retry after QtAsyncio begins.
        self._services_started = True
        if self._license_bridge is not None:
            self._license_bridge.start()
        if self.database_bridge is not None:
            self.database_bridge.start()
        if getattr(self, "creator_bridge", None) is not None:
            self.creator_bridge.start()
        self.start_async_services()

    def _start_update_check(self) -> None:
        self._update_check_requested = False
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
            message = (str(error) if isinstance(error, TorUnavailable) else
                       self.tr("The update check failed. Check your connection and try again later."))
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
            "changelog_format": str(update.get("changelog_format", "html")),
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
            return
        self._result_paths[job_id] = path.resolve()
        self._downloads_model.record_result(job_id, path.name, skipped)
        self.queueResult.emit(job_id, path.name, skipped)

    @Slot(str)
    def show_in_folder(self, job_id):
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QProcess

        path = self._result_paths.get(job_id)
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
            if sys.platform == "win32" and QProcess.startDetached("explorer", ["/select,", str(path)])[0]:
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
        if app_settings.android_output_folder == SHARED_DOWNLOADS:
            self.notifications.publish(self.tr("Completed files are in shared Downloads/Porn Fetch. Open them in a file manager or media player."),
                                       self.tr("Output folder"), "info", key="output-folder")
            return
        folder = QUrl(app_settings.android_output_folder) if is_mobile and app_settings.android_output_folder else QUrl.fromLocalFile(str(Path(app_settings.output_path).expanduser().resolve()))
        if not QDesktopServices.openUrl(folder):
            self.notifications.publish(self.tr("Open the configured output folder using your file manager."),
                                       self.tr("Output folder"), "info", key="output-folder")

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

    @Slot(str)
    def set_android_output_folder(self, folder_url: str) -> None:
        self.logger.info("Setting android output folder request: %r", folder_url)
        if not folder_url or not folder_url.strip():
            app_settings.android_output_folder = ""
            self.logger.info("Cleared android output folder setting")
            return
        cleaned = folder_url.strip()
        folder = QUrl.fromLocalFile(cleaned) if cleaned.startswith("/") else QUrl(cleaned)
        if folder.scheme() not in ("content", "file"):
            self.logger.warning("Invalid folder scheme: %r for URL %r", folder.scheme(), cleaned)
            self.handle_message("Choose a folder from the system picker.")
            return
        app_settings.android_output_folder = folder.toString(QUrl.ComponentFormattingOption.FullyEncoded)
        self.logger.info("Persisted android output folder: %r", app_settings.android_output_folder)

    @Property(bool, constant=True)
    def android_shared_downloads_available(self) -> bool:
        return is_android and shared_downloads_available()

    @Slot()
    def use_android_shared_downloads(self) -> None:
        if self.android_shared_downloads_available:
            app_settings.android_output_folder = SHARED_DOWNLOADS

    async def _save_to_output_folder(self, source: Path, destination: str | None = None) -> None:
        destination = destination or app_settings.android_output_folder
        if destination == SHARED_DOWNLOADS:
            try:
                await save_shared_download(source, app_settings.skip_existing_files)
            except Exception as error:
                self.logger.exception("Could not save download to Android shared Downloads")
                raise OutputFolderError("Android shared Downloads is unavailable") from error
            return
        folder_url = QUrl(destination)
        if not folder_url.isValid() or folder_url.scheme() not in ("content", "file"):
            raise OutputFolderError("Choose a download destination in Settings")
        target_path = folder_destination(folder_url, source.name)
        try:
            def copy_to_folder() -> None:
                if app_settings.skip_existing_files and QFile.exists(target_path):
                    return
                copy_download_file(source, target_path)

            await asyncio.to_thread(copy_to_folder)
        except Exception as error:
            self.logger.exception("Could not save download to the configured output folder")
            raise OutputFolderError("Configured output folder is unavailable") from error

    @Slot(int)
    def toggle_user_interface_language(self, value: int) -> None:
        ...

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

    @Slot(bool)
    def toggle_network_logging(self, value: bool) -> None:
        ...

    @Slot(str, str)
    def pocketbase_data_changed(self, old_path: str, new_path: str) -> None:
        old_directory = Path(old_path).expanduser().resolve()
        new_directory = Path(new_path).expanduser().resolve()
        if old_directory == new_directory:
            return
        if new_directory.exists():
            ui_popup(
                self.tr("The selected PocketBase data directory already exists. It will be used after restart, "
                        "but the current data will not be moved into it.")
            )
            return
        source = self._pending_pocketbase_move[0] if self._pending_pocketbase_move else old_directory
        self._pending_pocketbase_move = (source, new_directory)
        ui_popup(self.tr("The PocketBase data directory will be moved after the application shuts down."))

    @staticmethod
    def _move_pocketbase_data(source: Path, destination: Path) -> None:
        if not source.is_dir() or destination.exists():
            return
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))

    @Slot()
    def cancel_fetching(self):
        stop_flag.set()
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
                freed = await clean(files, stop)
                message = self.tr("Space freed: %s") % QLocale().formattedDataSize(freed)
                if freed < sum(item.size for item in files):
                    message += " " + self.tr("Some files could not be verified or removed.")
                ui_popup(message, self.tr("Cleanup complete"), severity="info", key="cleanup")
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
        app_settings.reset()
        self.notifications.require_restart()
        ui_popup(self.tr("Settings have been reset to their defaults. Restart the application to apply them."), severity="info", key="settings-reset")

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
        if self._is_shutting_down:
            return
        self.cancelPrivacyCheck()
        self._client_refresh_pending = False
        leaving_strict = getattr(clients.config, "pq_mode", "") == "strict" and app_settings.pq_mode != "strict"
        previous_lock = getattr(clients.config, "require_protected_connection", False)
        for job, stop in tuple(self._download_stop_events.items()):
            if self._downloads_model.get_status(job) in {"remuxing", "finishing", "completed"}:
                continue
            # A second edit can arrive while a restart is pending. Never let
            # that restart run on a downgraded route or undo a manual stop.
            if leaving_strict or (not app_settings.require_protected_connection and
                    (previous_lock or not (app_settings.proxy or app_settings.service_transport == "tor_all"
                                           or app_settings.interface))):
                self._route_restarts.discard(job)
            elif not stop.is_set():
                self._route_restarts.add(job)
            stop.route_change = True
            stop.set()
        changed = clients.refresh_clients(new_identity=new_identity, invalidate=True)
        if changed:
            for key in ACCOUNT_PROVIDERS:
                if key in self._account_tasks or self._connection(key)["phase"] not in {"locked", "disconnected"}:
                    self._drop_account_client(key)
            for job in self._downloads_model.job_ids():
                if job not in self._download_tasks:
                    self._downloads_model.get_video(job).source_video = None
        self.accountStateChanged.emit()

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

    def bind_runtime_settings(self) -> None:
        """Use the same runtime wiring for normal startup and diagnostics."""
        app_settings.reloadClients.connect(self.load_clients)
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
        self.update_parallel_downloads(app_settings.parallel_downloads)

    @Slot(int)
    def set_parallel_downloads(self, limit: int) -> None:
        if limit > 1 and not self.has_premium_access():
            self.notifications.publish(
                self.tr("Parallel downloads require an active premium license. Free use allows one download at a time."),
                self.tr("Premium feature"), "info", key="parallel-license")
        app_settings.parallel_downloads = download_parallelism(limit, self.has_premium_access())

    @Slot(int)
    def update_parallel_downloads(self, limit: int) -> None:
        limit = download_parallelism(limit, self.has_premium_access())
        if app_settings.parallel_downloads != limit:
            app_settings.parallel_downloads = limit
        if any(not task.done() for task in self._download_tasks.values()):
            self._pending_parallel_limit = limit
            return
        self._pending_parallel_limit = None
        self._download_semaphore = asyncio.Semaphore(limit)

    def _spawn(self, coro, *, name: str) -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        if self._is_shutting_down:
            task.cancel()
        self._background_tasks.add(task)
        task.add_done_callback(self._background_task_done)
        self._update_activity()
        return task

    def _background_task_done(self, task: asyncio.Task) -> None:
        self._background_tasks.discard(task)
        self._update_activity()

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
                if not self._is_shutting_down:
                    asyncio.create_task(
                        report_exception(
                            error,
                            operation="run GUI background task",
                            location="Backend._background_task_done",
                            context={"task_name": task.get_name()},
                            enabled=app_settings.enable_logging,
                            include_traceback=app_settings.error_reporting_full_traceback,
                            version=__version__,
                        ),
                        name=f"report-{task.get_name()}",
                    )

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
            self._privacy_task = self._spawn(self._check_privacy(), name="privacy-check")
        self.privacyCheckChanged.emit()

    async def _check_privacy(self):
        from src.shared.network_check import check_network
        try:
            messages = await check_network(clients.config, app_settings)
            if self._privacy_task is asyncio.current_task():
                self._privacy_result = "\n".join(QCoreApplication.translate("NetworkCheck", line) for line in messages)
        finally:
            if self._privacy_task is asyncio.current_task():
                self._privacy_task = None
                self.privacyCheckChanged.emit()

    @Slot(str, QUrl, result=bool)
    def selectProxyCertificate(self, proxy, source):
        """Keep only public certificates. Never copy a bundled private key."""
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from src.shared.library_export import _atomic_write
        import hashlib
        self.cancelProxyWarning()
        if not proxy.lower().startswith("https://"):
            return False
        if source.isEmpty():
            self._proxy_candidate = (proxy, "")
            return True
        file = QFile(source.toLocalFile() if source.isLocalFile() else source.toString())
        if not file.open(QIODevice.ReadOnly):
            return False
        try:
            data = bytes(file.read(256 * 1024 + 1))
            if len(data) > 256 * 1024:
                return False
            certs = x509.load_pem_x509_certificates(data)
            pem = b"".join(cert.public_bytes(serialization.Encoding.PEM) for cert in certs)
            folder = shared_data_dir() / "proxy-certificates"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / (hashlib.sha256(pem).hexdigest() + ".pem")
            _atomic_write(path, pem)
            self._proxy_candidate = (proxy, str(path))
            return True
        except (ValueError, OSError):
            return False
        finally:
            file.close()

    @Slot()
    def closeProxyEditor(self):
        self.cancelProxyWarning()
        self._proxy_candidate = None
        if self._proxy_test_task is not None:
            self._proxy_test_task.cancel()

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
        if verify_ssl:
            self.cancelProxyWarning()
        elif self._proxy_consent.remaining(proxy_url):
            self.proxyTestFailed.emit(proxy_url, self.tr("Review the certificate warning and wait 30 seconds."))
            return
        if self._proxy_test_task is not None and not self._proxy_test_task.done():
            self._proxy_test_task.cancel()

        task = self._spawn(
            self._test_proxy(proxy_url, verify_ssl),
            name="proxy-connectivity-test",
        )
        self._proxy_test_task = task

    async def _test_proxy(self, proxy_url: str, verify_ssl: bool) -> None:
        try:
            result = await run_proxy_test(
                proxy_url,
                timeout=float(app_settings.timeout),
                verify_ssl=verify_ssl, ca_file=self._proxy_ca(proxy_url),
            )
        except asyncio.CancelledError:
            raise
        except ValueError as error:
            self.proxyTestFailed.emit(proxy_url, str(error))
        except SSLError as error:
            self.logger.warning(
                "Proxy SSL test failed with curl error code %s",
                error.code,
            )
            if verify_ssl:
                self.proxySslError.emit(
                    proxy_url,
                    self.tr(
                        "Warning: The SSL connection or certificate verification failed. "
                        "Continuing without verification "
                        "can expose your traffic and credentials to interception."
                    ),
                )
            else:
                self.proxyTestFailed.emit(
                    proxy_url,
                    self.tr("The SSL connection failed even with certificate verification disabled."),
                )
        except Exception as error:
            # Do not surface exception strings: curl errors can include a proxy
            # URL and therefore the user's password.
            self.logger.warning(
                "Proxy connectivity test failed with %s",
                type(error).__name__,
            )
            self.proxyTestFailed.emit(
                proxy_url,
                self.tr("Could not connect through this proxy. Check the address and credentials."),
            )
        else:
            if not verify_ssl:
                self._proxy_consent.tested(proxy_url)
            self.proxyTestSucceeded.emit(proxy_url, result.as_qml_map())

    @Slot(str, bool)
    def applyProxy(self, proxy_url: str, verify_ssl: bool) -> None:
        """Persist the tested proxy and rebuild all curl-cffi sessions."""
        if proxy_url:
            try:
                proxy_url = validate_proxy_url(proxy_url)
            except ValueError as error:
                self.cancelProxyWarning()
                self.proxyTestFailed.emit(proxy_url, str(error))
                return

        # Disabling a proxy always restores the secure default.
        verify_ssl = bool(verify_ssl) if proxy_url else True
        if not verify_ssl and not self._proxy_consent.consume(proxy_url):
            self.proxyTestFailed.emit(proxy_url, self.tr("Review the certificate warning and test this proxy again."))
            return
        self.cancelProxyWarning()
        app_settings.apply_proxy_settings(proxy_url, verify_ssl, self._proxy_ca(proxy_url))
        app_settings.sync()
        self.proxyApplied.emit(bool(proxy_url))

    @Slot(str, str)
    def update_video_quality(self, job_id: str, new_quality: str):
        if not self._downloads_model.set_video_quality(job_id, new_quality):
            self.logger.warning("Rejected unavailable or locked quality: %s", new_quality)
            return

        self.logger.info(f"User changed quality for {job_id} to {new_quality}")

        video = self.download_manager.get_video(job_id)
        if video:
            video.selected_quality = new_quality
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
        for job_id in self._downloads_model.job_ids():
            self.remove_video(job_id)

    @Slot(str, bool)
    def set_video_selected(self, job_id: str, selected: bool) -> None:
        self._downloads_model.set_selected(job_id, selected)

    @Slot(bool)
    def select_all_videos(self, selected: bool) -> None:
        self._downloads_model.set_all_selected(selected)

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
            self.notifications.publish(
                self.tr("Choose an output folder in Settings → Video before downloading. Android's private app directory cannot be opened by normal file managers or video players."),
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
                self.tr("Downloading beyond the first 5 videos of a public model, channel or playlist requires an active premium license."),
                self.tr("Bulk downloading"), "info", key="bulk-preview")
            return
        allowed_quality = select_allowed_quality(
            video.selected_quality or "best",
            video.qualities or [],
            self.has_premium_access(),
        )
        if (not allowed_quality and self.has_premium_access()
                and isinstance(video.source_video, clients.yp_Video)
                and video.source_video.is_hls is False):
            # The provider exposes one MP4 without a reported resolution.
            # Licensed users can use it; free users still need a verified <=720p stream.
            allowed_quality = "best"
        if not allowed_quality and getattr(video, "is_from_account", False) and not video.qualities:
            allowed_quality = str(video.selected_quality or "best")
        if not allowed_quality:
            self.logger.warning("No permitted quality is available for this download")
            if isinstance(video.source_video, clients.pt_Image):
                self.showMessage.emit(self.tr("PornTrex only offers the original image. This resolution requires Premium."))
            else:
                self.showMessage.emit(self.tr("No permitted quality is available for this video."))
            return
        if allowed_quality != str(video.selected_quality or ""):
            video.selected_quality = allowed_quality
            self._downloads_model.set_video_quality(job_id, allowed_quality)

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
        was_queued = self._downloads_model.get_status(job_id) == "queued"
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
        from src.shared.download_recovery import (
            discard_changed_hls_quality, prepare_public_checkpoint, public_checkpoint_marker,
        )
        from src.shared.public_media import (
            PublicMediaUnavailableError, RestrictedMediaError, account_media, guest_account_url, rejected_public_media,
            require_public_media,
        )

        download_started = False
        try:
            async with AsyncExitStack() as slots:
                await slots.enter_async_context(self._download_semaphore)
                if not getattr(self, "has_premium_access", lambda: False)():
                    # Also guard queued tasks using an older semaphore after a license change.
                    if not hasattr(self, "_free_download_semaphore"):
                        self._free_download_semaphore = asyncio.Semaphore(1)
                    await slots.enter_async_context(self._free_download_semaphore)
                if stop_event.is_set():
                    video.status = "cancelled"
                    self._downloads_model.set_status(job_id, "cancelled")
                    self.download_manager.update_status(job_id, "cancelled")
                    return

                if bulk_video_requires_premium(video) and not self.has_premium_access():
                    video.status = "cancelled"
                    self._downloads_model.set_status(job_id, "cancelled")
                    self.download_manager.update_status(job_id, "cancelled")
                    self.notifications.publish(
                        self.tr("This public-collection download requires an active premium license. The free preview includes the first 5 videos."),
                        self.tr("Bulk downloading"), "info", key="bulk-preview")
                    return

                if video.provider_restricted:
                    raise RestrictedMediaError()
                from_account = video.is_from_account or account_media(video.source_video)
                if from_account:
                    video.url = guest_account_url(video.url)
                if resuming or from_account or video.source_video is None:
                    # Restored rows contain local metadata only. Resolve a fresh
                    # native video/session when the user explicitly resumes.
                    source = await clients.get_video(video.url)
                    fresh = await clients.load_video_attributes(source)
                    quality = select_allowed_quality(video.selected_quality, fresh.qualities, self.has_premium_access())
                    if not quality:
                        if from_account and not fresh.qualities:
                            if not self.has_premium_access():
                                raise PublicMediaUnavailableError()
                            quality = "best"
                        else:
                            raise ValueError("The restored video no longer offers a permitted quality")
                    for attribute in ("title", "author", "length", "tags", "thumbnail_url", "video_id", "publish_date", "qualities", "library_metadata"):
                        setattr(video, attribute, getattr(fresh, attribute))
                    video.source_video = source
                    video.selected_quality = quality
                    self._downloads_model.refresh_metadata(job_id)
                    self._downloads_model.set_video_quality(job_id, quality)

                if app_settings.processing_delay:
                    await asyncio.sleep(int(app_settings.processing_delay))
                    if stop_event.is_set():
                        video.status = "cancelled"
                        self._downloads_model.set_status(job_id, "cancelled")
                        self.download_manager.update_status(job_id, "cancelled")
                        return

                output_path = Path(video.output_path or video.title)
                from src.shared.download_options import video_file_path
                output_path = video_file_path(output_path, video.source_video)
                if not is_mobile and self.has_premium_access():
                    from src.shared.library_export import ExportOptions, library_video_path
                    # A restored/paused destination must keep its existing bytes.
                    if (not resuming and not Path(f"{output_path}.raw-state.json").exists()
                            and not (Path(TEMP_DIRECTORY_STATES) / job_id).exists()):
                        output_path = library_video_path(output_path, video, ExportOptions.from_settings(app_settings))
                output_path.parent.mkdir(parents=True, exist_ok=True)
                video.output_path = output_path

                if (output_path.exists() and app_settings.skip_existing_files
                        and video.status not in {"cancelled", "failed"}
                        and not Path(f"{output_path}.raw-state.json").exists()
                        and not (Path(TEMP_DIRECTORY_STATES) / job_id).exists()):
                    database = getattr(self, "database_bridge", None)
                    history = getattr(database.tracker, "_videos", {}).get(video.url, {}) if database is not None else {}
                    if not is_mobile and history.get("sha256") and history.get("output_path") == str(output_path):
                        from src.shared.file_integrity import file_digest
                        actual, fingerprint = await asyncio.to_thread(file_digest, output_path, stop_event)
                        if actual != history["sha256"]:
                            raise RuntimeError("The existing file does not match its saved checksum. Restore the original or disable Skip existing files to download a fresh copy.")
                        video.sha256, video.file_fingerprint = actual, fingerprint
                    if is_mobile or "--android" in sys.argv:
                        await self._save_to_output_folder(output_path, video.export_destination)
                    self._downloads_model.update_progress(job_id, 100)
                    self._record_result(job_id, output_path, skipped=True)
                    self._downloads_model.set_status(job_id, "completed")
                    self.download_manager.update_status(job_id, "completed")
                    self.notifications.publish(self.tr("An existing file was kept in your output folder."),
                                               self.tr("Download skipped"), "info", key="download-skipped")
                    self._downloads_model.remove_video(job_id)
                    self.download_manager.remove_video(job_id)
                    return

                self._downloads_model.set_status(job_id, "downloading")
                download_started = True

                event_loop = asyncio.get_running_loop()
                last_report = None
                active = True

                def apply_progress(phase, percentage):
                    if not active or stop_event.is_set():
                        return
                    current = self._downloads_model.get_status(job_id)
                    if current == "downloading" and phase == "remuxing":
                        self._downloads_model.update_progress(job_id, 0)
                        self._downloads_model.set_status(job_id, phase)
                    elif current != phase:
                        return
                    self._downloads_model.update_progress(job_id, percentage)

                def report(phase, position, total):
                    nonlocal last_report
                    if not active:
                        return
                    # Only the final, successfully saved file earns 100%.
                    percentage = max(0, min(99, int(position * 100 / total))) if total else 0
                    if (phase, percentage) != last_report:
                        last_report = phase, percentage
                        event_loop.call_soon_threadsafe(apply_progress, phase, percentage)

                def update_progress(position: int, total: int) -> None:
                    report("downloading", position, total)

                def remux_progress(position, total):
                    report("remuxing", position, total)

                if live := getattr(self, "live_status", None):
                    slots.enter_context(live.download())

                quality = video.selected_quality or "best"
                source_video = video.source_video
                require_public_media(source_video)
                if isinstance(source_video, clients.pt_Image):
                    available = await clients.get_available_qualities(source_video)
                    if not select_allowed_quality(quality, available, self.has_premium_access()):
                        raise ValueError(self.tr("PornTrex only offers the original image. This resolution requires Premium."))
                if isinstance(source_video, clients.rg_Video):
                    from src.shared.redgifs import quality_label
                    quality = await quality_label(source_video, quality)
                if isinstance(source_video, clients.yj_Video):
                    from src.shared.youjizz import quality_label
                    quality = await quality_label(source_video, quality)
                if isinstance(source_video, clients.xf_Video):
                    from src.shared.media import xfreehd_quality
                    quality = xfreehd_quality(quality)
                segment_dir = Path(TEMP_DIRECTORY_SEGMENTS) / job_id
                segment_state_path = Path(TEMP_DIRECTORY_STATES) / job_id
                from src.shared.media_fallback import can_recover_hls, file_config
                checkpoint_key = await asyncio.to_thread(
                    prepare_public_checkpoint, output_path, segment_state_path, segment_dir,
                    video.url, str(quality), checkpoint_scope(app_settings))
                if from_account:
                    checkpoint_key = ""
                raw_video_types = (
                    clients.ep_Video, clients.pt_Video, clients.pt_Image, clients.xf_Video,
                    clients.ef_Video, clients.tf_Video, clients.pd_Video, clients.rg_Video,
                )

                if isinstance(source_video, raw_video_types):
                    video.is_hls = False
                    configuration = file_config(
                        source_video, checkpoint_key,
                        quality=quality,
                        path=output_path,
                        callback=update_progress,
                        no_title=True,
                        stop_event=stop_event,
                        max_workers=app_settings.download_workers,
                        read_timeout=float(app_settings.timeout),
                        max_retries=app_settings.retries,
                    )
                    if isinstance(source_video, clients.ep_Video):
                        # Resolve and validate public metadata first. Only the EPorner
                        # download endpoint needs the connected session for HD.
                        account = None
                        if self.has_premium_access() and self._connection("eporner")["phase"] == "connected":
                            account = clients.account_client("eporner").account
                        result = await source_video.download(configuration, mode="h264", account=account)
                    else:
                        result = await source_video.download(configuration)
                else:
                    video.is_hls = getattr(source_video, "is_hls", True) is not False
                    await asyncio.to_thread(discard_changed_hls_quality, segment_state_path, segment_dir, quality)
                    segment_dir.mkdir(parents=True, exist_ok=True)
                    segment_state_path.parent.mkdir(parents=True, exist_ok=True)
                    can_remux = not FORCE_DISABLE_AV
                    configuration = DownloadConfigHLS(
                        quality=quality,
                        path=output_path,
                        callback=update_progress,
                        callback_remux=RemuxProgress(remux_progress, stop_event.is_set),
                        no_title=True,
                        stop_event=stop_event,
                        remux=can_remux,
                        metadata=video if (app_settings.write_metadata and can_remux) else None,
                        segment_state_path=str(segment_state_path),
                        segment_dir=str(segment_dir),
                        return_report=True,
                        cleanup_on_stop=cleanup_on_stop,
                        # cleanup_on_stop decides whether cancellation keeps
                        # segments. Completed downloads always release them.
                        keep_segment_dir=False,
                    )
                    if isinstance(source_video, clients.yp_Video):
                        backup_configuration = DownloadConfigRAW(
                            quality=quality,
                            path=output_path,
                            callback=update_progress,
                            no_title=True,
                            stop_event=stop_event,
                            max_workers=app_settings.download_workers,
                            read_timeout=float(app_settings.timeout),
                            max_retries=app_settings.retries,
                        )
                        result = await source_video.download(
                            configuration,
                            backup_configuration=backup_configuration,
                        )
                    elif can_recover_hls(source_video):
                        from src.shared.media_fallback import download as download_with_fallback
                        raw_configuration = file_config(
                            source_video, checkpoint_key,
                            quality=quality, path=output_path, callback=update_progress,
                            no_title=True, stop_event=stop_event,
                            max_workers=app_settings.download_workers,
                            read_timeout=float(app_settings.timeout), max_retries=app_settings.retries,
                        )
                        result = await download_with_fallback(
                            source_video, configuration, raw_configuration,
                            on_raw=lambda: setattr(video, "is_hls", False),
                        )
                    else:
                        result = await source_video.download(configuration)

                # A fast worker can finish before the event loop gets to its
                # queued progress reports. Drain them before changing phases.
                if last_report:
                    await asyncio.sleep(0)
                active = False
                report_status = getattr(result, "status", None)
                video.missing_segments = getattr(result, "missing", None)
                if stop_event.is_set() or report_status == "cancelled":
                    status = "cancelled"
                elif report_status in {"missing", "failed"} or result is False:
                    raise RuntimeError(
                        f"Downloader returned failure status: {report_status or 'false result'}; "
                        f"missing segments: {getattr(result, 'missing', None)}"
                    )
                else:
                    status = "completed"

                if status == "completed" and not output_path.is_file():
                    raise RuntimeError("The downloader reported completion but the output file was not created. Retry the download.")
                video.status = status
                if status != "completed":
                    self._downloads_model.set_status(job_id, status)
                if status == "completed":
                    self._downloads_model.set_status(job_id, "finishing")
                    public_checkpoint_marker(segment_state_path).unlink(missing_ok=True)
                    metadata_written = bool(getattr(result, "metadata_written", False))
                    if is_mobile:
                        if app_settings.write_metadata and not FORCE_DISABLE_AV and not metadata_written and output_path.exists():
                            try:
                                await asyncio.to_thread(write_tags, str(output_path), video)
                            except Exception:
                                self.logger.exception("Could not write metadata for download %s", job_id)
                    else:
                        from src.shared.library_export import ExportOptions, finalize_video
                        finalized = await finalize_video(output_path, video, app_settings, premium=self.has_premium_access(),
                                                         metadata_written=metadata_written, write_embedded=not FORCE_DISABLE_AV)
                        if finalized.warnings:
                            retryable = (app_settings.metadata_export != "off" and video.library_metadata is not None
                                         and (finalized.export is None or finalized.export.retryable or finalized.export.notification_error))
                            if retryable:
                                self._library_pending[str(output_path)] = (
                                    video.library_metadata, ExportOptions.from_settings(app_settings),
                                    bool(finalized.export and finalized.export.notification_error and not finalized.export.retryable))
                            self.notifications.publish("\n".join(finalized.warnings), self.tr("Metadata export"), "warning",
                                                       key="library-export", action="metadata" if retryable else "")
                        database = getattr(self, "database_bridge", None)
                        creators = getattr(self, "creator_bridge", None)
                        if ((database is not None and database.tracker.enabled)
                                or (creators is not None and job_id in creators._job_videos)):
                            from src.shared.file_integrity import file_digest
                            # Hash the final bytes after metadata tagging, before
                            # any consumer records successful completion.
                            try:
                                video.sha256, video.file_fingerprint = await asyncio.to_thread(file_digest, output_path, stop_event)
                            except InterruptedError:
                                if stop_event.is_set():
                                    raise asyncio.CancelledError
                                raise
                    if is_mobile or "--android" in sys.argv:
                        await self._save_to_output_folder(output_path, video.export_destination)
                    self._record_result(job_id, output_path)
                    self._downloads_model.update_progress(job_id, 100)
                    self._downloads_model.set_status(job_id, "completed")
                self.download_manager.update_status(job_id, status)
                if status == "completed":
                    self.notifications.download_completed()
                    self._downloads_model.remove_video(job_id)
                    self.download_manager.remove_video(job_id)
        except DownloadCancelled:
            video.status = "cancelled"
            self._downloads_model.set_status(job_id, "cancelled")
            self.download_manager.update_status(job_id, "cancelled")
        except asyncio.CancelledError:
            video.status = "cancelled"
            self._downloads_model.set_status(job_id, "cancelled")
            self.download_manager.update_status(job_id, "cancelled")
            raise
        except Exception as error:
            if stop_event.is_set():
                video.status = "cancelled"
                self._downloads_model.set_status(job_id, "cancelled")
                self.download_manager.update_status(job_id, "cancelled")
                return
            protection = getattr(stop_event, "protection", None)
            if (protection and protection.offline and app_settings.require_protected_connection
                    and self._downloads_model.get_status(job_id) not in {"remuxing", "finishing"}):
                self._downloads_model.set_status(job_id, "waiting")
                return
            video.status = "failed"
            self._downloads_model.set_status(job_id, "failed")
            self.download_manager.update_status(job_id, "failed")
            if rejected_public_media(error):
                if isinstance(error, EPornerSignInRequired):
                    message = self.tr("Connect EPorner in Accounts for 1080p and higher, or select 720p or lower.")
                else:
                    message = str(error) if isinstance(error, RestrictedMediaError) else str(PublicMediaUnavailableError())
                self._downloads_model.set_error(job_id, "", message)
                self.notifications.download_failed("", message)
                return
            self.logger.exception("Download failed for %s", job_id)
            report_id = await report_exception(
                error,
                operation="download video",
                location="Backend._download_video",
                context={
                    "video_url": getattr(video, "url", None),
                    "provider": type(getattr(video, "source_video", None)).__module__,
                    "quality": getattr(video, "selected_quality", None),
                    "job_id": job_id,
                },
                enabled=app_settings.enable_logging,
                include_traceback=app_settings.error_reporting_full_traceback,
                version=__version__,
            )
            from src.shared.error_reporting import redact_log_text
            details = redact_log_text("".join(traceback.format_exception(error)))
            details += f"\nVideo URL: {redact_log_text(getattr(video, 'url', ''))}\nError ID: {report_id}"
            self._downloads_model.set_error(job_id, report_id, details)
            message = (self.tr("Saving to your output folder failed. Choose the folder again in Settings, then retry. The original file remains in app storage.")
                       if isinstance(error, OutputFolderError) else redact_log_text(f"{type(error).__name__}: {error}"))
            from src.shared.pornhub_download import PornHubSourcesUnavailable
            if isinstance(error, PornHubSourcesUnavailable):
                message = self.tr("None of the available PornHub streams worked. Please try again later.")
            self.notifications.download_failed(report_id, message)
        finally:
            active = False
            if download_started and cleanup_on_stop and stop_event.is_set() and not getattr(stop_event, "route_change", False):
                # The provider has stopped and closed its writers before these
                # files are removed. Include the RAW checkpoint introduced by
                # resumable multipart downloads and the HLS assembly/state files.
                def cleanup_partial_files():
                    raw_state = Path(f"{output_path}.raw-state.json")
                    hls_state = Path(TEMP_DIRECTORY_STATES) / job_id
                    for path in (output_path, Path(f"{output_path}.tmp"), raw_state,
                                 Path(f"{raw_state}.tmp"), hls_state, Path(f"{hls_state}.tmp"),
                                 public_checkpoint_marker(hls_state)):
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            self.logger.warning("Could not remove download temporary file: %s", path)
                    safe_rmtree(Path(TEMP_DIRECTORY_SEGMENTS) / job_id)
                await asyncio.to_thread(cleanup_partial_files)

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
        stop_flag.clear()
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
            stopped = stop_flag.is_set() or task.cancelled()
            failed = self._preparation_had_errors or (not stopped and task.exception() is not None)
            if direct and not self._is_shutting_down:
                outcome = ("stopped" if stopped else "added" if self._prepared_items else
                           "failed" if failed else "empty")
                self.lookupFinished.emit(outcome)
            if not self._is_shutting_down and not failed and not task.get_name().startswith("browse-account-"):
                message = (self.tr("Loading stopped. Items added: %s") if stop_flag.is_set()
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
        try:
            filters = VideoFilters(**values)
            filters.validate()
            title_template(custom_options)
        except (ValueError, TypeError) as error:
            self._input_errors["filters"] = str(error)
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
        try:
            from src.shared.jellyfin import save_api_key
            save_api_key(token)
        except ValueError:
            self.libraryExportFinished.emit(self.tr("The API key could not be saved."))
            return False
        self.libraryExportFinished.emit(self.tr("Jellyfin API key saved locally."))
        return True

    @Slot(str, str)
    def preview_library_export(self, filename, source_url):
        if is_mobile or self.libraryExportBusy:
            return
        self.clear_library_preview()

        async def prepare():
            try:
                from src.shared.library_export import prepare_existing_export
                path = Path(QUrl(filename).toLocalFile() if filename.startswith("file:") else filename).expanduser().resolve()
                metadata, core, options = await prepare_existing_export(
                    path, source_url, app_settings, premium=self.has_premium_access(), resolve_source=clients.get_video)
                self._library_selection = path, metadata, core, options
                def names(credits):
                    return ", ".join(credit.name for credit in credits) or self.tr("Not supplied")
                studios = metadata.producers + (metadata.content_providers + metadata.publishers + metadata.channels if options.studio_fallback else [])
                summary = [self.tr("Title: ") + metadata.title,
                           self.tr("Description: ") + (metadata.description or self.tr("Not supplied")),
                           self.tr("Platform publication date: ") + (metadata.publication_date or self.tr("Unknown")),
                           self.tr("Performers: ") + names(metadata.performers),
                           self.tr("Producer: ") + names(metadata.producers),
                           self.tr("Exported studio: ") + names(studios),
                           self.tr("Credited provider: ") + names(metadata.content_providers),
                           self.tr("Publisher: ") + names(metadata.publishers),
                           self.tr("Channel: ") + names(metadata.channels),
                           self.tr("Uploader: ") + (metadata.uploader.name if metadata.uploader else self.tr("Not supplied")),
                           self.tr("Tags: ") + (", ".join(metadata.tags) or self.tr("Not supplied")),
                           self.tr("Categories: ") + (", ".join(metadata.categories) or self.tr("Not supplied")),
                           self.tr("Existing or edited sidecars are preserved. Export does not download the video.")]
                self.libraryPreviewReady.emit("\n\n".join(summary))
            except Exception as error:
                message = (self.tr("Media Library Export requires an active Premium license.") if isinstance(error, PermissionError)
                           else self.tr("Could not prepare metadata. Check the file and source URL, or choose a file with saved Porn Fetch metadata."))
                self.libraryExportFinished.emit(message)
            finally:
                self._library_task = None
                self.libraryExportChanged.emit()

        self._library_task = self._spawn(prepare(), name="library-export-preview")
        self.libraryExportChanged.emit()

    @Slot()
    def export_library_metadata(self):
        if is_mobile or self.libraryExportBusy or self._library_selection is None:
            return
        selection = self._library_selection

        async def export():
            try:
                from src.shared.library_export import export_library_bundle
                path, metadata, core, options = selection
                result = await export_library_bundle(path, metadata, options, premium=self.has_premium_access(), core=core)
                message = self.tr("Library metadata saved. The video file was kept.")
                if result.warnings:
                    message += "\n" + "\n".join(result.warnings)
                if app_settings.jellyfin_url:
                    try:
                        from src.shared.jellyfin import notify_jellyfin
                        await notify_jellyfin(path, app_settings)
                    except Exception:
                        result.notification_error = "Jellyfin notification failed."
                        message += "\n" + self.tr("Metadata was saved, but Jellyfin notification failed. Check the connection and retry.")
                if result.retryable or result.notification_error:
                    self._library_pending[str(path)] = metadata, options, bool(result.notification_error and not result.retryable)
                self.libraryExportFinished.emit(message)
            except Exception as error:
                self.libraryExportFinished.emit(self.tr("Premium access is required.") if isinstance(error, PermissionError)
                                               else self.tr("Metadata export failed. The video and existing metadata were kept."))
            finally:
                self._library_task = None
                self.libraryExportChanged.emit()

        self._library_task = self._spawn(export(), name="library-export-existing")
        self.libraryExportChanged.emit()

    @Slot()
    def retry_library_exports(self):
        if is_mobile or self.libraryExportBusy:
            return

        async def retry():
            try:
                from src.shared.access import require_library_export
                from src.shared.jellyfin import notify_jellyfin
                from src.shared.library_export import export_library_bundle
                for filename, (metadata, options, notification_only) in list(self._library_pending.items()):
                    try:
                        require_library_export(self.has_premium_access())
                        if not notification_only:
                            result = await export_library_bundle(Path(filename), metadata, options,
                                                                 premium=self.has_premium_access(), core=clients.client_for(metadata.provider).core)
                            if result.retryable:
                                raise RuntimeError("Artwork is still unavailable")
                        if app_settings.jellyfin_url:
                            await notify_jellyfin(Path(filename), app_settings)
                    except Exception:
                        self.notifications.publish(self.tr("Export or notification is still unavailable. Check Premium access, the file and connection settings."),
                                                   self.tr("Metadata export"), "warning", key="library-export", action="metadata")
                    else:
                        self._library_pending.pop(filename, None)
                        self.notifications.publish(self.tr("Library export and notification completed."),
                                                   self.tr("Metadata export"), "success", key="library-export")
            finally:
                self._library_task = None
                self.libraryExportChanged.emit()

        self._library_task = self._spawn(retry(), name="library-export-retry")
        self.libraryExportChanged.emit()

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
            yield url # Patch for the process_video class (look at it and you'll understand why I did this here)

        await self.process_videos(iterator=single_url_stream(), custom_options=custom_options, filters=filters)

    async def process_videos(self, iterator: AsyncIterator, custom_options: str, filters: VideoFilters,
                             origin_iterator_url: str | None = None,
                             origin_iterator_name: str | None = None):
        """
        The add_to_tree_widget function is basically the whole magic behind Porn Fetch. It starts the class which
        loads videos into the tree widget and in the background even adds all necessary data objects e.g.,
        title, author, duration, etc. to it, so that it can be processed and used later.
        This makes it possible to only use one network request and use the videos across entire Porn Fetch
        """
        if not custom_options:
            custom_options = "$title"  # Default, otherwise only .mp4 will be the output lol

        process_videos = ProcessVideos(iterator=iterator, custom_path_options=custom_options,
                                       video_filters=filters, download_manager=self.download_manager, reverse_videos=False,
                                       stop_flag=stop_flag, origin_iterator_url=origin_iterator_url,
                                       origin_iterator_name=origin_iterator_name)
        def preparation_error(message):
            self._preparation_had_errors = True
            self.notifications.publish(message, self.tr("Lookup failed"), "error",
                                       key="lookup-failed", quiet=app_settings.supress_errors)
        process_videos.error_signal.connect(preparation_error)
        await process_videos.start_processing()

        self.logger.info("Finished preparing videos for the download list")

    @Slot(str, str, dict, result=bool)
    def process_model_url(self, url: str, custom_options: str, filters: dict):
        """
        This function loads all the videos of a model, channel, creator or user object and loads them into the
        ListView to allow the user to individually select the videos for download
        """
        return self._start_filtered_fetch(self._process_model_url, url, custom_options, filters, "model-video-processing")

    async def _process_model_url(self, url: str, custom_options: str, filters: VideoFilters,
                                 *, pages: int = 30, iterator_config: IteratorConfig | None = None):
        try:
            route = route_url(url, container_kind=ContentKind.PROFILE)
            if route.kind != ContentKind.PROFILE:
                raise ValueError("Please enter a supported profile or channel URL.")
            target = await resolve_container(clients.client_for(route.provider), route, pages=pages)
            options = iterator_config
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
            self.notifications.publish(
                self.tr("Free preview: only the first 5 videos from this model, channel or playlist can be loaded. Activate a premium license for bulk downloading. Account collections are not limited by this preview."),
                self.tr("Bulk downloading"), "info", key="bulk-preview")
        await self.process_videos(
            iterator=public_collection_items(videos, premium), custom_options=custom_options, filters=filters,
            origin_iterator_url=url,
            origin_iterator_name=self._iterator_display_name(target, url, "model / channel"),
        )

    @Slot(str, str, dict, result=bool)
    def process_playlist_url(self, url: str, custom_options: str, filters: dict):
        return self._start_filtered_fetch(self._process_playlist_url, url, custom_options, filters, "playlist-video-processing")

    async def _process_playlist_url(self, url: str, custom_options: str, filters: VideoFilters):
        try:
            route = route_url(url, container_kind=ContentKind.COLLECTION)
            if route.kind != ContentKind.COLLECTION:
                raise ValueError("Please enter a supported public playlist or collection URL.")
            target = await resolve_container(clients.client_for(route.provider), route, pages=30)
            videos = container_stream(target, pages=30, provider=route.provider)
        except ValueError as error:
            self._preparation_had_errors = True
            self.notifications.publish(str(error), self.tr("Lookup failed"), "error", key="lookup-failed")
            return
        premium = self.has_premium_access()
        if not premium:
            self.notifications.publish(
                self.tr("Free preview: only the first 5 videos from this model, channel or playlist can be loaded. Activate a premium license for bulk downloading. Account collections are not limited by this preview."),
                self.tr("Bulk downloading"), "info", key="bulk-preview")
        await self.process_videos(
            iterator=public_collection_items(videos, premium), custom_options=custom_options, filters=filters,
            origin_iterator_url=url,
            origin_iterator_name=self._iterator_display_name(target, url, "playlist / collection"),
        )

    @Slot(str, str, str)
    def fetch_account_videos(
        self,
        provider: str,
        collection: str,
        playlist_url: str = "",
    ) -> None:
        key = account_provider_key(provider)
        if key not in ACCOUNT_PROVIDERS or self.busy or self._is_shutting_down or key in self._account_tasks:
            return
        source = next((s for s in ACCOUNT_PROVIDERS[key].collections if s.key == collection), None)
        if source is None:
            return
        if self._connection(key)["phase"] != "connected":
            return
        if (
            (key, collection) in {("xnxx", "liked"), ("youjizz", "history")}
            and not playlist_url.strip()
            and not getattr(clients.account_client(key).account, "browser", None)
        ):
            self._account_jobs.setdefault(key, {})[collection] = {"phase": "input_required"}
            self.accountFetchStateChanged.emit()
            return
        browse = source.choose_list and not playlist_url
        self._active_account_source = (key, collection)
        self._account_jobs.setdefault(key, {})[collection] = {"phase": "loading"}
        self._account_fetch_in_progress = True
        self._account_fetch_task = self._start_video_fetch(
            self._run_fetch_account_videos(key, collection, playlist_url),
            name=f"browse-account-{collection}" if browse else f"account-{key}-{collection}",
        )
        self.accountFetchStateChanged.emit()

    async def _run_fetch_account_videos(self, provider, collection, playlist_url=""):
        key = account_provider_key(provider)
        generation = self._account_generation.get(key, 0)
        phase = "failed"
        try:
            selected = {}
            if key in COOKIE_ACCOUNT_PROVIDERS and any(
                entry.key == collection and entry.choose_list for entry in ACCOUNT_PROVIDERS[key].collections
            ):
                if not playlist_url:
                    items = await account_lists(clients.account_client(key).account, collection)
                    if generation == self._account_generation.get(key, 0):
                        self._account_lists.setdefault(key, {})[collection] = items
                    phase = "listed" if items else "empty"
                    return
                items = self._account_lists.get(key, {}).get(collection, ())
                if not playlist_url.isdecimal() or int(playlist_url) >= len(items):
                    raise LoginError("Choose an entry from this account list.")
                selected["container"] = items[int(playlist_url)]
            iterator, source_name = get_account_video_iterator(
                provider=provider, collection=collection, playlist_url=playlist_url, **selected,
            )
            await self.process_videos(iterator=self._account_entries(iterator), custom_options="", filters=VideoFilters(),
                                      origin_iterator_name=source_name)
            phase = "partial" if self._preparation_had_errors else "complete"
        except asyncio.CancelledError:
            phase = "cancelled"
            raise
        except LoginError:
            phase = "invalid" if collection == "playlist" else "failed"
        except Exception as error:
            phase = self._account_page_failure(error)
            if phase == "expired" and generation == self._account_generation.get(key, 0):
                self._account_states[key] = {"phase": "expired", "configured": True,
                                             "temporary": self._connection(key).get("temporary", False)}
                self.accountStateChanged.emit()
            self.logger.warning("Account list %s/%s: %s", key, collection, phase)
        finally:
            if generation == self._account_generation.get(key, 0):
                self._account_jobs.setdefault(key, {})[collection] = {
                    "phase": "cancelled" if stop_flag.is_set() else phase, "count": self._prepared_items}
            self._account_fetch_in_progress = False
            self.accountFetchStateChanged.emit()

    @staticmethod
    def _account_page_failure(error):
        while error is not None:
            status = getattr(error, "status_code", None)
            if isinstance(error, BrowserListUnavailable):
                return "browser_list_unavailable"
            if isinstance(error, HistoryUnavailable):
                return "history_unavailable"
            if status == 401 or isinstance(error, (SessionExpired, LoginFailed, phLoginFailed, xhLoginFailed)):
                return "expired"
            if status in (403, 451):
                return "denied"
            if status == 429:
                return "limited"
            error = error.__cause__
        return "failed"

    @classmethod
    async def _account_entries(cls, iterator):
        # Providers can yield page failures instead of raising them. An item
        # denial (e.g. a private video) says nothing about the login session.
        async with aclosing(iterator):
            async for entry in iterator:
                if getattr(entry, "stage", None) == "page" and cls._account_page_failure(entry.error) != "failed":
                    raise entry.error
                yield entry

    def _begin_account_operation(self, key, phase, run):
        if (key not in ACCOUNT_PROVIDERS or key in self._account_tasks or self._is_shutting_down
                or (self._active_account_source and self._active_account_source[0] == key)):
            return
        previous = self._connection(key)
        generation = self._account_generation.get(key, 0) + 1
        self._account_generation[key] = generation
        self._account_states[key] = dict(previous, phase=phase, error="")
        if (live := getattr(self, "live_status", None)) and phase in {"authenticating", "checking", "unlocking"}:
            activity = Activity()
            with observe(activity):
                task = self._spawn(run(generation, previous), name=f"{phase}-{key}")
            live.watch_login(task, key, phase, activity)
        else:
            task = self._spawn(run(generation, previous), name=f"{phase}-{key}")
        self._account_tasks[key] = (task, previous)
        self._login_task = task

        def finished(done):
            if key in self._account_tasks and self._account_tasks[key][0] is done:
                del self._account_tasks[key]
                if done.cancelled():
                    self._account_states[key] = previous
                self.accountStateChanged.emit()
                self.loginStateChanged.emit()
        task.add_done_callback(finished)
        self.accountStateChanged.emit()
        self.loginStateChanged.emit()

    @Slot(str, str, str, bool)
    def login_account(self, provider, identity, secret, from_cookies=False):
        key = account_provider_key(provider)
        if self._saved_methods.get(key):
            return
        self._begin_account_operation(key, "authenticating", lambda generation, previous:
            self._authenticate(key, identity, secret, from_cookies, generation, previous))

    @Slot(str, str, str, bool)
    def login_temporary_account(self, key, identity, secret, from_cookies):
        if not self._saved_methods.get(key) or self._connection(key)["phase"] != "locked":
            return
        self._begin_account_operation(key, "authenticating", lambda generation, previous:
            self._authenticate(key, identity, secret, from_cookies, generation, previous))

    async def _authenticate(self, key, identity, secret, browser, generation, previous):
        candidate = None
        try:
            candidate = clients.new_account_client(key)
            ok = await ACCOUNT_LOGIN_ADAPTERS[key].authenticate(candidate, identity.strip(), secret, browser)
            if not ok:
                raise LoginError("Sign-in rejected")
            if generation == self._account_generation[key]:
                previous_client = clients.replace_account_client(key, candidate)
                candidate = None
                self._spawn(previous_client.core.close(), name=f"close-previous-{key}")
                self._account_states[key] = {"phase": "connected", "configured": True,
                                             "identity": self._account_identity(key)}
                if previous["phase"] == "locked":
                    self._account_states[key]["temporary"] = True
                self._account_jobs.pop(key, None)
                self._account_lists.pop(key, None)
                self.accountFetchStateChanged.emit()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if generation == self._account_generation[key]:
                if isinstance(error, CookiesNotFound):
                    reason = "cookies"
                elif isinstance(error, SessionExpired):
                    reason = "expired"
                elif isinstance(error, (phLoginFailed, xhLoginFailed, LoginError)):
                    reason = "rejected" if error.__cause__ is None else "unknown"
                elif isinstance(error, SessionUnconfirmed):
                    reason = "unknown"
                elif isinstance(error, AccountSessionError):
                    reason = "unconfirmed"
                else:
                    reason = "unknown"
                # A failed replacement leaves an existing working connection intact.
                state = dict(previous, error=reason)
                if previous["phase"] not in ("connected", "locked"):
                    if reason == "expired":
                        state.update(phase="expired", configured=True)
                    elif reason == "unknown":
                        state.update(phase="unknown")
                self._account_states[key] = state
        finally:
            if candidate is not None:
                await candidate.core.close()

    @Slot(str, str, str)
    def save_account_session(self, key, method, secret):
        if (key in ACCOUNT_PROVIDERS and self._connection(key)["phase"] == "connected"
                and not self._saved_methods.get(key) and method in self._vault.methods):
            self._begin_account_operation(key, "saving", lambda generation, previous:
                self._save_account_session(key, method, secret, generation, previous))

    async def _save_account_session(self, key, method, secret, generation, previous):
        import json
        record = None
        try:
            payload = account_session_vault.snapshot(clients.account_client(key), key)
            worker = asyncio.create_task(asyncio.to_thread(self._vault.prepare, key, method, secret, payload))
            try:
                record = await asyncio.shield(worker)
            except asyncio.CancelledError:
                # A native prompt can outlive cancellation. Dispose its new key, never publish it.
                record = await worker
                raise
            if generation == self._account_generation[key] and not self._is_shutting_down:
                self._vault.publish(key, record)
                self._saved_methods[key] = method
                record = None
                self._account_states[key] = dict(previous, error="")
        except Exception:
            if generation == self._account_generation[key]:
                self._account_states[key] = dict(previous, error="vault_save")
        finally:
            if record:
                await asyncio.to_thread(self._vault.release, json.loads(record)["header"])

    @Slot(str, str)
    def unlock_account_session(self, key, secret):
        if (key in ACCOUNT_PROVIDERS and self._saved_methods.get(key) in self._vault.methods
                and self._connection(key)["phase"] == "locked"):
            self._begin_account_operation(key, "unlocking", lambda generation, previous:
                self._unlock_account_session(key, secret, generation))

    async def _unlock_account_session(self, key, secret, generation):
        candidate = None
        issue = "vault_unlock"
        try:
            rows = await asyncio.to_thread(self._vault.open, key, secret)
            if generation != self._account_generation[key]:
                return
            candidate = clients.new_account_client(key)
            issue = "unknown"
            identity = await account_session_vault.restore(candidate, key, rows)
            if generation == self._account_generation[key] and not self._is_shutting_down:
                previous = clients.replace_account_client(key, candidate)
                candidate = None
                self._spawn(previous.core.close(), name=f"close-previous-{key}")
                self._account_states[key] = {"phase": "connected", "configured": True, "identity": identity}
                return
        except SessionExpired:
            issue = "expired"
        except Exception:
            pass
        finally:
            if candidate is not None:
                await candidate.core.close()
        if generation == self._account_generation[key]:
            self._account_states[key] = {"phase": "locked", "configured": True, "error": issue}

    @Slot(str)
    def lock_account_session(self, key):
        if (self._saved_methods.get(key) and self._connection(key)["phase"] != "locked"
                and not self._is_shutting_down):
            self._drop_account_client(key)

    def lock_saved_accounts_on_suspend(self, state):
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
                self._verify_connection(key, generation, previous))

    async def _verify_connection(self, key, generation, previous):
        try:
            identity = await verify_account_session(clients.account_client(key), key)
            # Collection adapters also need the native account handle.
            ready = provider_is_logged_in(key)
            state = {"phase": "connected" if ready else "pending", "needsLogin": not ready,
                     "configured": True, "identity": identity}
        except SessionExpired:
            state = {"phase": "expired", "configured": True}
        except Exception:
            state = dict(previous, phase="unknown", error="unknown")
        if generation == self._account_generation[key]:
            if previous.get("temporary"):
                state["temporary"] = True
            self._account_states[key] = state

    @Slot(str)
    def cancel_account_operation(self, key):
        operation = self._account_tasks.get(key)
        if operation is not None and not operation[0].done():
            task, previous = self._account_tasks.pop(key)
            self._account_generation[key] += 1
            task.cancel()
            self._account_states[key] = previous
            self.accountStateChanged.emit()
            self.loginStateChanged.emit()

    @Slot(str)
    def disconnect_account(self, key):
        if key not in ACCOUNT_PROVIDERS:
            return
        try:
            removed = self._vault.remove_file(key)
        except OSError:
            self._account_states[key] = dict(self._connection(key), error="vault_remove")
            self.accountStateChanged.emit()
            return
        if removed:
            self._spawn(asyncio.to_thread(self._vault.release, removed), name="remove-vault-key")
        self._saved_methods.pop(key, None)
        self._drop_account_client(key)

    def _drop_account_client(self, key):
        if key not in ACCOUNT_PROVIDERS:
            return
        self._account_generation[key] = self._account_generation.get(key, 0) + 1
        operation = self._account_tasks.pop(key, None)
        if operation is not None:
            operation[0].cancel()
        if self._active_account_source and self._active_account_source[0] == key:
            self.cancel_fetching()
        old = clients.replace_account_client(key, clients.new_account_client(key))
        # Prepared items may still reference the old client. Revoke its active session as well.
        if old.core.session is not None:
            old.core.session.cookies.clear()
        if getattr(old, "credentials", None):
            old.credentials.clear()
        if key == "pornhub":
            old.logged = False
        elif getattr(old, "account", None):
            if key == "xvideos" and getattr(old.account, "cookies", None):
                old.account.cookies.clear()
            old.account = None
        self._spawn(old.core.close(), name=f"disconnect-{key}")
        self._account_states.pop(key, None)
        self._account_jobs.pop(key, None)
        self._account_lists.pop(key, None)
        self.accountStateChanged.emit()
        self.accountFetchStateChanged.emit()
        self.loginStateChanged.emit()

    @staticmethod
    def _iterator_display_name(iterator_object, url: str, source_kind: str) -> str:
        """Prefer an API-provided iterator name and never expose its URL in the UI."""
        if iterator_object is not None:
            for attribute in ("name", "title", "display_name", "username"):
                value = getattr(iterator_object, attribute, None)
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

    @Slot()
    def initiate_shutdown(self):
        """Called by QML when the user clicks the close button."""
        if self._is_shutting_down:
            return

        self._is_shutting_down = True
        self.notifications.begin_shutdown()
        self._update_activity()
        self.logger.info("Application closing. Initiating async teardown...")
        self._shutdown_task = asyncio.create_task(
            self._teardown_routine(),
            name="application-teardown",
        )

    async def _teardown_routine(self):
        """Stop writers, persist recovery/history, then close their transports."""
        try:
            if getattr(self, "creator_bridge", None) is not None:
                await self.creator_bridge.stop()
            downloads = set(self._download_tasks.values())
            for job in tuple(self._download_tasks):
                self.stop_download(job)
            tasks_to_await = set(self._background_tasks) - downloads
            if self._proxy_test_task and not self._proxy_test_task.done():
                tasks_to_await.add(self._proxy_test_task)

            if tasks_to_await:
                self.logger.info("Cancelling %d background tasks...", len(tasks_to_await))
                for task in tasks_to_await:
                    task.cancel()
                await asyncio.gather(*tasks_to_await, return_exceptions=True)
                self.logger.info("All background tasks stopped successfully.")

            if downloads:
                done, pending = await asyncio.wait(downloads, timeout=30)
                if pending:
                    self.logger.warning("Forcing cancellation of %d downloads after shutdown grace period", len(pending))
                    for task in pending:
                        task.cancel()
                await asyncio.gather(*downloads, return_exceptions=True)

            async def close_component(name: str, cleanup) -> None:
                try:
                    await cleanup()
                except Exception:
                    self.logger.exception("Could not close %s", name)

            recovery = getattr(self, "_download_recovery", None)
            if recovery is not None:
                await close_component("download recovery", recovery.close)
            if getattr(self, "creator_bridge", None) is not None:
                await close_component("creator library", self.creator_bridge.close)
            if self.database_bridge is not None:
                await close_component("database service", self.database_bridge.close)
            app_settings.sync()

            await close_component("network clients", clients.close_all_clients)
            from src.backend.update_service import service_core
            from src.shared.tor_runtime import runtime
            await close_component("update transport", service_core.close)
            await close_component("Tor", lambda: asyncio.to_thread(runtime.stop))
            if self._license_bridge is not None:
                await close_component("license service", self._license_bridge.close)
            if self._pending_pocketbase_move is not None:
                await close_component(
                    "pending database move",
                    lambda: asyncio.to_thread(
                        self._move_pocketbase_data,
                        *self._pending_pocketbase_move,
                    ),
                )
        finally:
            self.logger.info("Application teardown finished. Exiting...")
            self.shutdown_complete.emit()
            asyncio.get_running_loop().stop()

    @staticmethod
    def ensure_temp():
        os.makedirs(TEMP_DIRECTORY, exist_ok=True)
        os.makedirs(TEMP_DIRECTORY_STATES, exist_ok=True)
        os.makedirs(TEMP_DIRECTORY_SEGMENTS, exist_ok=True)


def _relaunch_application() -> None:
    arguments = sys.argv[1:] if _packaged_resources else sys.argv
    command = [sys.executable, *arguments]
    if sys.platform == "win32":
        # The Windows CRT joins execv arguments without quoting spaces in
        # "Porn Fetch.exe". Popen quotes the argument list for CreateProcess.
        import subprocess
        subprocess.Popen(command)
    else:
        os.execv(sys.executable, command)


def main() -> None:
    mp.freeze_support()
    parser = argparse.ArgumentParser(
        prog=f"Porn Fetch v{__version__}",
        description="A source available Adult Archiver that respects your privacy.",
        formatter_class=RichHelpFormatter
    )

    parser.add_argument("--test", "-t", action="store_true", help="""
        Runs an automated Test of Porn Fetch where each supported website will be simulated with real network requests
        and loaded into the Graphical User Interface which will then be validated.

        This is recommended to run if you want to buy a license so that you can see the current state of the application
        before maybe buying something that doesn't work anymore.""")
    parser.add_argument("--version", "-v", action="store_true", help="Shows the current version of Porn Fetch")
    parser.add_argument("--smoke-test", action="store_true", help="Load bundled QML and resources offline, then exit")
    parser.add_argument("--test-profiles", action="store_true", help="Run live GUI profile metadata/playlist tests without media downloads")
    parser.add_argument("--test-profile-variants", action="store_true", help="Include localized/alias profile fixtures in live tests")
    parser.add_argument("--android", action="store_true", help="Preview the Android QML layout on desktop")

    args = parser.parse_args()
    if args.smoke_test and (args.test or args.test_profiles or args.test_profile_variants):
        parser.error("--smoke-test cannot be combined with the online --test mode")
    test_mode = False

    if args.version:
        print_runtime_version_info()
        sys.exit(0)

    if args.test or args.test_profiles or args.test_profile_variants:
        test_mode = True

    sys.unraisablehook = custom_unraisable_hook
    if test_mode and app_settings.network_choice_pending:
        parser.error("Choose a connection in Porn Fetch before running online tests.")

    global app, engine, splash
    assert app is not None and engine is not None  # Created together in the GUI process.

    # Initialize the app + organization values
    # The organization values handle settings, licenses etc, please do not change this :)
    app.setOrganizationName(config.__org_name__)
    app.setApplicationName(config.__app_name__)
    app.setApplicationVersion(config.__version__)
    # The asyncio teardown decides when the process may exit. A compositor can
    # still destroy the native window without prematurely stopping QtAsyncio.
    app.setQuitOnLastWindowClosed(False)

    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if app_settings.dark_mode else Qt.ColorScheme.Light)

    app_font = app.font()
    app_font.setPointSize(app_settings.font_size)
    app.setFont(app_font)



    # Loads the theme e.g., Material UI / Fusion + dark / light theme
    saved_style = app_settings.core_style
    QQuickStyle.setStyle("Material" if is_mobile or args.android else saved_style)
    theme_manager = ThemeManager(parent=engine)

    # The backend instance handles the main logic, see class above
    backend_instance = Backend(parent=engine, mobile_layout=is_mobile or args.android)
    if is_mobile:
        app.applicationStateChanged.connect(backend_instance.lock_saved_accounts_on_suspend)

    # The test mode runs an automated test with the real QML / Backend environment, it tests basically everything
    if test_mode:
        from src.backend.diagnostics import run_smoke_tests

        # Diagnostics observe errors through QSignalSpy; modal dialogs would
        # otherwise stall an unattended run before it can report the failure.
        backend_instance.showMessage.disconnect(backend_instance.handle_message)

        async def run_diagnostics():
            try:
                return await run_smoke_tests(
                    backend=backend_instance, model=backend_instance._downloads_model,
                    profiles_only=args.test_profiles or (args.test_profile_variants and not args.test),
                    include_profile_variants=args.test_profile_variants,
                )
            finally:
                await clients.close_all_clients()

        exit_code = QtAsyncio.run(run_diagnostics(), keep_running=False)
        raise SystemExit(exit_code)


    database_bridge = DatabaseBridge(parent=engine, tracking_supported=not is_mobile)
    backend_instance.bind_database_bridge(database_bridge)
    from src.backend.creator_bridge import CreatorBridge
    creator_bridge = CreatorBridge(backend_instance, database_bridge.tracker, supported=not is_ios, parent=engine)
    backend_instance.creator_bridge = creator_bridge
    creator_bridge.changed.connect(backend_instance._update_activity)
    engine.rootContext().setContextProperty("creatorBridge", creator_bridge)

    license_service = create_license_service(
        app_settings,
        Path(TEMP_DIRECTORY).parent / "licensing" if args.smoke_test else (
            Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)) if is_mobile else shared_data_dir()
        ),
        production_config=load_production_config(),
    )
    bridge_instance = LicenseBridge(license_service, parent=engine) # License bridge connects QML code to Python
    backend_instance.set_license_bridge(bridge_instance)
    # Gives some context to QML so that QML can directly access certain things
    engine.rootContext().setContextProperty("bridge", bridge_instance)
    engine.rootContext().setContextProperty("backend", backend_instance)
    engine.rootContext().setContextProperty("noticeCenter", backend_instance.notifications)
    from src.backend.system_notifications import SystemNotifications
    system_notifier = SystemNotifications(app_settings, parent=engine)
    backend_instance.notifications.systemRequested.connect(system_notifier.request)
    engine.rootContext().setContextProperty("systemNotifier", system_notifier)
    engine.rootContext().setContextProperty("databaseBridge", database_bridge)
    engine.rootContext().setContextProperty("themeManager", theme_manager)
    engine.rootContext().setContextProperty("appSettings", app_settings)
    from src.backend.tor_status import TorStatus
    tor_status = TorStatus(parent=engine)
    tor_status.installResult.connect(backend_instance.updateStatus)
    tor_status.installOutcome.connect(backend_instance.auto_updater.outcome)
    engine.rootContext().setContextProperty("torStatus", tor_status)
    if not is_mobile and not args.android:
        from src.backend.live_status import LiveStatus
        backend_instance.live_status = LiveStatus(backend_instance, clients.config)
        engine.rootContext().setContextProperty("liveStatus", backend_instance.live_status)
    engine.rootContext().setContextProperty("androidLayout", is_mobile or args.android)
    from src.backend.android_display import AndroidDisplay
    display_geometry = AndroidDisplay(os.environ.get("ANDROID_PRIVATE", "") if is_android else "", parent=engine)
    engine.rootContext().setContextProperty("androidDisplay", display_geometry)
    if is_android:
        display_geometry.install_url_handlers()
    for context_name, resource_path in (
        ("applicationLicenseText", ":/legal/LICENSE"),
        ("thirdPartyNoticesText", ":/legal/THIRD_PARTY_NOTICES.md"),
    ):
        resource = QFile(resource_path)
        if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError(f"Bundled legal notice is missing: {resource_path}")
        engine.rootContext().setContextProperty(context_name, bytes(resource.readAll()).decode("utf-8"))
        resource.close()

    update_splash(QCoreApplication.translate("SplashScreen", "Loading Window..."))

    # 3. Choose the native layout, or open the Android layout as a desktop preview.
    qml_file = Path(__file__).resolve().parents[1] / "frontend" / "UI" / (
        "AndroidMain.qml" if is_mobile or args.android else "Main.qml"
    )


    qml_warnings = []
    if args.smoke_test:
        engine.warnings.connect(lambda errors: qml_warnings.extend(error.toString() for error in errors))
        from tuf.api.metadata import Metadata, Root

        from src.backend.update_service import load_update_root

        Metadata[Root].from_bytes(load_update_root())
        load_production_config()
        for resource_path in (":/images/graphics/logo_transparent.png", ":/licensing/production.json"):
            if not QFile.exists(resource_path):
                raise RuntimeError(f"Bundled resource is missing: {resource_path}")

    existing_roots = engine.rootObjects()
    engine.load(QUrl.fromLocalFile(str(qml_file)))
    window_roots = [root for root in engine.rootObjects() if root not in existing_roots]

    # 4. Check if QML loaded successfully
    if not window_roots:
        print("Failed to load QML file.")
        sys.exit(-1)

    from src.frontend.navigation_gestures import NavigationGestures
    NavigationGestures(window_roots[0])

    if splash:
        splash.finish()
    disable_nuitka_splash()

    if args.smoke_test:
        # Only Qt runs here; asynchronous network, licensing and database startup is deferred below.
        for root in window_roots:
            root.setProperty("safeToClose", True)
        QTimer.singleShot(250, app.quit)
        app.exec()

        async def close_smoke_services():
            await bridge_instance.close()
            await database_bridge.close()
            await clients.close_all_clients()

        try:
            asyncio.run(close_smoke_services())
        finally:
            from src.backend.qml_lifecycle import destroy_qml_engine
            system_notifier.close()
            display_geometry.close()
            destroy_qml_engine(engine)
            splash = None
            engine = None
        if qml_warnings:
            raise RuntimeError("GUI smoke test reported QML errors:\n" + "\n".join(qml_warnings))
        print("GUI smoke test passed: QML, legal notices, licensing configuration and update trust root loaded offline.")
        return

    async def start_async_services() -> None:
        # This coroutine is first advanced by QtAsyncio after its loop is
        # running. QML loading alone is not a safe asyncio startup boundary.
        backend_instance.start_configured_services()

    # Finish async shutdown before destroying any QML context-property owners.
    try:
        QtAsyncio.run(
            start_async_services(),
            handle_sigint=True,
        )
    finally:
        from src.backend.qml_lifecycle import destroy_qml_engine
        system_notifier.close()
        display_geometry.close()
        destroy_qml_engine(engine)
        splash = None
        engine = None

    if backend_instance._restart_requested:
        # Relaunch only after queue persistence, settings sync and service teardown.
        _relaunch_application()


def get_imported_licenses():
  """Dynamically fetches packages, versions, and licenses
  of third-party libraries currently imported in memory for transparency reasons.
  """
  pkg_map = packages_distributions()

  # Get root names of all modules currently loaded in sys.modules
  loaded_modules = {mod.split('.')[0] for mod in sys.modules}

  results = []
  seen = set()

  for mod in sorted(loaded_modules):
    # Find matching installed distribution packages for this import name
    for dist in pkg_map.get(mod, []):
      if dist not in seen:
        seen.add(dist)
        try:
          meta = metadata(dist)
          ver = version(dist)
          # Some packages store full license text or short names
          lic = meta.get('License-Expression') or meta.get('License') or 'Unknown'
          # Clean up line breaks if the metadata contains text blobs
          lic = ' '.join(lic.splitlines()) or 'Unknown'

          results.append({'Package': dist, 'Version': ver, 'License': lic})
        except Exception:
          pass
  return results


def print_runtime_version_info():
  """Prints a nicely formatted table of imported packages."""
  libs = get_imported_licenses()

  print(f'Python Interpreter: {sys.executable}')
  print(f'Python Version:     {sys.version.split()[0]}\n')

  print(f"{'Package':<25} {'Version':<15} {'License':<25}")
  print('=' * 65)
  for lib in libs:
    # Truncate license string slightly if it's overly verbose text
    lic_display = (
        lib['License'][:22] + '...'
        if len(lib['License']) > 25
        else lib['License']
    )
    print(f"{lib['Package']:<25} {lib['Version']:<15} {lic_display:<25}")
  print('=' * 65)



if __name__ == "__main__":
    main()
