"""QML objects must be destroyed before their Python context providers."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QSettings, QUrl, qVersion
from PySide6.QtQml import QQmlApplicationEngine
from shiboken6 import isValid

from src.backend.config import SettingsManager
from src.backend.qml_lifecycle import destroy_qml_engine
from src.tests.integration.settings_support import _app

ROOT = Path(__file__).resolve().parents[3]


class QmlLifecycleTests(unittest.TestCase):
    def test_windows_restart_preserves_executable_and_script_paths_with_spaces(self):
        from src.backend import application_startup as application

        for packaged, executable, entry in (
            (True, r"C:\Program Files\Porn Fetch\Porn Fetch.exe", "Porn Fetch.exe"),
            (False, r"C:\Python 3\python.exe", r"C:\Porn Fetch\main.py"),
        ):
            with self.subTest(packaged=packaged), patch.object(application, "_packaged_resources", packaged), \
                    patch.object(sys, "executable", executable), patch.object(sys, "platform", "win32"), \
                    patch.object(sys, "argv", [entry, "--test"]), patch.object(subprocess, "Popen") as launch, \
                    patch.object(os, "execv") as replace:
                application._relaunch_application()
                launch.assert_called_once_with([executable, "--test"] if packaged else [executable, entry, "--test"])
                replace.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux desktop source launcher")
    def test_fresh_source_run_isolates_state_and_keeps_home_for_browser_sign_in(self):
        script = """
import os, runpy, sys
from pathlib import Path
from types import SimpleNamespace
home = Path.home()
sys.argv = ['main.py', '--fresh']
def check_launch():
    assert Path(sys.argv[0]).is_file() and '--fresh' not in sys.argv
sys.modules['src.backend.application_startup'] = SimpleNamespace(main=check_launch)
runpy.run_path('main.py', run_name='__main__')
from PySide6.QtCore import QStandardPaths
from src.backend.config import TEMP_DIRECTORY, app_settings
from src.shared.paths import shared_data_dir
profile = Path.cwd()
assert profile.parent == home and profile.name.startswith('PornFetch-test-')
assert Path.home() == home and os.path.expanduser('~') == str(home)
assert Path(app_settings._settings.fileName()).is_relative_to(profile)
assert TEMP_DIRECTORY.is_relative_to(profile)
assert shared_data_dir().is_relative_to(profile)
assert Path(QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)) == profile / 'Downloads'
assert not app_settings.setup_completed
"""
        with tempfile.TemporaryDirectory() as directory:
            # Exercise the Linux launcher's own isolation, without the test-only INI.
            env = dict(os.environ, HOME=directory)
            env.pop("PORN_FETCH_TEST_ENV", None)
            result = subprocess.run([sys.executable, "-c", script], cwd=ROOT,
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(sys.platform == "linux" and os.environ.get("WAYLAND_DISPLAY")
                         and qVersion() == "6.12.0", "requires a native Wayland session and Qt 6.12.0")
    def test_wayland_fullscreen_during_startup_avoids_native_swipe_callback(self):
        script = """
import os
import sys
from PySide6.QtCore import QTimer
sys.argv = ["main.py", "--smoke-test"]
from src.backend import application_startup as application
gui = application.initialize_gui()
assert gui.app.platformName().startswith("wayland")
assert "test_existing_entry" in os.environ["QT_WAYLAND_DISABLED_INTERFACES"].split(",")
gui.splash.splash_window.showFullScreen()
gui.app.processEvents()
def opened(window, url):
    if url.fileName() == "Main.qml":
        window.showMaximized()
        QTimer.singleShot(0, window.showFullScreen)
