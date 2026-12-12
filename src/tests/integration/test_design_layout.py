"""Offline regression checks for the account, download table and credit layouts."""
import os
import unittest
from itertools import combinations
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"

from PySide6.QtCore import QMetaObject, QPointF, Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest

from src.frontend.UI import resources  # Register bundled icons.
from src.tests.integration.test_android_download_layout import QueueModel, _app, visual_items

resources.qInitResources()

UI = Path(__file__).resolve().parents[2] / "frontend/UI"
HARNESS = '''
import QtQuick
import QtQuick.Controls
ApplicationWindow {
    visible: true; width: 1100; height: 800
    font.pixelSize: 16
    property string applicationLicenseText: "License"
    property string thirdPartyNoticesText: "Notices"
    property QtObject appSettings: QtObject {
        function video_selection() { return ({}) }
        function edit_video_selection(rows) { return {errors: {}, filters: {}} }
        signal anonymousModeChanged(bool anonymous)
        property int font_size: 12
        property bool high_contrast: false
        property bool reduced_motion: false
        property bool dark_mode: true
        property bool anonymous_mode: false
        property string core_style: "Material"
        property string service_transport: "direct"
        property string output_path: "Downloads"
        function resolved_path(value) { return value }
    }
    property QtObject bridge: QtObject {
        objectName: "fixtureLicense"
        property bool isPremium: false
        property bool busy: true
        property string state: "unlicensed"
        property string reason: "Fixture"
    }
    property QtObject torStatus: QtObject { property string state: "ready" }
    property QtObject liveStatus: QtObject {
        property var snapshot: ({media: "combined", phase: "authenticating", started: 3,
                                 finished: 2, speed: 1572864, connected: 0})
    }
    property QtObject backend: QtObject {
        property bool busy: false
        property bool loginInProgress: false
        property bool accountFetchInProgress: false
        property var accountProviders: sampleAccountProviders
        property var accountStates: ({"pornhub": {phase: "connected", configured: true}})
        property var accountSources: ({})
        property string lastAccountProvider: ""
        function select_account_provider(key) {}
        property var downloads: sampleModel
        function highlight_title_format(document, dark, highContrast) {}
    }
    PAGE
}
'''


