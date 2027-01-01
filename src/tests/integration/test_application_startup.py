"""Launcher flags and imports must work without a running GUI."""

import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.backend.application_startup import _install_runtime_diagnostic, main
from src.shared.version import __version__

ROOT = Path(__file__).resolve().parents[3]


class ServiceStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_updates_and_services_share_the_startup_gate(self):
        from src.backend import application
        from src.tests.support.backend import make_test_backend

        backend = make_test_backend()
        backend._license_bridge = Mock()
        backend.database_bridge = Mock()
        backend.creator_bridge = Mock()
        settings = SimpleNamespace(smoke_test=False, setup_completed=False, network_choice_pending=False)
        with (patch.object(application, "app_settings", settings),
              patch.object(application, "is_mobile", True),
              patch.object(application.clients, "schedule_retired_session_cleanup"),
              patch.object(backend, "_start_update_check") as check):
            for smoke, setup, pending in ((False, False, False), (False, True, True), (True, True, False)):
                settings.smoke_test, settings.setup_completed, settings.network_choice_pending = smoke, setup, pending
                backend.check_for_updates()
                backend.check_for_updates_background()
                backend.start_configured_services()
                self.assertFalse(backend._services_started)
                self.assertFalse(backend._update_check_manual)
                self.assertFalse(backend._update_check_requested)
                check.assert_not_called()
            settings.smoke_test = False
            with patch.object(application.asyncio, "get_running_loop", side_effect=RuntimeError):
                backend.start_configured_services()
                backend.check_for_updates_background()
                self.assertFalse(backend._services_started)
                self.assertTrue(backend._update_check_requested)
            backend.start_configured_services()
            backend.start_configured_services()
            for service in (backend._license_bridge, backend.database_bridge, backend.creator_bridge):
                service.start.assert_called_once_with()
            check.assert_called_once_with()
            self.assertFalse(backend._update_check_manual)


