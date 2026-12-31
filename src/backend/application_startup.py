"""Command-line dispatch and explicit GUI lifetime for desktop and mobile."""

import argparse
import asyncio
import math
import multiprocessing as mp
import os
import sys
import tempfile
from collections.abc import Callable
from contextlib import AsyncExitStack, ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from src.shared.version import __version__

if TYPE_CHECKING:
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    from src.backend.splashscreen import SplashController


_native_android = (
    sys.platform == "android" or hasattr(sys, "getandroidapilevel")
    or "ANDROID_ARGUMENT" in os.environ or "ANDROID_BOOTSTRAP" in os.environ
)
_rcc_candidate = Path(__file__).resolve().parents[1] / "frontend" / "resources.rcc"
_packaged_resources = (
    "__compiled__" in globals() or getattr(sys, "frozen", False)
    or _native_android or sys.platform == "ios"
)
is_android = _native_android or "--android" in sys.argv
is_ios = sys.platform == "ios"
is_mobile = is_android or is_ios


@dataclass
class Gui:
    app: "QGuiApplication"
    engine: "QQmlApplicationEngine | None"
    splash: "SplashController | None"
    restore_qt_logging: Callable[[], None] | None = None

    def show_progress(self, message):
        if self.splash:
            self.splash.showMessage(message)

    def finish_splash(self, main_window):
        if self.splash is not None:
            # Keep the Python controller alive until its queued slot has run.
            self.splash.destroyed.connect(self._release_splash)
            self.splash.finish_after_first_frame(main_window)

    def _release_splash(self):
        self.splash = None

    def close(self):
        from src.backend.qml_lifecycle import destroy_qml_engine

        try:
            if self.engine is not None:
                destroy_qml_engine(self.engine)
            self.engine = self.splash = None
        finally:
            if self.restore_qt_logging is not None:
                self.restore_qt_logging()
                self.restore_qt_logging = None


def initialize_gui(*, on_qml_warnings=None) -> Gui:
    """Called after argument handling, before the heavy provider imports."""
    from PySide6.QtCore import QCoreApplication, QResource, qVersion
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    from src.backend.app_icon import application_icon
    from src.backend.qt_logging import install_wayland_message_filter

    if not _packaged_resources:
        # Source runs must ignore stale .qmlc files left by release builds.
        os.environ.setdefault("QML_DISABLE_DISK_CACHE", "1")
    if not (_packaged_resources and _rcc_candidate.is_file()
            and QResource.registerResource(str(_rcc_candidate))):
        import src.frontend.UI.resources  # noqa: F401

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
    gui = Gui(app, engine, None)
    try:
        gui.restore_qt_logging = install_wayland_message_filter(app.platformName())
        if on_qml_warnings is not None:
            engine.warnings.connect(on_qml_warnings)
        from src.backend.config import app_settings
        from src.backend.ui_translation import UiTranslation
        engine.ui_translation = UiTranslation(app_settings, engine)
        engine.rootContext().setContextProperty("uiTranslation", engine.ui_translation)
        if not is_mobile:
            from src.backend.splashscreen import SplashController

            splash_qml_path = Path(__file__).resolve().parents[1] / "frontend" / "UI" / "SplashScreen.qml"
            gui.splash = SplashController(engine, str(splash_qml_path))
            gui.show_progress(QCoreApplication.translate("SplashScreen", "Importing (General)."))
        return gui
    except BaseException:
        # main() cannot run its cleanup until initialization returns.
        gui.close()
        raise


def disable_nuitka_splash():
    if "NUITKA_ONEFILE_PARENT" in os.environ:
        splash_filename = os.path.join(
            tempfile.gettempdir(),
            f"onefile_{int(os.environ['NUITKA_ONEFILE_PARENT'])}_splash_feedback.tmp"
        )
        if os.path.exists(splash_filename):
            os.unlink(splash_filename)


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


def _install_runtime_diagnostic(notifications, cleanup: ExitStack):
    """Route only unsupported QtAsyncio operations to this GUI session."""
    from shiboken6 import isValid

    previous = sys.unraisablehook

    def report(error):
        if error.exc_type is NotImplementedError:
            trace = error.exc_traceback
            while trace is not None and trace.tb_next is not None:
                trace = trace.tb_next
            if (trace is not None and trace.tb_frame.f_globals.get("__name__") == "PySide6.QtAsyncio.events"
                    and isValid(notifications)):
                notifications.networkRuntimeError.emit()
                return
        previous(error)

    def restore():
        if sys.unraisablehook is report:
            sys.unraisablehook = previous

    cleanup.callback(restore)
    sys.unraisablehook = report


