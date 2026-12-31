"""Desktop splash loading, screen selection and Qt Quick handoff."""
import gc
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"

from PySide6.QtCore import QEvent, QRect
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QSignalSpy
from shiboken6 import isValid

from src.backend import splashscreen
from src.backend.application_startup import Gui
from src.backend.qml_lifecycle import destroy_qml_engine
from src.backend.splashscreen import SplashController
from src.frontend.UI import resources  # noqa: F401 - register the splash logo

SPLASH = str(Path(__file__).resolve().parents[2] / "frontend/UI/SplashScreen.qml")


class SplashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.engine = QQmlApplicationEngine()
        self.addCleanup(destroy_qml_engine, self.engine)

    def test_only_new_window_is_positioned_shown_and_released(self):
        self.engine.loadData(b'import QtQuick\nWindow { visible: true; width: 120; height: 100 }')
        original = self.engine.rootObjects()[0]
        visibility = []
        self.engine.objectCreated.connect(lambda window, url: visibility.append(window.isVisible()))
        splash = SplashController(self.engine, SPLASH)
        window = splash.splash_window
        assert window is not None
        self.assertEqual(visibility, [False])
        self.assertTrue(window.isVisible())
        splash.showMessage("Loading test window")
        self.engine.retranslate()
        self.assertEqual(window.property("message"), "Loading test window")
        splash.finish()
        splash.finish()
        self.assertFalse(window.isVisible())
        self.app.sendPostedEvents(window, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(window))
        splash.finish()
        splash.showMessage("Too late")
        self.assertEqual(self.engine.rootObjects(), [original])
        self.assertTrue(original.property("visible"))

    def test_failed_or_invalid_qml_does_not_select_an_existing_window(self):
        self.engine.loadData(b'import QtQuick\nWindow { visible: true }')
        original = self.engine.rootObjects()[0]
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "NotAWindow.qml").write_text("import QtQuick\nItem {}")
            (Path(folder) / "NoMessage.qml").write_text("import QtQuick\nWindow {}")
            for name, expected in (("Missing", "one new"), ("NotAWindow", "one new"),
                                   ("NoMessage", "writable message")):
                with self.subTest(name=name):
                    path = Path(folder) / f"{name}.qml"
                    with self.assertRaisesRegex(RuntimeError, expected) as caught:
                        SplashController(self.engine, str(path))
                    self.assertIn(path.name, str(caught.exception))
                    self.assertTrue(original.property("visible"))

    def test_compact_screen_and_negative_monitor_offset(self):
        window = Mock()
        window.width.return_value = 600
        window.height.return_value = 400
        with patch.object(splashscreen, "QGuiApplication") as app:
            app.platformName.return_value = "xcb"
            app.screenAt.return_value = None
            screen = app.primaryScreen.return_value
            screen.availableGeometry.return_value = QRect(-400, 50, 400, 600)
            SplashController._position(window)
            window.setScreen.assert_called_once_with(screen)
            window.resize.assert_called_once_with(368, 400)
            window.setPosition.assert_called_once_with(-384, 150)

    def test_wayland_resizes_without_forcing_a_position(self):
        window = Mock()
        window.width.return_value = 600
        window.height.return_value = 400
        window.screen.return_value.availableGeometry.return_value = QRect(0, 0, 800, 360)
        with patch.object(splashscreen, "QGuiApplication") as app:
            app.platformName.return_value = "wayland"
            SplashController._position(window)
            window.resize.assert_called_once_with(600, 328)
            app.screenAt.assert_not_called()
            window.setScreen.assert_not_called()
            window.setPosition.assert_not_called()

    def test_first_frame_dismisses_splash_before_timeout(self):
        gui = Gui(self.app, self.engine, SplashController(self.engine, SPLASH))
        self.engine.loadData(b'import QtQuick\nWindow { width: 300; height: 200 }')
        main = self.engine.rootObjects()[-1]
        assert isinstance(main, QQuickWindow)
        gui.finish_splash(main)
        gc.collect()
        self.assertIsNotNone(gui.splash)
        window = self.engine.rootObjects()[0]
        assert isinstance(window, QQuickWindow)
        hidden = QSignalSpy(window.visibleChanged)
        frames = QSignalSpy(main.frameSwapped)
        self.assertTrue(window.isVisible())
        main.show()
        self.assertTrue(hidden.count() or hidden.wait(1500))
        self.assertGreater(frames.count(), 0)
        if isValid(window):
            self.app.sendPostedEvents(window, QEvent.Type.DeferredDelete)
        self.assertIsNone(gui.splash)
        self.assertEqual(self.engine.rootObjects(), [main])
        self.assertTrue(main.isVisible())

    def test_unrendered_main_window_uses_timeout(self):
        splash = SplashController(self.engine, SPLASH)
        window = splash.splash_window
        assert window is not None
        hidden = QSignalSpy(window.visibleChanged)
        main = QQuickWindow()
        with patch.object(splashscreen, "HANDOFF_TIMEOUT_MS", 20):
            splash.finish_after_first_frame(main)
        self.assertTrue(hidden.wait(1000))
        self.assertIsNone(splash.splash_window)