class ApplicationStartupTests(unittest.TestCase):
    def run_isolated(self, *args):
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, HOME=root, XDG_CONFIG_HOME=root, XDG_CACHE_HOME=root,
                       XDG_DATA_HOME=root, PORN_FETCH_LOG_DIR=root, QT_QPA_PLATFORM="offscreen")
            env.pop("PORN_FETCH_TEST_ENV", None)
            proc = subprocess.run([sys.executable, *args], cwd=ROOT, env=env, text=True,
                                  capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        return proc.stdout

    def test_import_never_creates_application(self):
        self.run_isolated("-c", """
from src.backend.application import Backend
from PySide6.QtCore import QCoreApplication
assert QCoreApplication.instance() is None
""")

    def test_splash_failure_releases_retained_window_and_engine(self):
        self.run_isolated("-c", """
import sys
from unittest.mock import patch
from shiboken6 import isValid
sys.argv = ["main.py", "--smoke-test"]
from src.backend.application_startup import main
from src.backend.splashscreen import SplashController

retained = []
def fail(splash, message):
    retained.extend([splash.engine, splash.splash_window])
    raise RuntimeError("Splash failed")

with patch.object(SplashController, "showMessage", fail):
    try:
        main()
    except RuntimeError as error:
        assert str(error) == "Splash failed", error
    else:
        raise AssertionError("Startup failure was suppressed")
assert len(retained) == 2 and not any(map(isValid, retained))
""")

    def test_smoke_rejects_qml_errors_during_destruction(self):
        output = self.run_isolated("-c", """
import sys
from PySide6.QtCore import QUrl
from shiboken6 import isValid
sys.argv = ["main.py", "--smoke-test"]
from src.backend.application_startup import initialize_gui, main
gui = initialize_gui()
engine = gui.engine
engine.loadData(b'''
    import QtQml
    QtObject {
        Component.onDestruction: { throw new Error("teardown-only diagnostic") }
    }
''', QUrl("qrc:/TeardownCheck.qml"))
try:
    main(gui)
except RuntimeError as error:
    assert "teardown-only diagnostic" in str(error), error
    assert not isValid(engine) and gui.engine is None and gui.splash is None
else:
    raise AssertionError("Smoke test ignored the destruction error")
""")
        self.assertNotIn("GUI smoke test passed", output)

    def test_window_deactivation_during_teardown_does_not_call_navigation_history(self):
        self.run_isolated("-c", """
import sys
from unittest.mock import patch
sys.argv = ["main.py", "--smoke-test"]
from PySide6.QtCore import QCoreApplication, QEvent
from src.backend import application_startup as startup, qml_lifecycle
from src.frontend.navigation_gestures import NavigationGestures

gui = startup.initialize_gui()
destroy = qml_lifecycle.destroy_qml_engine
observed = []

def deactivate():
    window, gestures = next((w, g) for w in gui.engine.rootObjects()
                            if (g := w.findChild(NavigationGestures)) is not None)
    gestures.touch_blocked = False
    QCoreApplication.sendEvent(window, QEvent(QEvent.Type.WindowDeactivate))
    observed.append(gestures.touch_blocked)

def teardown(engine):
    deactivate()
    destroy(engine)

with patch.object(startup, "_run_smoke_loop", side_effect=lambda app: deactivate()), \\
     patch.object(qml_lifecycle, "destroy_qml_engine", side_effect=teardown):
    startup.main(gui)
assert observed == [True, False], observed
""")

    def test_early_runtime_diagnostic_reaches_the_window_and_hook_is_restored(self):
        self.run_isolated("-c", """
import sys
from types import SimpleNamespace
from unittest.mock import patch
sys.argv = ["main.py", "--smoke-test"]
from src.backend import application_startup as startup
previous = sys.unraisablehook
gui = startup.initialize_gui()
run_window = startup._run_window

def report_once(message):
    gui.show_progress = lambda message: None
    frame = SimpleNamespace(f_globals={"__name__": "PySide6.QtAsyncio.events"})
    trace = SimpleNamespace(tb_next=None, tb_frame=frame)
    sys.unraisablehook(SimpleNamespace(exc_type=NotImplementedError, exc_traceback=trace))
    gui.app.processEvents()

def check_window(gui, args, backend):
    center = gui.engine.rootContext().contextProperty("noticeCenter")
    assert center is backend.notifications
    assert center.entryCount == 1 and center.latest["key"] == "network-runtime"
    return run_window(gui, args, backend)

gui.show_progress = report_once
with patch.object(startup, "_run_window", side_effect=check_window) as window:
    startup.main(gui)
    window.assert_called_once()
assert sys.unraisablehook is previous
""")

    def test_version_avoids_even_importing_qt_or_provider_clients(self):
        result = self.run_isolated("-c", """
import runpy, sys
sys.argv = ["main.py", "--version"]
try:
    runpy.run_path("main.py", run_name="__main__")
except SystemExit as exit:
    assert exit.code == 0
assert "PySide6" not in sys.modules and "src.backend.clients" not in sys.modules
""")
        self.assertEqual(result.strip(), f"Porn Fetch {__version__}")

    def test_diagnostics_keeps_dependency_details_without_a_window(self):
        result = self.run_isolated("-c", """
import sys
sys.argv = ["main.py", "--diagnostics"]
from src.backend.application_startup import main
main()
from PySide6.QtCore import QCoreApplication
assert QCoreApplication.instance() is None
""")
        self.assertIn(f"Porn Fetch {__version__}", result)
        self.assertIn("Python Version:", result)
        self.assertIn("License", result)
        self.assertIn("PySide6", result)

    def test_unrelated_unraisable_errors_reach_the_previous_hook(self):
        with patch.object(sys, "unraisablehook") as fallback:
            with ExitStack() as cleanup:
                _install_runtime_diagnostic(None, cleanup)
                for kind in (ValueError, NotImplementedError):
                    error = SimpleNamespace(exc_type=kind, exc_traceback=None)
                    sys.unraisablehook(error)
                    fallback.assert_called_once_with(error)
                    fallback.reset_mock()
            self.assertIs(sys.unraisablehook, fallback)

    def test_invalid_provider_flags_stop_before_gui_startup(self):
        for args in (["--test-provider", "xvideos"], ["--test-videos", "--smoke-test"],
                     ["--test-profiles", "--test-videos"], ["--test-videos", "--test-timeout", "0"],
                     ["--test", "--test-timeout", "nan"], ["--test", "--test-timeout", "inf"]):
            with (self.subTest(args=args), patch.object(sys, "argv", ["main.py", *args]),
                  patch("src.backend.application_startup.initialize_gui") as initialize,
                  redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exit):
                main()
            self.assertEqual(exit.exception.code, 2)
            initialize.assert_not_called()

    def test_smoke_requires_the_exact_flag_and_cannot_skip_gui_validation(self):
        for args in (["--smoke"], ["--smoke-test", "--diagnostics"], ["--version", "--smoke-test"],
                     ["--smoke-test", "-v"], ["--help", "--smoke-test"], ["--smoke-test", "--test"]):
            with (self.subTest(args=args), patch.object(sys, "argv", ["main.py", *args]),
                  patch("src.backend.application_startup.initialize_gui") as initialize,
                  redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exit):
                main()
            self.assertEqual(exit.exception.code, 2)
            initialize.assert_not_called()

    def test_live_launcher_keeps_recovery_off_and_forwards_selection(self):
        self.run_isolated("-c", """
import os, sys
from pathlib import Path
from unittest.mock import patch
os.environ["PORN_FETCH_TEST_ENV"] = "1"
os.environ["QT_QUICK_BACKEND"] = "software"
sys.argv = ["main.py", "--test-videos", "--test-provider", "xvideos",
            "--test-timeout", "12", "--test-report", "results.json"]
from src.backend.application_startup import main
from src.backend.config import app_settings
with (patch.object(app_settings, "_network_choice_pending", False),
      patch("src.backend.application.Backend.bind_download_recovery") as recovery,
      patch("src.backend.application.SessionVault") as vault,
      patch("src.backend.provider_diagnostics.run_smoke_tests", return_value=1) as run):
    try:
        main()
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("Expected the diagnostic exit code")
    recovery.assert_not_called()
    vault.assert_not_called()
    run.assert_awaited_once()
    args = run.await_args.kwargs
    assert args["videos_only"] and not args["profiles_only"]
    assert args["provider"] == "xvideos" and args["timeout"] == 12
    assert args["report"] == Path("results.json")
""")