def main(gui: Gui | None = None) -> None:
    mp.freeze_support()
    try:
        from rich_argparse import RichHelpFormatter
    except ImportError:
        RichHelpFormatter = argparse.HelpFormatter

    parser = argparse.ArgumentParser(
        prog=f"Porn Fetch v{__version__}",
        allow_abbrev=False,
        description="A source available Adult Archiver that respects your privacy.",
        formatter_class=RichHelpFormatter
    )

    parser.add_argument("--test", "-t", action="store_true", help="Run live provider tests in the GUI")
    parser.add_argument("--version", "-v", action="version", version=f"Porn Fetch {__version__}")
    parser.add_argument("--diagnostics", action="store_true", help="List Python and imported dependency versions and licenses")
    parser.add_argument("--smoke-test", action="store_true", help="Load bundled QML and resources offline, then exit")
    parser.add_argument("--test-profiles", action="store_true", help="Run live GUI profile metadata/playlist tests without media downloads")
    parser.add_argument("--test-profile-variants", action="store_true", help="Include localized/alias profile fixtures in live tests")
    parser.add_argument("--test-videos", action="store_true", help="Run only live single-video metadata checks")
    parser.add_argument("--test-provider", help="Limit live checks to one provider, e.g. xvideos")
    parser.add_argument("--test-timeout", type=float, metavar="SECONDS", help="Timeout per live check (videos 60, profiles 90)")
    parser.add_argument("--test-report", type=Path, metavar="FILE", help="Write live check results to a JSON file")
    parser.add_argument("--android", action="store_true", help="Preview the Android QML layout on desktop")

    # Help and version actions exit inside parse_args, before normal validation.
    if "--smoke-test" in sys.argv[1:]:
        if set(sys.argv[1:]) - {"--smoke-test", "--android"}:
            parser.error("--smoke-test can only be combined with --android")
        from src.backend.app_constants import SMOKE_WORKSPACE
        if SMOKE_WORKSPACE is None:
            parser.error("--smoke-test requires a fresh process with isolated settings")

    args = parser.parse_args()
    args.test_mode = args.test or args.test_videos or args.test_profiles or args.test_profile_variants
    if args.test_videos and (args.test_profiles or args.test_profile_variants):
        parser.error("--test-videos cannot be combined with profile checks")
    if not args.test_mode and any(v is not None for v in (args.test_provider, args.test_timeout, args.test_report)):
        parser.error("Live test options require --test, --test-videos, --test-profiles or --test-profile-variants")
    if args.test_timeout is not None and (not math.isfinite(args.test_timeout) or args.test_timeout <= 0):
        parser.error("--test-timeout must be a positive finite number")
    if args.test_provider is not None and not args.test_provider.strip():
        parser.error("--test-provider requires a provider name")
    if args.diagnostics:
        # Inspect the same set of packages as a GUI launch without creating windows.
        from src.backend import application  # noqa: F401
        print_runtime_version_info()
        return

    qml_warnings: list[str] = []

    def collect_warnings(errors):
        qml_warnings.extend(error.toString() for error in errors)

    if gui is None:
        gui = initialize_gui(on_qml_warnings=collect_warnings if args.smoke_test else None)
    elif args.smoke_test and gui.engine is not None:
        gui.engine.warnings.connect(collect_warnings)
    try:
        with ExitStack() as cleanup:
            restart = _run_gui(gui, args, parser, cleanup)
    finally:
        gui.close()
    if args.smoke_test:
        # Component.onDestruction and final binding updates can report errors.
        if qml_warnings:
            raise RuntimeError("GUI smoke test reported QML errors:\n" + "\n".join(qml_warnings))
        print("GUI smoke test passed: QML, legal notices, licensing configuration and update trust root loaded offline.")
    elif restart:
        _relaunch_application()


