"""Offline checks for the Transfers page with a real queue and session model."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import QMetaObject, QObject, QPointF, QSettings, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from src.backend.application import Backend
from src.backend.config import SettingsManager
from src.backend.qml_lifecycle import destroy_qml_engine
from src.frontend.UI import resources  # noqa: F401
from src.tests.integration.test_download_queue import video
from src.tests.support.backend import make_test_backend
from src.tests.support.qml_helpers import UI, visual_items

_app = QGuiApplication.instance() or QGuiApplication([])


class TransferPageTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(QGuiApplication.setFont, QGuiApplication.font())
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = SettingsManager(QSettings(str(self.directory / "test.ini"), QSettings.IniFormat))
        self.enterContext(patch("src.backend.application.app_settings", self.settings))
        self.backend = make_test_backend()
        self.queue = self.backend.downloads
        self.engine = QQmlApplicationEngine()
        self.addCleanup(destroy_qml_engine, self.engine)
        self.warnings = []
        self.engine.warnings.connect(lambda messages: self.warnings.extend(m.toString() for m in messages))
        self.engine.rootContext().setContextProperty("backend", self.backend)
        self.engine.rootContext().setContextProperty("appSettings", self.settings)
        self.engine.loadData(b"""
import QtQuick
import QtQuick.Controls
ApplicationWindow {
    id: window
    visible: true
    width: 900
    height: 600
    font.pointSize: appSettings.font_size
    property int visits: 0
    DownloadManagerPage { anchors.fill: parent; onQueueRequested: window.visits++ }
}
""", QUrl.fromLocalFile(str(UI / "SessionTest.qml")))
        self.assertTrue(self.engine.rootObjects(), self.warnings)
        self.window = self.engine.rootObjects()[0]
        self.page = self.window.findChild(QQuickItem, "downloadManagerPage")
        self.view = self.page.findChild(QQuickItem, "sessionDownloadList")
        self.window.requestActivate()
        QTest.qWait(40)

    def tearDown(self):
        self.window.close()
        self.assertFalse(self.warnings, self.warnings)

    def add(self, job="job", title="Example"):
        item = video(job)
        item.title = title
        self.backend.download_manager.add_video(item)
        self.queue.set_status(job, "queued")
        QTest.qWait(25)
        self.row = self.view.property("currentItem")

    def control(self, name):
        return self.row.findChild(QQuickItem, name)

    def test_empty_stop_resume_retry_and_detach(self):
        self.assertTrue(self.view.findChild(QQuickItem, "sessionEmptyHint").isVisible())
        QMetaObject.invokeMethod(self.page.findChild(QQuickItem, "sessionQueueButton"), "clicked")
        self.assertEqual(self.window.property("visits"), 1)
        self.add()
        action = self.control("sessionActionButton")
        progress = self.control("sessionProgress")
        status = self.control("sessionStatusLabel")
        self.assertTrue(progress.property("indeterminate"))
        self.queue.set_status("job", "downloading")
        self.queue.update_progress("job", .4)
        self.assertIn("<1%", status.property("text"))
        self.queue.set_status("job", "remuxing")
        self.queue.update_progress("job", 25)
        self.assertIn("Remuxing · 25%", status.property("text"))
        self.queue.set_status("job", "finishing")
        self.assertFalse(action.isEnabled())
        self.queue.set_status("job", "waiting")
        self.assertTrue(progress.property("indeterminate"))
        self.assertNotIn("%", status.property("text"))
        self.assertEqual(action.property("text"), "Stop")
        stop = self.backend._download_stop_events["job"] = asyncio.Event()
        QMetaObject.invokeMethod(action, "clicked")
        self.assertTrue(stop.is_set())
        self.assertFalse(action.isEnabled())
        self.queue.set_status("job", "cancelled")
        started = []
        with patch.object(Backend, "download_video", lambda _, job, cleanup: started.append((job, cleanup))):
            for phase, label, cleanup in (("cancelled", "Resume", True), ("failed", "Retry", False)):
                self.queue.set_status("job", phase)
                self.page.setProperty("cleanupOnStop", cleanup)
                self.assertEqual(action.property("text"), label)
                QMetaObject.invokeMethod(action, "clicked")
            self.backend.remove_prepared("job")
            self.assertFalse(action.isVisible())
            self.assertIn("Removed from queue", status.property("text"))
            QMetaObject.invokeMethod(action, "clicked")
            self.assertEqual(started, [("job", True), ("job", False)])
            self.backend.undo_removal()
            self.assertTrue(action.isVisible())
            self.assertEqual(self.view.property("count"), 1)

    def test_failure_dialog_and_sensitive_labels_are_cleared_in_anonymous_mode(self):
        self.add(title="Private title")
        self.queue.set_status("job", "failed")
        error = self.control("sessionErrorButton")
        self.assertFalse(error.isVisible())
        self.queue.set_error("job", "", "Private failure details")
        self.assertTrue(error.isVisible())
        QMetaObject.invokeMethod(error, "clicked")
        dialog = self.window.findChild(QObject, "sessionErrorDialog")
        QTest.qWait(250)
        self.assertEqual(dialog.property("message"), "Private failure details")
        self.settings.anonymous_mode = True
        QTest.qWait(300)
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(dialog.property("message"), "")
        self.assertFalse(error.isVisible())
        self.assertFalse(any("Private" in str(item.property("text")) for item in visual_items(self.page)))

    def test_each_finished_row_reveals_its_own_file_even_after_job_id_reuse(self):
        for number in range(2):
            self.add()
            self.backend._record_result("job", self.directory / f"clip{number}.mp4", skipped=bool(number))
            self.queue.set_status("job", "completed")
            self.backend.remove_video("job")
        QTest.qWait(60)
        rows = [item for item in visual_items(self.view) if item.objectName() == "sessionDownloadRow"]
        self.assertEqual(len(rows), 2)
        revealed = []
        with patch.object(Backend, "show_in_folder", lambda _, key: revealed.append(self.backend._result_paths[key])):
            for row in sorted(rows, key=lambda item: item.property("index")):
                button = row.findChild(QQuickItem, "sessionRevealButton")
                self.assertTrue(button.isVisible())
                self.assertFalse(row.findChild(QQuickItem, "sessionActionButton").isVisible())
                QMetaObject.invokeMethod(button, "clicked")
        self.assertEqual(revealed, [self.directory / "clip0.mp4", self.directory / "clip1.mp4"])
        self.settings.anonymous_mode = True
        self.assertFalse(any(".mp4" in str(item.property("text")) for item in visual_items(self.view)))

    def test_long_metadata_and_actions_fit_short_and_narrow_windows(self):
        self.add(title="A sample " + "word" * 50)
        self.queue.set_status("job", "failed")
        self.queue.set_error("job", "example", "Sample details")
        for width, height, size in [(320, 640, 12), (320, 640, 16), (680, 320, 12), (412, 700, 16), (900, 600, 20)]:
            with self.subTest(width=width, height=height, size=size):
                self.settings.font_size = size
                self.window.resize(width, height)
                QTest.qWait(80)
                folder = self.page.findChild(QQuickItem, "sessionOutputFolderButton")
                self.assertLessEqual(folder.mapToScene(QPointF(folder.width(), 0)).x(), width)
                self.assertLessEqual(self.view.width(), width)
                row = self.view.property("currentItem")
                self.assertTrue(self.control("sessionExpandButton").isVisible())
                for name in ("sessionActionButton", "sessionErrorButton"):
                    action = self.control(name)
                    self.assertTrue(action.isVisible())
                    self.assertLessEqual(action.mapToItem(row, QPointF(action.width(), 0)).x(), row.width())
                    self.assertLessEqual(action.mapToItem(row, QPointF(0, action.height())).y(), row.height())
        self.window.resize(320, 600)
        QTest.qWait(60)
        expand = self.control("sessionExpandButton")
        height = row.height()
        QMetaObject.invokeMethod(expand, "clicked")
        QTest.qWait(80)
        self.assertGreater(row.height(), height)
        action = self.control("sessionActionButton")
        action.forceActiveFocus()
        QTest.qWait(50)
        self.assertGreaterEqual(action.mapToItem(self.view, QPointF()).y(), 0)
        self.assertLessEqual(action.mapToItem(self.view, QPointF(0, action.height())).y(), self.view.height())
