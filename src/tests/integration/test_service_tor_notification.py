"""Offline GUI regression: service Tor failures are visible and independently switchable."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import SIGNAL, QCoreApplication, QEvent, QObject, QSettings, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtTest import QSignalSpy

from src.backend.config import SettingsManager
from src.backend.tor_status import TorStatus
from src.shared import service_transport
from src.shared.tor_runtime import TorBinaryMissing, TorRuntime, runtime
from src.tests.integration.settings_support import _app

UI_DIR = Path(__file__).resolve().parents[2] / "frontend/UI"


class ServiceTorNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.settings = SettingsManager(QSettings(str(Path(self.temporary.name) / "settings.ini"), QSettings.Format.IniFormat))
        self.settings.service_transport = "tor"
        self.settings.proxy = "socks5h://127.0.0.1:9999"
        self.previous_progress = runtime.progress
        self.previous_listener = service_transport.failure_listener
        self.adapter = TorStatus()
        self.addCleanup(self.restore_callbacks)

    def restore_callbacks(self):
        service_transport.failure_listener = self.previous_listener
        runtime.progress = self.previous_progress

    @staticmethod
    def dispose_backend(backend):
        # Destroy child file watchers and timers on the Qt thread. Otherwise
        # cyclic GC can release their socket notifiers inside a later worker.
        backend.deleteLater()
        QCoreApplication.sendPostedEvents(backend, QEvent.Type.DeferredDelete)

    def test_android_without_marker_still_handles_tor_changes_from_qt(self):
        from src.backend import application
        from src.backend.account_diagnostics import make_account_backend

        backend = make_account_backend()
        self.addCleanup(backend._test_vault_directory.cleanup)
        self.addCleanup(self.dispose_backend, backend)
        with patch.dict(os.environ, ANDROID_PRIVATE=self.temporary.name), \
                patch.object(application, "_native_android", True), \
                patch.object(application, "app_settings", self.settings), \
                patch("PySide6.QtNetwork.QNetworkInformation") as network:
            backend.bind_runtime_settings()
            backend._wake_timer.stop()
            info = network.instance.return_value
            info.transportMediumChanged.connect.assert_called_once_with(backend._android_network_changed)
            info.reachabilityChanged.connect.assert_called_once_with(backend._android_network_changed)

    def test_android_default_network_change_invalidates_tor_and_protected_media(self):
        from src.backend import application
        from src.backend.account_diagnostics import make_account_backend

        backend = make_account_backend()
        self.addCleanup(backend._test_vault_directory.cleanup)
        self.addCleanup(self.dispose_backend, backend)
        marker = Path(self.temporary.name) / "default-network.signal"
        with patch.dict(os.environ, ANDROID_PRIVATE=self.temporary.name), \
                patch.object(application, "_native_android", True), \
                patch.object(application, "app_settings", self.settings), \
                patch.object(backend, "_change_route") as refresh, \
                patch.object(runtime, "network_changed") as reconnect:
            self.assertFalse(backend._watch_android_network())  # Earlier APK without the bridge.
            marker.touch()
            self.assertTrue(backend._watch_android_network())
            changed = QSignalSpy(backend._network_watcher.fileChanged)
            marker.touch()
            self.assertTrue(changed.count() or changed.wait(2000))
            reconnect.assert_called()
            refresh.assert_not_called()  # Tor for services only.
            self.settings.service_transport = "tor_all"
            reconnect.reset_mock()
            backend._android_network_changed()
            reconnect.assert_called_once()
            refresh.assert_called_once()
            backend._is_shutting_down = True
            backend._android_network_changed()
            reconnect.assert_called_once()
            refresh.assert_called_once()
            backend._network_watcher.removePath(str(marker))

    def test_ios_network_change_and_wake_reconnect_only_selected_routes(self):
        from src.backend import application
        from src.backend.account_diagnostics import make_account_backend

        backend = make_account_backend()
        self.addCleanup(backend._test_vault_directory.cleanup)
        self.addCleanup(self.dispose_backend, backend)
        self.settings.require_protected_connection = False
        with patch.object(application, "is_ios", True), \
                patch.object(application, "app_settings", self.settings), \
                patch.object(backend, "_change_route") as refresh, \
                patch.object(runtime, "network_changed") as reconnect, \
                patch.object(runtime, "stop"):
            backend.connectionChanged()
            reconnect.assert_called_once()
            refresh.assert_not_called()  # Services only.
            self.settings.service_transport = "tor_all"
            reconnect.reset_mock()
            backend._last_tick = 0
            backend._check_wake()
            reconnect.assert_called_once()
            refresh.assert_called_once()
            reconnect.reset_mock()
            refresh.reset_mock()
            self.settings.service_transport = "direct"
            backend.connectionChanged()
            reconnect.assert_not_called()
            refresh.assert_not_called()

    def close_engine(self, engine):
        for window in engine.rootObjects():
            window.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        _app.processEvents()

    def test_mobile_dialog_opens_from_worker_and_disables_only_service_tor(self):
        engine = QQmlApplicationEngine()
        self.addCleanup(self.close_engine, engine)
        engine.rootContext().setContextProperty("torStatus", self.adapter)
        engine.rootContext().setContextProperty("appSettings", self.settings)
        engine.loadData(b"""
            import QtQuick
            import QtQuick.Controls
            ApplicationWindow {
                width: 375; height: 667; visible: true
                ServiceTorFailureDialog {}
            }
        """, QUrl.fromLocalFile(str(UI_DIR / "ServiceTorNoticeTest.qml")))
        self.assertTrue(engine.rootObjects())
        window = engine.rootObjects()[0]
        dialog = window.findChild(QObject, "serviceTorFailureDialog")
        button = window.findChild(QObject, "disableServiceTorButton")
        opened = QSignalSpy(dialog, SIGNAL("opened()"))
        closed = QSignalSpy(dialog, SIGNAL("closed()"))
        self.assertFalse(dialog.property("visible"))
        message = service_transport.service_failure_message("connection")
        asyncio.run(asyncio.to_thread(self.adapter.failureReceived.emit, message))
        self.assertTrue(opened.count() or opened.wait(2000), "Tor failure dialog did not finish opening")
        self.assertTrue(dialog.property("visible"))
        self.assertIn("third-party websites", dialog.property("message"))
        self.assertLessEqual(dialog.property("width"), 375 - 32)
        self.assertLessEqual(dialog.property("height"), 667 - 32)
        with patch.object(runtime, "stop"):
            button.clicked.emit()
        self.assertTrue(closed.count() or closed.wait(2000), "Tor failure dialog did not finish closing")
        self.assertEqual(self.settings.service_transport, "direct")
        self.assertEqual(self.settings.proxy, "socks5h://127.0.0.1:9999")
        self.assertFalse(dialog.property("visible"))
        self.adapter.failureReceived.emit(message)
        _app.processEvents()
        self.assertFalse(dialog.property("visible"))

    def test_retries_do_not_stack_identical_notices(self):
        messages = []
        self.adapter.failure.connect(messages.append)
        with patch("src.backend.tor_status.time.monotonic", return_value=10):
            self.adapter.failureReceived.emit("service unreachable")
            self.adapter.failureReceived.emit("service unreachable")
        self.assertEqual(messages, ["service unreachable"])
        with patch("src.backend.tor_status.time.monotonic", return_value=71):
            self.adapter.failureReceived.emit("service unreachable")
        self.assertEqual(len(messages), 2)

    def test_missing_runtime_notifies_without_a_service_request(self):
        self.settings.service_transport = "tor_all"
        engine = QQmlApplicationEngine()
        self.addCleanup(self.close_engine, engine)
        engine.rootContext().setContextProperty("torStatus", self.adapter)
        engine.rootContext().setContextProperty("appSettings", self.settings)
        engine.loadData(b"""
            import QtQuick
            import QtQuick.Controls
            ApplicationWindow {
                width: 375; height: 667; visible: true
                ServiceTorFailureDialog {}
            }
        """, QUrl.fromLocalFile(str(UI_DIR / "MissingTorTest.qml")))
        self.assertTrue(engine.rootObjects())
        window = engine.rootObjects()[0]
        dialog = window.findChild(QObject, "serviceTorFailureDialog")
        opened = QSignalSpy(dialog, SIGNAL("opened()"))
        missing = TorRuntime(binary=Path(self.temporary.name) / "missing-tor", progress=self.adapter.received.emit)
        with self.assertRaises(TorBinaryMissing):
            asyncio.run(asyncio.to_thread(missing.ensure_ready))
        self.assertTrue(opened.count() or opened.wait(2000), "Missing Tor executable was not reported")
        self.assertTrue(dialog.property("visible"))
        self.assertIn("Tor executable could not be found", dialog.property("message"))
        self.assertIn("PORNFETCH_TOR_BINARY", self.adapter.text)
        self.assertIn("No direct connection was attempted", dialog.property("message"))