def _run_gui(gui, args, parser, cleanup: ExitStack):
    from PySide6.QtCore import QCoreApplication, QFile, QIODevice, QStandardPaths

    from src.backend.config import TEMP_DIRECTORY, app_settings
    from src.backend.notifications import NotificationCenter

    app, engine = gui.app, gui.engine
    # Keep early diagnostics in the same history the window will display.
    notifications = NotificationCenter(app_settings, engine)
    _install_runtime_diagnostic(notifications, cleanup)
    gui.show_progress(QCoreApplication.translate("SplashScreen", "Importing (Qt)"))
    import PySide6.QtAsyncio as QtAsyncio
    from PySide6.QtQuickControls2 import QQuickStyle

    gui.show_progress(QCoreApplication.translate("SplashScreen", "Importing (Backend)"))
    from src.backend import clients, config
    from src.backend.application import Backend
    from src.backend.license_bridge import LicenseBridge, load_production_config
    from src.backend.theme_manager import ThemeManager
    from src.database.bridge import DatabaseBridge
    from src.licensing.service import create_license_service
    from src.shared.paths import shared_data_dir

    test_mode = args.test_mode
    if test_mode and app_settings.network_choice_pending:
        parser.error("Choose a connection in Porn Fetch before running online tests.")

    # Keep these stable so Qt can locate existing settings and licenses.
    app.setOrganizationName(config.__org_name__)
    app.setApplicationName(config.__app_name__)
    app.setApplicationVersion(config.__version__)
    # The asyncio teardown decides when the process may exit. A compositor can
    # still destroy the native window without prematurely stopping QtAsyncio.
    app.setQuitOnLastWindowClosed(False)

    app_font = app.font()
    app_font.setPointSize(app_settings.font_size)
    app.setFont(app_font)

    gui.show_progress(QCoreApplication.translate("SplashScreen", "Importing (Frontend)."))
    QQuickStyle.setStyle("Material" if is_mobile else app_settings.core_style)
    theme_manager = ThemeManager(parent=engine)

    # Smoke mode never starts the asynchronous services or their normal teardown.
    # Register each resource as it becomes available, including on startup failure.
    smoke_cleanup = AsyncExitStack() if args.smoke_test else None
    if smoke_cleanup is not None:
        cleanup.callback(lambda: asyncio.run(smoke_cleanup.aclose()))
        smoke_cleanup.push_async_callback(clients.close_all_clients)
    backend_instance = Backend(parent=engine, notifications=notifications, mobile_layout=is_mobile, recover_queue=not test_mode,
                               load_saved_accounts=not test_mode)
    if is_mobile:
        app.applicationStateChanged.connect(backend_instance.lock_saved_accounts_on_suspend)

    if test_mode:
        from src.backend.provider_diagnostics import run_smoke_tests

        # An unattended run must not wait for modal dialogs.
        backend_instance.showMessage.disconnect(backend_instance.handle_message)

        async def run_diagnostics():
            try:
                return await run_smoke_tests(
                    backend=backend_instance, model=backend_instance._downloads_model,
                    profiles_only=args.test_profiles or (args.test_profile_variants and not args.test),
                    include_profile_variants=args.test_profile_variants,
                    videos_only=args.test_videos, provider=args.test_provider,
                    timeout=args.test_timeout, report=args.test_report,
                )
            finally:
                await clients.close_all_clients()

        exit_code = QtAsyncio.run(run_diagnostics(), keep_running=False)
        raise SystemExit(exit_code)

    database_bridge = DatabaseBridge(parent=engine, tracking_supported=not is_mobile)
    if smoke_cleanup is not None:
        smoke_cleanup.push_async_callback(database_bridge.close)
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
    bridge_instance = LicenseBridge(license_service, parent=engine)
    if smoke_cleanup is not None:
        smoke_cleanup.push_async_callback(bridge_instance.close)
    backend_instance.set_license_bridge(bridge_instance)
    engine.rootContext().setContextProperty("bridge", bridge_instance)
    engine.rootContext().setContextProperty("backend", backend_instance)
    engine.rootContext().setContextProperty("noticeCenter", backend_instance.notifications)
    from src.backend.system_notifications import SystemNotifications
    system_notifier = SystemNotifications(app_settings, parent=engine)
    cleanup.callback(system_notifier.close)
    backend_instance.notifications.systemRequested.connect(system_notifier.request)
    engine.rootContext().setContextProperty("systemNotifier", system_notifier)
    engine.rootContext().setContextProperty("databaseBridge", database_bridge)
    engine.rootContext().setContextProperty("themeManager", theme_manager)
    engine.rootContext().setContextProperty("appSettings", app_settings)
    from src.backend.tor_status import TorStatus
    tor_status = TorStatus(parent=engine)
    engine.rootContext().setContextProperty("torStatus", tor_status)
    if _native_android and not args.smoke_test and (private := os.environ.get("ANDROID_PRIVATE")):
        from src.backend.android_install_results import AndroidInstallResults
        installer = AndroidInstallResults(Path(private), parent=engine)
        installer.installResult.connect(backend_instance.updateStatus)
        installer.installOutcome.connect(backend_instance.auto_updater.outcome)
        installer.start()
    if not is_mobile:
        from src.backend.live_status import LiveStatus
        backend_instance.live_status = LiveStatus(backend_instance, clients.config)
        app_settings.mediaRouteChanged.connect(backend_instance.live_status.refresh_route)
        engine.rootContext().setContextProperty("liveStatus", backend_instance.live_status)
    engine.rootContext().setContextProperty("androidLayout", is_mobile)
    from src.backend.android_bridge import AndroidDisplay
    display_geometry = AndroidDisplay(os.environ.get("ANDROID_PRIVATE", "") if is_android else "", parent=engine)
    cleanup.callback(display_geometry.close)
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

    gui.show_progress(QCoreApplication.translate("SplashScreen", "Loading Window..."))

    return _run_window(gui, args, backend_instance)


