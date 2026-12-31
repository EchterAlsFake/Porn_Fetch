"""Offline notification delivery, privacy and actual QML keyboard contracts."""

import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"

from PySide6.QtCore import QEvent, QMetaObject, QObject, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlEngine, QQmlExpression
from PySide6.QtQuick import QQuickWindow  # noqa: F401
from PySide6.QtTest import QSignalSpy, QTest

from src.backend.application_startup import _install_runtime_diagnostic
from src.backend.config import SettingsManager
from src.backend.notifications import HISTORY_LIMIT, NotificationCenter
from src.backend.qml_lifecycle import destroy_qml_engine
from src.backend.system_notifications import SystemNotifications
from src.shared.access import FREE_COLLECTION_PREVIEW
from src.shared.media import FREE_MAXIMUM_QUALITY
from src.tests.support.backend import make_test_backend


class NotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.settings = SettingsManager(QSettings(str(Path(self.temporary.name) / "settings.ini"), QSettings.IniFormat))
        self.center = NotificationCenter(self.settings)

    def test_feedback_is_nonblocking_and_frontend_routed_on_ios(self):
        with patch("sys.platform", "ios"), patch.object(
            QGuiApplication, "instance", side_effect=AssertionError("Presenter must own delivery")
        ):
            self.center.publish("Finished", severity="success", key="task")
        self.assertEqual(self.center.property("latest")["severity"], "success")
        self.assertEqual(self.center.property("latest")["message"], "Finished")

    @staticmethod
    def runtime_error():
        frame = SimpleNamespace(f_globals={"__name__": "PySide6.QtAsyncio.events"})
        return SimpleNamespace(exc_type=NotImplementedError, exc_traceback=SimpleNamespace(tb_next=None, tb_frame=frame))

    def test_runtime_diagnostic_from_worker_publishes_on_gui_thread(self):
        calls = []
        self.center.entriesChanged.connect(lambda: calls.append(get_ident()))
        with ExitStack() as cleanup, ThreadPoolExecutor(max_workers=1) as worker:
            _install_runtime_diagnostic(self.center, cleanup)
            worker.submit(sys.unraisablehook, self.runtime_error()).result(timeout=5)
            self.assertEqual(self.center.entryCount, 0)
            self.app.processEvents()
            self.assertEqual(calls, [get_ident()])
            notice = self.center.property("latest")
            self.assertEqual(notice["key"], "network-runtime")
            self.assertEqual(notice["severity"], "error")
            self.assertIn("QtAsyncio", notice["message"])

    def test_late_diagnostics_do_not_reach_a_closed_or_new_session(self):
        from shiboken6 import delete

        with patch.object(sys, "unraisablehook") as previous, ExitStack() as cleanup:
            _install_runtime_diagnostic(self.center, cleanup)
            sys.unraisablehook(self.runtime_error())
            self.center.begin_shutdown()
            self.app.processEvents()
            self.assertEqual(self.center.entryCount, 0)
            sys.unraisablehook(self.runtime_error())
            delete(self.center)
            error = self.runtime_error()
            sys.unraisablehook(error)
            previous.assert_called_once_with(error)
        next_center = NotificationCenter(self.settings)
        self.app.processEvents()
        self.assertEqual(next_center.entryCount, 0)

    def test_suppression_preserves_failure_and_success_does_not_hide_error(self):
        self.center.download_failed("support-1")
        first = self.center.property("latest")["id"]
        self.center.download_completed()
        self.assertEqual(self.center.property("latest")["id"], first)
        self.settings.supress_errors = True
        self.center.dismiss()
        self.center.download_failed("support-2")
        self.assertFalse(self.center.property("latest"))
        failure = next(e for e in self.center.entries if e["key"] == "download-failed")
        self.assertEqual(failure["count"], 2)
        self.assertIn("support-2", failure["details"])

    def test_private_text_is_scrubbed_before_display_copy_and_after_mode_change(self):
        self.center.publish(
            "Could not read https://example.test/private?token=secret\nDebug for GitHub\nTraceback", severity="error"
        )
        self.center.copy(self.center.property("latest")["id"])
        copied = self.app.clipboard().text()
        self.assertNotIn("example.test", copied)
        self.assertNotIn("Traceback", copied)
        self.center.publish("Example media title", "Creator name")
        self.settings.anonymous_mode = True
        self.center.copy(self.center.entries[0]["id"])
        self.assertNotIn("Example media title", str(self.center.entries))
        self.assertNotIn("Creator name", self.app.clipboard().text())

    def test_public_fields_are_redacted_before_delivery_and_copy(self):
        direct = QSignalSpy(self.center.directRequested)
        announced = QSignalSpy(self.center.announced)
        identifier = self.center.publish(
            'Cannot save "/Volumes/Fixture Disk/Private Title.mp4"', "HTTPS://private.example.test/path",
            details="session_token_auth=fixture-value", direct=True,
        )
        self.assertTrue(self.center.copy(identifier))
        for output in (direct.at(0), announced.at(0), self.center.entries, self.app.clipboard().text()):
            for value in ("private.example", "Private Title", "fixture-value"):
                self.assertNotIn(value, str(output))

    def test_error_priority_expires_without_dismissing_history(self):
        announced = QSignalSpy(self.center.announced)
        with patch("src.backend.notifications.monotonic", side_effect=[100, 100.1, 101]):
            self.center.download_failed("a")
            self.center.download_completed()
            self.assertEqual(announced.count(), 1)
            self.center.download_completed()
        self.assertEqual(announced.count(), 2)
        self.assertFalse(announced.at(1)[1])
        self.assertIn("2", announced.at(1)[0])
        self.assertNotIn("REDACTED", announced.at(1)[0])
        self.assertEqual(self.center.entryCount, 2)
        self.assertEqual(self.center.property("latest")["count"], 2)

    def test_groups_separate_causes_and_actions_but_ignore_report_ids(self):
        self.center.download_failed("1", "No space")
        self.center.download_failed("2", "Offline")
        self.center.download_failed("3", "No space")
        self.assertEqual([(e["message"], e["count"]) for e in self.center.entries], [("No space", 2), ("Offline", 1)])
        self.assertIn("3", self.center.entries[0]["details"])
        self.center.publish("Lookup blocked\nError ID: first", severity="error", key="lookup-failed")
        self.center.publish("Lookup blocked\nError ID: second", severity="error", key="lookup-failed")
        self.assertEqual(self.center.entries[0]["count"], 2)
        self.center.publish("Retry export", severity="warning", key="library-export", action="metadata")
        self.center.publish("Finished", severity="success", key="library-export")
        self.assertEqual(self.center.entryCount, 5)
        self.assertEqual(self.center.entries[1]["action"], "metadata")

    def test_collection_message_uses_shared_limits_in_both_privacy_modes(self):
        self.assertEqual(self.settings.free_collection_preview, FREE_COLLECTION_PREVIEW)
        self.assertEqual(self.settings.free_maximum_quality, FREE_MAXIMUM_QUALITY)
        self.center.collection_preview()
        self.assertIn(f"first {FREE_COLLECTION_PREVIEW} videos", self.center.property("latest")["message"])
        self.settings.anonymous_mode = True
        self.assertEqual(self.center.property("latest")["message"], f"Up to {FREE_COLLECTION_PREVIEW} items per link.")

    def test_snapshot_handles_eviction_and_privacy_and_reports_copy_failure(self):
        identifier = self.center.publish("First message")
        self.center.activity_snapshot()
        for i in range(HISTORY_LIMIT):
            self.center.publish(str(i))
        self.assertTrue(self.center.copy(identifier))
        self.assertIn("First message", self.app.clipboard().text())
        self.center.release_snapshot()
        self.assertFalse(self.center.copy(identifier))
        current = self.center.publish("Private title")
        self.center.activity_snapshot()
        self.settings.anonymous_mode = True
        self.settings.anonymous_mode = False
        self.assertTrue(self.center.copy(current))
        self.assertNotIn("Private title", self.app.clipboard().text())
        announced = QSignalSpy(self.center.announced)
        with patch("src.backend.notifications.QGuiApplication.clipboard", return_value=None):
            self.assertFalse(self.center.copy(current))
        self.assertEqual(announced.count(), 0)

    def test_clearing_an_evicted_snapshot_does_not_remove_new_entries(self):
        self.center.download_failed("old")
        self.center.activity_snapshot()
        for i in range(HISTORY_LIMIT):
            self.center.publish(str(i))
        self.center.download_failed("new")
        before = self.center.entries
        self.center.clear_displayed()
        self.assertEqual(self.center.entries, before)
        self.assertEqual(self.center.latest, before[0])

    def test_notifications_only_update_affected_properties(self):
        counts = QSignalSpy(self.center.entryCountChanged)
        history = QSignalSpy(self.center.entriesChanged)
        restart = QSignalSpy(self.center.restartPrompt)
        shutdown = QSignalSpy(self.center.shuttingDownChanged)
        decision = QSignalSpy(self.center.pendingDecisionChanged)
        for _ in range(2):
            self.center.download_completed()
            self.center.require_restart()
        self.center.request_decision("one", "Title", "First")
        self.center.request_decision("two", "Title", "Second")
        self.center.begin_shutdown()
        self.center.begin_shutdown()
        self.assertEqual([s.count() for s in (counts, history, restart, shutdown, decision)], [1, 2, 1, 1, 1])

    def test_session_is_bounded_and_restart_survives_message_dismissal(self):
        for index in range(60):
            self.center.publish(str(index))
        self.assertEqual(len(self.center.entries), 50)
        self.center.require_restart()
        self.center.clear()
        self.assertTrue(self.center.restartRequired)
        self.assertFalse(self.center.entries)

    def test_decisions_are_queued_and_cancellation_does_not_accept_an_action(self):
        accepted = []
        self.center.decisionAccepted.connect(accepted.append)
        self.center.request_decision("first", "First action", "Confirm first")
        self.center.request_decision("second", "Second action", "Confirm second")
        self.center.resolve_decision("first", False)
        self.assertEqual(accepted, [])
        self.assertEqual(self.center.property("pendingDecision")["action"], "second")
        self.center.resolve_decision("second", True)
        self.assertEqual(accepted, ["second"])
        self.assertFalse(self.center.property("pendingDecision"))

    def panel(self, backend=None):
        engine = QQmlApplicationEngine()
        warnings = []
        self.addCleanup(self.assertEqual, warnings, [])
        self.addCleanup(destroy_qml_engine, engine)
        engine.rootContext().setContextProperty("appSettings", self.settings)
        engine.rootContext().setContextProperty("noticeCenter", self.center)
        if backend is not None:
            engine.rootContext().setContextProperty("backend", backend)
        engine.warnings.connect(lambda messages: warnings.extend(str(e) for e in messages))
        ui = Path(__file__).resolve().parents[2] / "frontend/UI/NotificationFixture.qml"
        engine.loadData(
            b"""import QtQuick
import QtQuick.Controls
ApplicationWindow {
    visible: true; width: 400; height: 700
    NotificationPanel { objectName: "panel"; anchors.left: parent.left; anchors.right: parent.right }
}""",
            QUrl.fromLocalFile(str(ui)),
        )
        self.assertTrue(engine.rootObjects(), warnings)
        window = engine.rootObjects()[0]
        window.requestActivate()
        return window

    def test_narrow_confirmation_wraps_the_whole_question_and_escape_cancels(self):
        window = self.panel()
        window.resize(320, 620)
        accepted = QSignalSpy(self.center.decisionAccepted)
        title = "Reset the saved network and download settings to defaults?"
        self.center.request_decision("reset-settings", title, "This clears saved preferences.")
        QTest.qWait(250)
        dialog = window.findChild(QObject, "notificationDecisionDialog")
        self.assertTrue(dialog.property("visible"))
        header = dialog.property("header")
        self.assertEqual(header.property("text"), title)
        self.assertGreater(header.property("lineCount"), 1)
        self.assertFalse(header.property("truncated"))
        self.assertEqual(dialog.property("footer").property("count"), 2)
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(250)
        self.assertEqual(accepted.count(), 0)
        self.assertFalse(self.center.property("pendingDecision"))

    def test_narrow_confirmation_buttons_stay_inside_and_resolve_once(self):
        window = self.panel()
        window.resize(320, 620)
        accepted = QSignalSpy(self.center.decisionAccepted)
        rejected = QSignalSpy(self.center.decisionRejected)
        dialog = window.findChild(QObject, "notificationDecisionDialog")
        for answer in ("No", "Yes"):
            self.center.request_decision("reset-settings", "Reset settings?", "This clears saved preferences.")
            QTest.qWait(250)
            expression = QQmlExpression(QQmlEngine.contextForObject(dialog), dialog, f"standardButton(Dialog.{answer})")
            button = expression.evaluate()[0]
            self.assertFalse(expression.hasError(), expression.error().toString())
            origin = button.mapToScene(QPointF())
            self.assertGreaterEqual(origin.x(), dialog.property("x"))
            self.assertLessEqual(origin.x() + button.width(), dialog.property("x") + dialog.property("width"))
            center = button.mapToScene(QPointF(button.width() / 2, button.height() / 2))
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center.toPoint())
            QTest.qWait(250)
            self.assertFalse(self.center.property("pendingDecision"))
            self.assertEqual(rejected.count(), 1)
            self.assertEqual(accepted.count(), int(answer == "Yes"))

    def test_activity_escape_restores_focus_and_privacy_closes_history(self):
        window = self.panel()
        self.center.publish("A recoverable error", severity="error")
        QTest.qWait(30)
        button = window.findChild(QObject, "recentActivityButton")
        QMetaObject.invokeMethod(button, "forceActiveFocus")
        button.clicked.emit()
        dialog = window.findChild(QObject, "recentActivityDialog")
        QTest.qWait(250)
        self.assertTrue(dialog.property("visible"))
        QTest.keyClick(window, Qt.Key_Escape)
        QTest.qWait(250)
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(window.activeFocusItem(), button)
        self.assertTrue(
            button.property("visualFocus"),
            f"active={button.property('activeFocus')}, reason={button.property('focusReason')}, window={window.isActive()}",
        )
        button.clicked.emit()
        self.settings.anonymous_mode = True
        QTest.qWait(250)
        self.assertFalse(dialog.property("visible"))
        self.assertIsNone(window.findChild(QObject, "notificationBanner"))
        self.settings.anonymous_mode = False
        self.center.publish("No update available.", "App updates", direct=True)
        QTest.qWait(250)
        feedback = window.findChild(QObject, "directFeedbackDialog")
        self.assertTrue(feedback.property("visible"))
        self.assertEqual(feedback.property("message"), "No update available.")
        self.assertFalse(dialog.property("visible"))
        feedback.setProperty("visible", False)
        self.center.require_restart()
        QTest.qWait(250)
        self.assertTrue(feedback.property("visible"))
        self.assertIn("Restart Porn Fetch", feedback.property("message"))
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_activity_button_copies_displayed_revision_after_background_update(self):
        window = self.panel()
        self.center.download_failed("first")
        window.findChild(QObject, "recentActivityButton").clicked.emit()
        QTest.qWait(250)
        self.center.download_failed("second")
        listing = window.findChild(QObject, "recentActivityList")
        item = listing.property("currentItem")
        copy = item.findChild(QObject, "copyActivityMessage")
        copy.clicked.emit()
        self.assertTrue(copy.property("copied"))
        self.assertIn("first", self.app.clipboard().text())
        self.assertNotIn("second", self.app.clipboard().text())
        self.assertTrue(window.findChild(QObject, "panel").property("pendingUrgent"))
        with patch("src.backend.notifications.QGuiApplication.clipboard", return_value=None):
            copy.clicked.emit()
        self.assertFalse(copy.property("copied"))
        self.assertEqual(copy.property("text"), "Copy failed")

    def test_clear_preserves_unread_occurrences_and_refreshes_the_copy_target(self):
        window = self.panel()
        self.center.publish("Old")
        self.center.download_failed("shown")
        window.findChild(QObject, "recentActivityButton").clicked.emit()
        QTest.qWait(250)
        dialog = window.findChild(QObject, "recentActivityDialog")
        listing = window.findChild(QObject, "recentActivityList")
        refresh = window.findChild(QObject, "refreshActivity")
        clear = window.findChild(QObject, "clearActivity")
        self.center.download_failed("new")
        self.assertEqual(dialog.property("updates"), 1)
        self.assertIn("1", refresh.property("text"))
        self.center.publish("New message")
        self.assertEqual(listing.property("count"), 2)
        clear.clicked.emit()
        QTest.qWait(50)
        self.assertEqual(dialog.property("updates"), 0)
        self.assertEqual(listing.property("count"), 2)
        self.assertEqual(self.center.entries[0]["message"], "New message")
        self.assertEqual(self.center.entries[1]["count"], 1)
        self.assertEqual(self.center.latest, self.center.entries[1])
        self.center.download_failed("latest")
        refresh.clicked.emit()
        QTest.qWait(50)
        self.assertEqual(dialog.property("updates"), 0)
        item = listing.property("currentItem")
        copy = item.findChild(QObject, "copyActivityMessage")
        self.assertTrue(QMetaObject.invokeMethod(copy, "click"))
        self.assertIn("latest", self.app.clipboard().text())
        clear.clicked.emit()
        self.assertEqual(self.center.entries, [])
        self.assertFalse(self.center.latest)
        self.assertFalse(clear.property("enabled"))

    def test_compact_activity_scrolls_long_messages_and_keeps_actions_in_bounds(self):
        window = self.panel()
        self.addCleanup(self.app.setFont, self.app.font())
        self.settings.font_size = 22
        for width, height in ((320, 600), (640, 320)):
            with self.subTest(width=width, height=height):
                self.center.download_failed("example", "A long message. " * 80)
                window.resize(width, height)
                window.findChild(QObject, "recentActivityButton").clicked.emit()
                QTest.qWait(250)
                listing = window.findChild(QObject, "recentActivityList")
                self.assertGreater(listing.height(), 100)
                self.assertEqual(listing.property("contentY"), listing.property("originY"))
                for name in ("refreshActivity", "clearActivity", "closeActivity"):
                    button = window.findChild(QObject, name)
                    pos = button.mapToScene(QPointF())
                    self.assertGreaterEqual(pos.x(), 0)
                    self.assertLessEqual(pos.x() + button.width(), width)
                    self.assertLessEqual(pos.y() + button.height(), height)
                item = listing.property("currentItem")
                action = item.findChild(QObject, "activityAction")
                self.assertLessEqual(action.width(), item.width())
                QTest.keyClick(window, Qt.Key_Down)
                self.assertGreater(listing.property("contentY"), listing.property("originY"))
                QTest.keyClick(window, Qt.Key_PageDown)
                self.assertGreater(listing.property("contentY"), listing.property("originY"))
                pos = listing.property("contentY")
                self.center.publish("Background message")
                QTest.qWait(40)
                self.assertEqual(listing.property("contentY"), pos)
                for name in ("copyActivityMessage", "activityAction"):
                    QTest.keyClick(window, Qt.Key_Tab)
                    QTest.qWait(40)
                    focused = window.activeFocusItem()
                    self.assertEqual(focused.objectName(), name)
                    top = focused.mapToItem(listing, QPointF()).y()
                    self.assertGreaterEqual(top, 0)
                    self.assertLessEqual(top + focused.height(), listing.height())
                window.findChild(QObject, "closeActivity").clicked.emit()
                QTest.qWait(250)
                self.center.clear()

    def test_restart_reversion_cancels_waiting_and_visible_mobile_prompt(self):
        window = self.panel()
        panel = window.findChild(QObject, "panel")
        dialog = window.findChild(QObject, "directFeedbackDialog")
        panel.setProperty("blocked", True)
        self.center.require_restart()
        self.center.clear_restart()
        QMetaObject.invokeMethod(panel, "openActivity")
        self.assertFalse(window.findChild(QObject, "recentActivityDialog").property("visible"))
        panel.setProperty("blocked", False)
        QTest.qWait(250)
        self.assertFalse(dialog.property("visible"))
        self.center.require_restart()
        QTest.qWait(250)
        self.assertTrue(dialog.property("visible"))
        self.center.clear_restart()
        QTest.qWait(250)
        self.assertFalse(dialog.property("visible"))

    def test_activity_output_action_closes_before_reporting_a_failed_open(self):
        backend = make_test_backend()
        backend.notifications = self.center
        window = self.panel(backend)
        self.settings.output_path = self.temporary.name
        self.center.download_completed()
        window.findChild(QObject, "recentActivityButton").clicked.emit()
        QTest.qWait(250)
        listing = window.findChild(QObject, "recentActivityList")
        row = listing.property("currentItem")
        action = row.findChild(QObject, "activityAction")
        with (
            patch("src.backend.application.app_settings", self.settings),
            patch("src.backend.application.is_android", False),
            patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=False) as open_url,
        ):
            QMetaObject.invokeMethod(action, "click")
            QTest.qWait(380)
        open_url.assert_called_once_with(QUrl.fromLocalFile(str(Path(self.temporary.name).resolve())))
        self.assertFalse(window.findChild(QObject, "recentActivityDialog").property("visible"))
        feedback = window.findChild(QObject, "directFeedbackDialog")
        self.assertTrue(feedback.property("visible"))
        self.assertIn("file manager", feedback.property("message"))

    def test_android_output_action_distinguishes_shared_downloads_from_document_tree(self):
        from src.backend.android_storage import SHARED_DOWNLOADS

        backend = make_test_backend()
        backend.notifications = self.center
        notices = QSignalSpy(self.center.directRequested)
        with (
            patch("src.backend.application.app_settings", self.settings),
            patch("src.backend.application.is_android", True),
            patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=True) as open_url,
        ):
            self.settings.android_output_folder = SHARED_DOWNLOADS
            backend.open_output_folder()
            open_url.assert_not_called()
            self.assertIn("shared Downloads", notices.at(0)[1])
            uri = "content://storage.example/tree/primary%3ADownload%2Ffolder"
            self.settings.android_output_folder = uri
            backend.open_output_folder()
            open_url.assert_called_once_with(QUrl(uri))
            self.assertEqual(notices.count(), 1)

    def test_feedback_waits_for_onboarding_and_previous_dialog_then_scrubs_queue(self):
        window = self.panel()
        panel = window.findChild(QObject, "panel")
        feedback = window.findChild(QObject, "directFeedbackDialog")
        panel.setProperty("blocked", True)
        for message in ("First", "Second", "Private"):
            self.center.publish(message, direct=True)
        self.assertFalse(feedback.property("visible"))
        panel.setProperty("blocked", False)
        QTest.qWait(240)
        self.assertEqual(feedback.property("message"), "First")
        self.center.publish("Fourth", direct=True)
        self.assertEqual(feedback.property("message"), "First")
        feedback.close()
        QTest.qWait(360)
        self.assertTrue(feedback.property("visible"))
        self.assertEqual(feedback.property("message"), "Second")
        self.settings.anonymous_mode = True
        QTest.qWait(250)
        self.assertFalse(feedback.property("visible"))
        self.assertFalse(feedback.property("message"))
        self.assertFalse(panel.property("pendingAnnouncement"))
        self.assertFalse(panel.property("feedbackQueue").toVariant())

    def test_activity_clear_cancels_pending_announcement_and_keeps_decision(self):
        window = self.panel()
        panel = window.findChild(QObject, "panel")
        self.center.download_failed("first")
        window.findChild(QObject, "recentActivityButton").clicked.emit()
        QTest.qWait(240)
        self.center.request_decision("confirm", "Confirmation", "Proceed?")
        self.center.publish("Queued", direct=True)
        self.assertTrue(panel.property("pendingUrgent"))
        self.center.clear()
        self.assertFalse(panel.property("pendingAnnouncement"))
        self.assertFalse(panel.property("pendingUrgent"))
        self.assertEqual(panel.property("entryCount"), 0)
        decision = window.findChild(QObject, "notificationDecisionDialog")
        feedback = window.findChild(QObject, "directFeedbackDialog")
        self.assertFalse(decision.property("visible"))
        self.assertFalse(feedback.property("visible"))
        window.findChild(QObject, "recentActivityDialog").close()
        QTest.qWait(360)
        self.assertTrue(decision.property("visible"))
        self.assertFalse(feedback.property("visible"))
        decision.reject()
        QTest.qWait(360)
        self.assertFalse(self.center.property("pendingDecision"))
        self.assertEqual(feedback.property("message"), "Queued")

    def test_feedback_queue_is_bounded_even_while_blocked(self):
        window = self.panel()
        panel = window.findChild(QObject, "panel")
        panel.setProperty("blocked", True)
        limit = panel.property("feedbackLimit")
        for index in range(limit + 2):
            self.center.publish(str(index), direct=True)
        self.assertEqual(len(panel.property("feedbackQueue").toVariant()), limit)
        self.assertEqual(self.center.entryCount, limit + 2)

    def test_mobile_system_bridge_is_opt_in_and_uses_generic_payload(self):
        with (
            patch("src.backend.system_notifications.sys.platform", "android"),
            patch.dict(os.environ, {"ANDROID_PRIVATE": self.temporary.name}),
        ):
            notifier = SystemNotifications(self.settings)
        self.addCleanup(notifier.close)
        self.settings.system_notifications = True
        self.settings.sync()
        self.assertTrue(
            SettingsManager(
                QSettings(str(Path(self.temporary.name) / "settings.ini"), QSettings.IniFormat)
            ).system_notifications
        )
        request = Path(self.temporary.name) / "notifications-request.json"
        self.assertEqual(json.loads(request.read_text())["action"], "enable")
        request.unlink()  # Native acknowledgment
        inactive_app = SimpleNamespace(applicationState=lambda: Qt.ApplicationInactive)
        with patch("src.backend.system_notifications.QGuiApplication.instance", return_value=inactive_app):
            notifier._timer.setInterval(30)
            notifier.request("failed")
            self.assertTrue(QSignalSpy(notifier._timer.timeout).wait(1000))
        value = json.loads(request.read_text())
        self.assertEqual(value["action"], "notify")
        self.assertNotIn("http", value["message"])
        self.assertIn("attention", value["message"])
        request.unlink()
        self.settings.system_notifications = False
        self.assertEqual(json.loads(request.read_text())["action"], "disable")


if __name__ == "__main__":
    unittest.main()