class DesignLayoutTests(unittest.TestCase):
    def load(self, page, providers=None):
        self.engine = QQmlApplicationEngine()
        self.model = QueueModel()
        self.engine.rootContext().setContextProperty("sampleModel", self.model)
        from src.backend.application import Backend

        self.engine.rootContext().setContextProperty("sampleAccountProviders", providers or Backend.accountProviders.fget(None))
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(e.toString() for e in errors))
        self.engine.loadData(HARNESS.replace("PAGE", page).encode(), QUrl.fromLocalFile(str(UI / "DesignTest.qml")))
        self.assertTrue(self.engine.rootObjects(), self.warnings)
        self.window = self.engine.rootObjects()[0]
        self.page = self.window.findChild(QQuickItem, "page")
        self.addCleanup(self.cleanup_window)
        QTest.qWait(80)

    def cleanup_window(self):
        self.window.close()
        self.engine.deleteLater()
        _app.processEvents()

    def items(self, text):
        return [item for item in visual_items(self.page) if item.property("text") == text]

    def test_responsive_download_rows_do_not_overlap_and_options_open(self):
        self.load('DownloadsPage { objectName: "page"; anchors.fill: parent }')
        viewport = self.window.findChild(QQuickItem, "downloadList")
        settings = self.window.property("appSettings")
        for width, size in ((900, 12), (900, 16), (900, 24), (1100, 16), (1280, 24), (1700, 24)):
            settings.setProperty("font_size", size)
            font = self.window.property("font")
            font.setPointSize(size)
            self.window.setProperty("font", font)
            self.window.resize(width, 600)
            QTest.qWait(60)
            row = viewport.property("currentItem")
            self.assertTrue(self.window.findChild(QQuickItem, "videoUrlInput").isVisible())
            for column in ("Title", "Author", "Duration"):
                heading = self.window.findChild(QQuickItem, f"download{column}Header")
                cell = row.findChild(QQuickItem, f"download{column}Label")
                self.assertEqual(heading.mapToScene(QPointF()).x(), cell.mapToScene(QPointF()).x())
                self.assertEqual(heading.width(), cell.width())
            button = row.findChild(QQuickItem, "downloadStartButton")
            self.assertFalse(button.property("contentItem").property("truncated"))
            bar = row.findChild(QQuickItem, "downloadProgressBar")
            self.assertEqual(bar.width(), row.width())
            self.assertEqual(bar.property("value"), 42)
            actions = [item for item in visual_items(row) if item.isVisible() and item.objectName() in
                       ("downloadQualityCombo", "downloadStartButton", "downloadRemoveButton")]
            self.assertEqual(len(actions), 3)
            self.assertLessEqual(row.height(), viewport.height())
            for action in actions:
                self.assertLessEqual(action.y() + action.height(), bar.y())
            for left, right in zip(actions, actions[1:]):
                self.assertLessEqual(left.mapToItem(row, QPointF(left.width(), 0)).x(),
                                     right.mapToItem(row, QPointF()).x())
            self.assertLessEqual(actions[-1].mapToItem(row, QPointF(actions[-1].width(), 0)).x(), row.width())
        QMetaObject.invokeMethod(self.window.findChild(QQuickItem, "downloadAdvancedButton"), "clicked")
        QTest.qWait(50)
        QMetaObject.invokeMethod(self.items("Options")[0], "clicked")
        QTest.qWait(80)
        messages = [item for item in visual_items(self.window.contentItem())
                    if item.objectName() == "messageLabel" and item.isVisible()]
        self.assertTrue(any("$output_path" in item.property("text") for item in messages))
        self.assertEqual(self.warnings, [])

    def test_compact_status_shows_real_counts_and_hides_login_and_path_in_privacy_mode(self):
        from PySide6.QtCore import QObject

        self.load('StatusStrip { objectName: "page"; width: parent.width; queueVisible: true }')
        self.window.resize(900, 600)
        license_bridge = self.window.findChild(QObject, "fixtureLicense")
        settings = self.window.property("appSettings")
        settings.setProperty("service_transport", "tor")
        QTest.qWait(25)

        def indicator(name):
            return self.page.findChild(QQuickItem, name + "Indicator")

        self.assertEqual(indicator("license").property("caption"), "Checking Premium…")
        self.assertEqual(indicator("speed").property("caption"), "1.5 MiB/s")
        self.assertIn("2/3", indicator("login").property("caption"))
        self.assertIn("Tor connected", indicator("network").property("caption"))
        self.assertIn("SNI + proxy", indicator("network").property("caption"))
        self.assertIn("Downloads", indicator("savePath").property("text"))
        visible = [indicator(name) for name in ("network", "license", "login", "speed", "savePath")]
        for left, right in zip(visible, visible[1:]):
            self.assertLessEqual(left.x() + left.width(), right.x())
        license_bridge.setProperty("isPremium", True)
        license_bridge.setProperty("state", "valid")
        license_bridge.setProperty("busy", False)
        self.assertEqual(indicator("license").property("caption"), "Premium verified")
        license_bridge.setProperty("state", "offline_grace")
        self.assertEqual(indicator("license").property("caption"), "Premium offline")
        settings.setProperty("anonymous_mode", True)
        self.assertFalse(indicator("login").isVisible())
        self.assertEqual(indicator("savePath").property("text"), "")
        self.assertFalse(self.warnings, self.warnings)

    def test_queue_tab_follows_current_row_after_arrow_navigation(self):
        self.load('DownloadsPage { objectName: "page"; anchors.fill: parent }')
        self.window.resize(900, 600)
        self.window.requestActivate()
        viewport = self.window.findChild(QQuickItem, "downloadList")
        viewport.forceActiveFocus()
        QTest.qWait(40)
        for _ in range(3):
            QTest.keyClick(self.window, Qt.Key_Down)
        QTest.keyClick(self.window, Qt.Key_Tab)
        QTest.qWait(40)
        row = viewport.property("currentItem")
        self.assertEqual(row.property("index"), 3)
        self.assertEqual(self.window.activeFocusItem(), row.findChild(QQuickItem, "downloadSelectCheck"))
        self.assertGreaterEqual(row.mapToItem(viewport, QPointF()).y(), 0)
        self.assertLessEqual(row.mapToItem(viewport, QPointF(0, row.height())).y(), viewport.height())

    def test_account_list_keeps_search_selection_and_narrow_back_navigation(self):
        providers = [{"key": f"fixture-{n}", "name": f"Example provider {n:02}",
                      "login": "password", "browserImport": "", "collections": []}
                     for n in range(14)]
        self.load('AccountPage { objectName: "page"; anchors.fill: parent; backendController: backend }', providers)
        self.assertEqual(self.page.property("selectedKey"), "")
        row = next(item for item in visual_items(self.page)
                   if item.objectName() == "accountProvider-fixture-3" and item.isVisible())
        row.forceActiveFocus()
        from PySide6.QtCore import Qt
        QTest.keyClick(self.window, Qt.Key_Space)
        self.assertEqual(self.page.property("selectedKey"), "fixture-3")
        search = self.window.findChild(QQuickItem, "accountSearch")
        search.setProperty("text", "XYZ")
        QTest.qWait(20)
        self.assertTrue(any(item.isVisible() for item in self.items("No providers found.")))
        self.assertTrue(any(item.isVisible() for item in self.items("Selected provider")))
        self.assertEqual(sum(item.isVisible() and item.objectName().startswith("accountProvider-")
                             for item in visual_items(self.page)), 1)
        self.window.resize(360, 720)
        QTest.qWait(50)
        self.assertFalse(search.isVisible())
        QMetaObject.invokeMethod(self.items("Back to providers")[0], "clicked")
        QTest.qWait(20)
        self.assertTrue(search.isVisible())
        self.assertEqual(search.property("text"), "XYZ")
        self.assertEqual(self.page.property("selectedKey"), "fixture-3")
        self.assertEqual(self.warnings, [])

    def test_credit_cards_and_their_text_do_not_overlap_after_resizing(self):
        self.load('InfoPage { objectName: "page"; anchors.fill: parent }')
        cards = [item for item in visual_items(self.page) if item.objectName() == "creditCard"]
        self.assertEqual(len(cards), 4)
        applications = next(card for card in cards if card.property("title") == "Built with")
        # A taller card must move the next row rather than cover it.
        applications.setProperty("content", "Media processing details that wrap over several lines. " * 12)
        for width in (1500, 420, 900, 1500):
            with self.subTest(width=width):
                self.window.resize(width, 800)
                QTest.qWait(60)
                bounds = []
                for card in cards:
                    pos = card.mapToItem(self.page, QPointF())
                    self.assertGreaterEqual(pos.x(), 0)
                    self.assertLessEqual(pos.x() + card.width(), self.page.width())
                    self.assertGreater(card.height(), 0)
                    bounds.append((pos.x(), pos.y(), pos.x() + card.width(), pos.y() + card.height()))
                    for text in visual_items(card):
                        if text.property("text"):
                            origin = text.mapToItem(card, QPointF())
                            self.assertGreaterEqual(origin.x(), 0)
                            self.assertGreaterEqual(origin.y(), 0)
                            self.assertLessEqual(origin.x() + text.width(), card.width() + 0.5)
                            self.assertLessEqual(origin.y() + text.height(), card.height() + 0.5)
                for a, b in combinations(bounds, 2):
                    self.assertTrue(a[2] <= b[0] + 0.5 or b[2] <= a[0] + 0.5
                                    or a[3] <= b[1] + 0.5 or b[3] <= a[1] + 0.5,
                                    f"Credit cards overlap: {a}, {b}")
        self.assertEqual(self.warnings, [])


if __name__ == "__main__":
    unittest.main()
