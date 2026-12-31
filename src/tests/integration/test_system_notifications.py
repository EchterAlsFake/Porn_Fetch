"""Offline OS notification tests using Qt timers and the real file watcher."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDeadlineTimer, QFileSystemWatcher, QSettings, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QSignalSpy, QTest

from src.backend.config import SettingsManager
from src.backend.system_notifications import SystemNotifications


class SystemNotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = SettingsManager(QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat))
        self.directory = self.root / "private"
        self.request = self.directory / "notifications-request.json"
        self.state = self.directory / "notifications-state.json"
        self.current_state = self.enterContext(patch.object(self.app, "applicationState", return_value=Qt.ApplicationInactive))

    def mobile(self, platform="android"):
        if platform == "ios":
            self.directory = self.root / "Library/Caches/PornFetchNotifications"
            self.request = self.directory / self.request.name
            self.state = self.directory / self.state.name
        with (
            patch("sys.platform", platform),
            patch.object(Path, "home", return_value=self.root),
            patch.dict(os.environ, ANDROID_PRIVATE=str(self.directory)),
        ):
            notifier = SystemNotifications(self.settings)
        self.addCleanup(notifier.close)
        return notifier

    def consume(self, action):
        deadline = QDeadlineTimer(1000)
        while not self.request.is_file():
            if deadline.hasExpired():
                self.fail(f"Missing {action} command")
            QTest.qWait(10)
        value = json.loads(self.request.read_bytes())
        self.assertEqual(value["action"], action)
        self.request.unlink()
        return value

    def test_slow_reader_never_loses_enable_to_status_or_settings(self):
        notifier = self.mobile()
        self.assertFalse(self.request.exists())
        self.settings.system_notifications = True
        for _ in range(10):
            notifier._application_state_changed(Qt.ApplicationActive)
        notifier.open_settings()
        self.consume("enable")
        self.consume("status")
        self.consume("settings")
        self.app.processEvents()
        self.assertFalse(self.request.exists())

    def test_ios_preserves_outstanding_command_and_cancels_unsent_opt_in(self):
        self.settings.system_notifications = True
        notifier = self.mobile("ios")
        self.settings.system_notifications = False
        self.settings.system_notifications = True
        self.settings.system_notifications = False
        self.consume("status")
        self.consume("disable")
        self.app.processEvents()
        self.assertFalse(self.request.exists())
        self.assertIn("off", notifier.status)

    def test_ios_restart_discards_old_request_and_status_even_when_disabled(self):
        first = self.mobile("ios")
        first.open_settings()
        request = json.loads(self.request.read_bytes())
        self.assertEqual(request["session"], self.app.property("pfNotificationSession"))
        first.close()
        self.state.write_text(json.dumps(dict(request, state="allowed")))
        second = self.mobile("ios")
        self.assertFalse(self.request.exists())
        self.assertNotEqual(request["session"], self.app.property("pfNotificationSession"))
        self.settings.system_notifications = True
        current = self.consume("enable")
        self.assertNotEqual(current["session"], request["session"])
        second.refresh()
        self.assertIn("unavailable", second.status)

    def test_ios_permission_and_failure_states_are_bound_to_the_command(self):
        notifier = self.mobile("ios")
        self.settings.system_notifications = True
        request = self.consume("enable")
        self.state.write_text(json.dumps(dict(request, state="quiet")))
        notifier.refresh()
        self.assertIn("quietly", notifier.status)
        notifier.open_settings()
        next_request = self.consume("settings")
        self.assertNotEqual(next_request["id"], request["id"])
        self.state.write_text(json.dumps(dict(request, state="allowed")))
        notifier.refresh()
        self.assertIn("unavailable", notifier.status)
        self.state.write_text(json.dumps(dict(next_request, state="unavailable")))
        notifier.refresh()
        self.assertIn("unavailable", notifier.status)

    def test_ios_rearms_the_directory_watcher_after_eviction(self):
        notifier = self.mobile("ios")
        self.directory.rmdir()
        QTest.qWait(50)
        notifier._application_state_changed(Qt.ApplicationActive)
        watcher = notifier.findChild(QFileSystemWatcher)
        self.assertIn(str(self.directory), watcher.directories())
        self.settings.system_notifications = True
        request = self.consume("enable")
        # macOS coalesces file events. Wait for the restored watch to fire.
        changed = QSignalSpy(watcher.directoryChanged)
        self.state.write_text(json.dumps(dict(request, state="allowed")))
        self.assertTrue(changed.count() or changed.wait(2500))
        self.assertIn("enabled", notifier.status)

    def test_ios_watch_registration_retried_on_return(self):
        with patch.object(QFileSystemWatcher, "addPath", return_value=False):
            notifier = self.mobile("ios")
            self.settings.system_notifications = True
            self.assertFalse(self.request.exists())
        notifier._application_state_changed(Qt.ApplicationActive)
        self.consume("enable")

    def test_batch_has_one_deadline_and_failure_wins(self):
        notifier = self.mobile()
        self.settings.system_notifications = True
        self.consume("enable")
        notifier._timer.setInterval(120)
        notifier.request("failed")
        timer_id = notifier._timer.timerId()
        self.assertTrue(notifier._timer.isActive())
        notifier.request("completed")
        self.assertEqual(notifier._timer.timerId(), timer_id)
        self.assertIn("attention", self.consume("notify")["message"])
        notifier.request("completed")
        self.assertIn("finished", self.consume("notify")["message"])

    def test_foreground_discards_timed_and_queued_alerts(self):
        notifier = self.mobile()
        self.settings.system_notifications = True
        notifier.request("failed")
        notifier._deliver()  # Still waiting for enable to be consumed.
        notifier.request("completed")
        self.current_state.return_value = Qt.ApplicationActive
        notifier._application_state_changed(Qt.ApplicationActive)
        notifier.request("failed")
        self.assertFalse(notifier._timer.isActive())
        self.current_state.return_value = Qt.ApplicationInactive
        self.consume("enable")
        self.consume("status")
        notifier._deliver()
        self.assertFalse(self.request.exists())

    def test_opt_out_cancels_queued_alerts(self):
        notifier = self.mobile()
        self.settings.system_notifications = True
        notifier.request("failed")
        notifier._deliver()
        self.settings.system_notifications = False
        self.consume("enable")
        self.consume("disable")
        self.assertFalse(notifier._timer.isActive())

    def test_stalled_reader_overrides_cached_permission_without_overwriting_request(self):
        self.directory.mkdir()
        self.state.write_text('{"state":"allowed"}')
        with patch("src.backend.system_notifications.ACK_TIMEOUT_MS", 40):
            notifier = self.mobile()
        self.settings.system_notifications = True
        self.assertIn("enabled", notifier.status)
        notifier.open_settings()
        notifier.request("failed")
        notifier._deliver()
        self.assertTrue(QSignalSpy(notifier.changed).wait(1000))
        self.assertIn("unavailable", notifier.status)
        self.consume("enable")
        self.consume("settings")
        self.state.write_text('{"state":"denied"}')
        notifier.refresh()
        self.assertIn("blocked", notifier.status)
        self.assertFalse(self.request.exists())

    def test_writer_failure_does_not_break_opt_in_or_repeat_status_change(self):
        self.directory.mkdir()
        self.state.write_text('{"state":"allowed"}')
        notifier = self.mobile()
        spy = QSignalSpy(notifier.changed)
        with patch.object(Path, "write_text", side_effect=PermissionError):
            self.settings.system_notifications = True
        self.assertIn("unavailable", notifier.status)
        self.assertEqual(spy.count(), 1)
        self.assertFalse(self.request.exists())

    def test_directory_and_watch_failures_leave_activity_available(self):
        self.settings.system_notifications = True
        self.directory.touch()
        self.assertIn("unavailable", self.mobile().status)
        self.directory.unlink()
        with patch.object(QFileSystemWatcher, "addPath", return_value=False):
            notifier = self.mobile()
        notifier.open_settings()
        notifier.request("completed")
        self.assertIn("unavailable", notifier.status)
        self.assertFalse(self.request.exists())
        self.assertFalse(notifier._timer.isActive())

    def test_invalid_state_recovers_and_unchanged_files_are_not_reparsed(self):
        notifier = self.mobile()
        self.settings.system_notifications = True
        spy = QSignalSpy(notifier.changed)
        for value in (b'{', b'[]', b'{}', b'{"state":[]}', b'{"state":"available"}', b'{"state":null}'):
            self.state.write_bytes(value)
            notifier.refresh()
            self.assertIn("unavailable", notifier.status)
        self.assertEqual(spy.count(), 0)
        self.state.write_text('{"state":"allowed"}')
        self.assertTrue(spy.wait(1000))
        self.assertIn("enabled", notifier.status)
        with patch.object(Path, "read_bytes", side_effect=AssertionError("Unnecessary state read")):
            notifier.refresh()
        self.state.write_text('{"state":"allowed"}')
        notifier.refresh()
        self.assertEqual(spy.count(), 1)
        self.state.write_text('{"state":"denied"}')
        notifier.refresh()
        self.assertIn("blocked", notifier.status)
        self.assertEqual(spy.count(), 2)

    def test_close_rejects_late_requests_and_releases_watches(self):
        notifier = self.mobile()
        self.settings.system_notifications = True
        notifier.request("failed")
        notifier.open_settings()
        watcher = notifier.findChild(QFileSystemWatcher)
        notifier.close()
        notifier.close()
        self.assertFalse(watcher.directories())
        self.consume("enable")
        self.settings.system_notifications = False
        self.settings.system_notifications = True
        notifier.request("completed")
        notifier._application_state_changed(Qt.ApplicationActive)
        notifier.open_settings()
        notifier.refresh()
        self.assertFalse(self.request.exists())
        self.assertFalse(notifier._timer.isActive())

    def test_desktop_skips_watcher_and_shows_only_generic_inactive_messages(self):
        with patch("sys.platform", "linux"), patch.object(SystemNotifications, "_setup_tray"):
            notifier = SystemNotifications(self.settings)
        self.addCleanup(notifier.close)
        self.assertIsNone(notifier.findChild(QFileSystemWatcher))
        tray = notifier._tray = Mock()
        self.settings.system_notifications = True
        tray.setVisible.assert_called_once_with(True)
        notifier.request("completed")
        self.current_state.return_value = Qt.ApplicationActive
        notifier._deliver()
        tray.showMessage.assert_not_called()
        self.current_state.return_value = Qt.ApplicationInactive
        notifier.request("failed")
        notifier._deliver()
        self.assertIn("attention", tray.showMessage.call_args.args[1])
        notifier.close()
        tray.hide.assert_called_once()
