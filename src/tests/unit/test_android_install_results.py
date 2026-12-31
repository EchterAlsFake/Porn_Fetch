"""Native installer results reach both update notification consumers."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QFileSystemWatcher, QTimer
from PySide6.QtTest import QSignalSpy

from src.backend.android_install_results import AndroidInstallResults


class AndroidInstallResultTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.result = Path(directory.name) / "install-result.json"
        self.adapter = AndroidInstallResults(self.result.parent)
        self.addCleanup(self.dispose)
        self.messages = QSignalSpy(self.adapter.installResult)
        self.outcomes = QSignalSpy(self.adapter.installOutcome)

    def dispose(self):
        self.adapter.deleteLater()
        QCoreApplication.sendPostedEvents(self.adapter, QEvent.Type.DeferredDelete)

    def publish(self, state):
        self.result.write_text(json.dumps({"state": state, "message": f"Installer {state}"}), encoding="utf-8")

    def test_startup_scan_and_later_writes_reach_both_consumers_once(self):
        self.publish("permission")
        self.adapter.start()
        self.assertEqual(self.outcomes.at(0), ["info", "Installer permission"])
        for index, state in enumerate(("confirmation", "error"), 1):
            self.publish(state)
            self.assertTrue(self.outcomes.wait(2000))
            self.assertEqual(self.outcomes.at(index), ["error" if state == "error" else "info", f"Installer {state}"])
            self.assertEqual(self.messages.at(index), [f"Installer {state}"])
            self.assertFalse(self.result.exists())
        self.app.processEvents()
        self.assertEqual(self.outcomes.count(), 3)
        self.assertEqual(self.messages.count(), 3)

    def test_malformed_results_are_consumed_once_without_notifications(self):
        for data in ("{", "null", "[]", "{}", '{"state":"error","message":null}',
                     '{"state":"error","message":"  "}', '{"state":"other","message":"unexpected"}'):
            with self.subTest(data=data), self.assertLogs("src.backend.android_install_results") as log:
                self.result.write_text(data, encoding="utf-8")
                self.adapter.consume()
                self.adapter.consume()
                self.assertEqual(len(log.records), 1)
                self.assertFalse(self.result.exists())
        self.assertEqual(self.outcomes.count(), 0)
        self.assertEqual(self.messages.count(), 0)

    def test_interrupted_read_is_retried_before_newer_result_at_startup(self):
        self.publish("permission")
        with patch.object(Path, "read_text", side_effect=OSError), self.assertLogs("src.backend.android_install_results"):
            self.adapter.consume()
        self.publish("confirmation")
        self.adapter.start()
        self.assertEqual(self.outcomes.count(), 2)
        self.assertEqual(self.outcomes.at(0), ["info", "Installer permission"])
        self.assertEqual(self.outcomes.at(1), ["info", "Installer confirmation"])

    def test_new_result_arriving_during_read_survives_cleanup(self):
        self.publish("permission")
        read = Path.read_text

        def publish_during_read(path, **kwargs):
            self.publish("confirmation")
            return read(path, **kwargs)

        with patch.object(Path, "read_text", publish_during_read):
            self.adapter.consume()
        self.assertTrue(self.result.exists())
        self.adapter.consume()
        self.assertEqual(self.outcomes.at(0), ["info", "Installer permission"])
        self.assertEqual(self.outcomes.at(1), ["info", "Installer confirmation"])

    def test_failed_watch_falls_back_to_polling_and_still_scans_at_startup(self):
        self.publish("error")
        with patch.object(QFileSystemWatcher, "addPath", return_value=False), self.assertLogs("src.backend.android_install_results"):
            self.adapter.start()
        self.assertEqual(self.outcomes.count(), 1)
        timer = self.adapter.findChild(QTimer)
        self.assertTrue(timer.isActive())
        self.publish("confirmation")
        timer.timeout.emit()
        self.assertEqual(self.outcomes.count(), 2)
