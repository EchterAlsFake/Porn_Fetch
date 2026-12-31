"""Exercise the desktop dashboard with local settings and disposable history."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PORN_FETCH_TEST_ENV", "1")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"

from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickWindow  # noqa: F401 - register the concrete QML window wrapper
from PySide6.QtTest import QTest

from src.backend.config import SettingsManager
from src.database.bridge import DatabaseBridge
from src.database.constants import ORIGIN_COLLECTION
from src.database.tracker import PocketBaseTracker
from src.tests.smoke.statistics_gui import Dashboard
from src.tests.support.qml_helpers import visual_items

_app = QGuiApplication.instance() or QGuiApplication([])
BINARY = os.environ.get("PORN_FETCH_TEST_POCKETBASE")


class StatisticsPageContracts(unittest.TestCase):
    def test_disabled_tracking_renders_without_starting_http_or_a_database(self):
        root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory(prefix="statistics-contract-") as directory:
            report = Path(directory) / "result.json"
            result = subprocess.run(
                [sys.executable, "-m", "src.tests.smoke.statistics_gui", "--offline-only", "--report", str(report)],
                cwd=root, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-2000:])
            data = json.loads(report.read_text())
        self.assertEqual(data["offline_http_attempts"], 0)
        self.assertEqual(data["pass"], 1)
        self.assertEqual(data["fail"], 0)
        self.assertEqual(data["results"][0]["check"], "tracking-disabled")
        self.assertTrue(data["results"][0]["evidence"]["no_database_or_saved_records"])
        self.assertFalse(data["results"][0]["evidence"]["real_preparation_checked"])


class StatisticsPageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = SettingsManager(QSettings(str(root / "settings.ini"), QSettings.IniFormat))
        self.settings.track_videos = True
        self.tracker = PocketBaseTracker(data_path=root / "history", binary_path=BINARY)
        self.bridge = DatabaseBridge(tracker=self.tracker)
        self.addAsyncCleanup(self.bridge.close)
        self.dashboard = Dashboard(self.bridge, self.settings)
        self.addCleanup(self.dashboard.close)
        self.window = self.dashboard.window
        self.page = self.dashboard.page
        self.control = self.dashboard.control
        await self.settle()

    async def settle(self):
        async with asyncio.timeout(10):
            while self.bridge.busy:
                _app.processEvents()
                await asyncio.sleep(.01)
        QTest.qWait(40)
        self.assertEqual(self.dashboard.warnings, [])

    def items(self, name):
        return [item for item in visual_items(self.window.contentItem()) if item.objectName() == name]

    def populate(self, count):
        self.tracker._iterators = {
            f"url-{i}": {"id": str(i), "name": f"<b>Studio {i:03}</b>"} for i in range(count)
        }
        self.tracker._videos = {
            f"video-{i}": {"origin_iterator": str(i), "status": "pending", "file_size_mb": 128,
                           "downloaded_at": "2026-09-10 20:05:00.000Z"} for i in range(count)
        }
        self.bridge.statisticsChanged.emit()

    async def test_source_pagination_keyboard_privacy_and_shrinking_history(self):
        self.populate(23)
        await self.settle()
        names = self.items("statisticsSourceName")
        self.assertEqual(len(names), 10)
        self.assertEqual(names[0].property("text"), "<b>Studio 000</b>")
        self.assertTrue(self.control("statisticsFileSize").property("text").endswith("GiB"))
        self.assertEqual(self.control("statisticsSuccessRate").property("value"), "—")
        self.assertNotIn("unavailable", self.control("statisticsLastActivity").property("text"))
        next_button = self.control("statisticsNextSources")
        next_button.forceActiveFocus(Qt.TabFocusReason)
        for _ in range(2):
            QTest.keyClick(self.window, Qt.Key_Return)
            QTest.qWait(25)
        self.assertEqual(self.page.property("sourcePage"), 2)
        self.assertEqual(len(self.items("statisticsSourceName")), 3)
        self.assertEqual(self.window.activeFocusItem(), self.control("statisticsPreviousSources"))
        self.settings.anonymous_mode = True
        self.settings.high_contrast = True
        await self.settle()
        self.assertEqual({name.property("text") for name in self.items("statisticsSourceName")}, {"Hidden source"})
        self.assertIn("Hidden", self.control("statisticsLastActivity").property("text"))
        self.assertTrue(all("1 other" in row.property("text") for row in self.items("statisticsSourceCounts")))
        self.populate(1)
        await self.settle()
        self.assertEqual(self.page.property("sourcePage"), 0)
        self.assertEqual(len(self.items("statisticsSourceName")), 1)

    async def test_hidden_page_defers_counting_and_narrow_layout_keeps_content_in_bounds(self):
        self.page.setVisible(False)
        with patch.object(self.tracker, "read_dashboard_stats", wraps=self.tracker.read_dashboard_stats) as read:
            self.populate(50)
            self.populate(4)
            await self.settle()
            read.assert_not_called()
            self.page.setVisible(True)
            await self.settle()
            read.assert_awaited_once()
        self.assertEqual(self.page.property("outcomeTotal"), 4)
        self.settings.font_size = 16
        for width in (320, 540, 1024):
            self.window.resize(width, 560)
            await self.settle()
            for name in ("statisticsRefreshButton", "statisticsOutcomeChart", "statisticsFileSize",
                         "statisticsSourceCounts", "statisticsSuccessRate"):
                for item in self.items(name):
                    self.assertGreaterEqual(item.mapToScene(QPointF()).x(), 0, name)
                    self.assertLessEqual(item.mapToScene(QPointF(item.width(), 0)).x(), width, name)

    @unittest.skipUnless(BINARY, "Set PORN_FETCH_TEST_POCKETBASE for real history checks")
    async def test_empty_history_refresh_recovery_and_persisted_origin_changes(self):
        self.bridge.start()
        await self.settle()
        button = self.control("statisticsRefreshButton")
        self.assertTrue(button.isVisible() and button.isEnabled())
        self.assertIn("History is on", self.control("statisticsNoticeTitle").property("text"))
        with patch.object(self.tracker, "refresh_cache", side_effect=OSError("private details")):
            button.clicked.emit()
            await self.settle()
        self.assertEqual(button.property("text"), "Try again")
        self.assertIn("Could not load", self.control("statisticsNoticeTitle").property("text"))
        button.clicked.emit()
        await self.settle()
        self.assertFalse(self.bridge.historyReadFailed)
        await self.tracker.record_download("https://example.test/clip", "Sample", status="failed",
                                           origin_iterator_name="Original", origin_iterator_url="https://example.test/profile")
        await self.settle()
        self.assertEqual(self.control("statisticsSourceName").property("text"), "Original")
        client = await self.tracker.open_database()
        origin = (await client.list_records(ORIGIN_COLLECTION))[0]
        await client.update_record(ORIGIN_COLLECTION, origin["id"], {"name": "Renamed"})
        with patch.object(self.tracker, "refresh_cache", side_effect=OSError("unavailable")):
            button.clicked.emit()
            await self.settle()
        self.assertEqual(self.control("statisticsSourceName").property("text"), "Original")
        self.assertTrue(self.control("trackingDisabledNotice").isVisible())
        button.clicked.emit()
        await self.settle()
        self.assertFalse(self.control("trackingDisabledNotice").isVisible())
        self.assertEqual(self.control("statisticsSourceName").property("text"), "Renamed")