gui.engine.objectCreated.connect(opened)
application.main(gui)
"""
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, QT_QPA_PLATFORM="wayland", WAYLAND_DEBUG="client",
                       QT_WAYLAND_DISABLED_INTERFACES="test_existing_entry",
                       XDG_CONFIG_HOME=directory + "/config", XDG_DATA_HOME=directory + "/data",
                       XDG_CACHE_HOME=directory + "/cache", PORN_FETCH_LOG_DIR=directory + "/logs")
            env.pop("PORN_FETCH_TEST_ENV", None)
            run = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env,
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        self.assertIn("GUI smoke test passed", run.stdout)
        self.assertIn(".set_maximized(", run.stderr)
        self.assertGreaterEqual(run.stderr.count(".set_fullscreen("), 2)
        self.assertNotRegex(run.stderr, r'\.bind\(\d+, "zwp_pointer_gestures_v1"')

    def test_retained_engine_destroys_windows_before_context_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = QQmlApplicationEngine()
            # Both external providers and engine-owned adapters exist in production.
            settings = SettingsManager(QSettings(directory + "/settings.ini", QSettings.IniFormat))
            adapter = SettingsManager(QSettings(directory + "/adapter.ini", QSettings.IniFormat))
            adapter.setParent(engine)
            engine.rootContext().setContextProperty("appSettings", settings)
            engine.rootContext().setContextProperty("adapter", adapter)
            engine.retained_adapter = SimpleNamespace(engine=engine)
            warnings = []
            engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
            for _ in range(2):
                engine.loadData(b"""
                    import QtQuick
                    import QtQuick.Controls
                    ApplicationWindow {
                        width: 400; height: 300; visible: true
                        Label { text: appSettings.font_size + " / " + adapter.font_size }
                    }
                """, QUrl())
            roots = engine.rootObjects()
            self.assertEqual(len(roots), 2)
            provider_alive = []
            for root in roots:
                root.destroyed.connect(lambda: provider_alive.append(isValid(adapter)))
            _app.processEvents()
            destroy_qml_engine(engine)
            self.assertEqual(provider_alive, [True, True])
            self.assertFalse(isValid(engine))
            self.assertFalse(any(isValid(root) for root in roots))
            self.assertFalse(isValid(adapter))
            self.assertTrue(isValid(settings))
            self.assertEqual(warnings, [])
            # Another owner may still hold the wrapper after cleanup.
            destroy_qml_engine(engine)

    def test_destroy_handles_queued_and_already_deleted_roots(self):
        from PySide6.QtCore import QCoreApplication, QEvent

        engine = QQmlApplicationEngine()
        self.addCleanup(destroy_qml_engine, engine)
        for _ in range(2):
            engine.loadData(b"import QtQml\nQtObject {}")
        removed, pending = engine.rootObjects()
        removed.deleteLater()
        pending.deleteLater()
        QCoreApplication.sendPostedEvents(removed, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(removed))
        self.assertTrue(isValid(pending))
        destroy_qml_engine(engine)
        self.assertFalse(isValid(pending))
        self.assertFalse(isValid(engine))

    def test_real_app_close_and_smoke_exit_have_no_null_context_errors(self):
        script = """
import gc
import os
import sys
from PySide6.QtCore import QSettings, QTimer
mode, layout = sys.argv[1:]
# Select a disposable store before loading config, including for the normal close case.
sys.argv = ['main.py', '--smoke-test']
from src.backend.config import app_settings
assert app_settings._settings.format() == QSettings.IniFormat
app_settings.update_checks = False
app_settings.track_videos = False
app_settings.mark_ukraine_message_seen()
app_settings.set_error_reporting_consent(False)
sys.argv = ['main.py'] + (['--smoke-test'] if mode == 'smoke' else []) + (['--android'] if layout == 'mobile' else [])
from src.backend import application_startup as application
gui = application.initialize_gui()
assert os.environ.get('QML_DISABLE_DISK_CACHE') == '1'
from unittest.mock import patch
from base_api import BaseCore
from curl_cffi.requests import AsyncSession
if mode in ('close', 'early'):
    def window_created(window, url):
        if url.fileName() in ("Main.qml", "AndroidMain.qml"):
            if mode == 'early':
                # Close while engine.load is still running, before QtAsyncio starts.
                window.close()
                window.close()
            else:
                QTimer.singleShot(500, window.close)
    gui.engine.objectCreated.connect(window_created)
    QTimer.singleShot(15000, gui.app.quit)
with patch.object(BaseCore, 'request', side_effect=AssertionError('Unexpected HTTP')) as core_request, \\
     patch.object(AsyncSession, 'request', side_effect=AssertionError('Unexpected HTTP')) as session_request:
    application.main(gui)
    core_request.assert_not_called()
    session_request.assert_not_called()
assert gui.engine is None
assert gui.splash is None
gc.collect()
print('Clean application exit')
"""
        for mode in ("smoke", "close", "early"):
            for layout in ("desktop", "mobile"):
                with self.subTest(mode=mode, layout=layout), tempfile.TemporaryDirectory() as directory:
                    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                               XDG_CONFIG_HOME=directory + "/config", XDG_DATA_HOME=directory + "/data",
                               XDG_CACHE_HOME=directory + "/cache")
                    env.pop("PORN_FETCH_TEST_ENV", None)
                    env.pop("QML_DISABLE_DISK_CACHE", None)
                    result = subprocess.run([sys.executable, "-c", script, mode, layout], cwd=ROOT,
                                            env=env, capture_output=True, text=True, timeout=30)
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode, 0, output)
                    self.assertIn("Clean application exit", result.stdout)
                    self.assertNotIn("TypeError:", output)
                    self.assertNotIn("ReferenceError:", output)
                    if mode != "smoke":
                        self.assertEqual(output.count("Application teardown finished."), 1)
                        self.assertNotIn("no running event loop", output)
                        self.assertNotIn("was never awaited", output)