def _run_smoke_loop(app):
    """Only our timer completing the startup window constitutes a clean exit."""
    from PySide6.QtCore import QTimer

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(app.quit)
    timer.start(250)
    try:
        status = app.exec()
        if status:
            raise SystemExit(status)
        if timer.isActive():
            raise RuntimeError("GUI smoke test exited before the startup timer completed")
    finally:
        timer.stop()


def _run_window(gui, args, backend_instance):
    import PySide6.QtAsyncio as QtAsyncio
    from PySide6.QtCore import QFile, QUrl
    from shiboken6 import isValid

    from src.backend.license_bridge import load_production_config

    app, engine = gui.app, gui.engine
    qml_file = Path(__file__).resolve().parents[1] / "frontend" / "UI" / (
        "AndroidMain.qml" if is_mobile else "Main.qml"
    )

    if args.smoke_test:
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

    if not window_roots:
        print("Failed to load QML file.")
        sys.exit(-1)

    from src.frontend.navigation_gestures import NavigationGestures

    window = window_roots[0]
    gestures = NavigationGestures(window)
    try:
        gui.finish_splash(window)
        disable_nuitka_splash()

        if args.smoke_test:
            # Only Qt runs here; asynchronous network, licensing and database startup is deferred below.
            for root in window_roots:
                root.setProperty("safeToClose", True)
            _run_smoke_loop(app)
            return

        async def start_async_services() -> None:
            # This coroutine is first advanced by QtAsyncio after its loop is
            # running. QML loading alone is not a safe asyncio startup boundary.
            backend_instance.start_configured_services()

        QtAsyncio.run(start_async_services(), handle_sigint=True)
        return backend_instance._restart_requested
    finally:
        # Cocoa may deliver WindowDeactivate while deleting a window, after
        # the QML navigation item's methods have disappeared.
        if isValid(window) and isValid(gestures):
            window.removeEventFilter(gestures)


def print_runtime_version_info():
    from importlib.metadata import PackageNotFoundError, distribution, packages_distributions

    print(f"Porn Fetch {__version__}")
    print(f"Python Interpreter: {sys.executable}")
    print(f"Python Version:     {sys.version.split()[0]}\n")
    print(f"{'Package':<25} {'Version':<15} License")
    print("=" * 65)
    packages = packages_distributions()
    roots = {mod.partition(".")[0] for mod in sys.modules}
    names = {name for root in roots for name in packages.get(root, ())}
    for name in sorted(names, key=str.casefold):
        try:
            package = distribution(name)
        except PackageNotFoundError:
            continue
        meta = package.metadata
        license_name = meta.get("License-Expression") or meta.get("License") or "Unknown"
        print(f"{name:<25} {package.version:<15} {' '.join(license_name.split())[:80]}")
