"""Offline layout checks with representative queue states; no provider requests."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"

from PySide6.QtCore import QMetaObject, QPointF, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

from src.backend.qml_lifecycle import destroy_qml_engine
from src.frontend.UI import resources  # noqa: F401
from src.tests.support.qml_helpers import UI, visual_items

QQuickStyle.setStyle("Material")
_app = QGuiApplication.instance() or QGuiApplication([])


def sample_queue():
    from src.backend.download_manager import DownloadListModel
    from src.shared.media import VideoObject

    model = DownloadListModel()
    states = ["pending", "downloading", "completed", "failed", "queued", "stopping", "cancelled"]
    for index, status in enumerate(states):
        video = VideoObject(f"https://example.test/{index}", "A longer example video title to verify wrapping on small screens",
                            "Example creator", 12, [], "", str(index), None, [480, 720, 1080],
                            status=status, identifier=f"job{index}")
        model.add_video(video, "720")
        model.update_progress(f"job{index}", 42)
    return model


HARNESS = r'''
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Material
ApplicationWindow {
 visible: true; width: 400; height: 800
 Material.accent: "#6366f1"
 Material.primary: "#6366f1"
 property QtObject appSettings: QtObject {
        function video_selection() { return ({}) }
        readonly property var selection_qualities: ["720p"]
        function edit_video_selection(rows) { return {errors: {}, filters: {}} }
 property int font_size: 12
 signal anonymousModeChanged(bool anonymous)
 property bool high_contrast: false
 property bool reduced_motion: false
 property bool dark_mode: false
 property string android_output_folder: ""
 property bool anonymous_mode: false
 property string core_style: "Material"
 }
 property QtObject bridge: QtObject { property bool isPremium: false }
 property QtObject backend: QtObject {
     property bool busy: false
     property var downloads: sampleModel
     property string request
     property bool accept: true
     signal lookupFinished(string outcome)
     function highlight_title_format(document, dark, highContrast) {}
     function start(kind, url) {
         request = kind + " " + url
         busy = accept
         return accept
     }
     function process_single_url(url, title, filters) { return start("video", url) }
     function process_model_url(url, title, filters) { return start("model", url) }
     function process_playlist_url(url, title, filters) { return start("playlist", url) }
     function finish(outcome) { busy = false; lookupFinished(outcome) }
 }

 AndroidDownloadsPage { id: page; objectName: "page"; anchors.fill: parent }
}
'''

class AndroidDownloadLayoutTests(unittest.TestCase):
    def setUp(self):
        self.engine = QQmlApplicationEngine()
        self.addCleanup(destroy_qml_engine, self.engine)
        self.model = sample_queue()
        self.engine.rootContext().setContextProperty("sampleModel", self.model)
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(e.toString() for e in errors))
        location = UI / "MobileLayoutTest.qml"
        self.engine.loadData(HARNESS.encode(), QUrl.fromLocalFile(str(location)))
        self.assertTrue(self.engine.rootObjects())
        self.window = self.engine.rootObjects()[0]
        self.page = self.window.findChild(QQuickItem, "page")
        self.queue = next(item for item in visual_items(self.page)
                          if item.objectName() == "mobileDownloadList")

    def test_retry_preserves_input_until_success_and_ignores_stale_completions(self):
        backend = self.window.property("backend")
        sheet = self.window.findChild(object, "mobileAddSheet")
        field = self.window.findChild(QQuickItem, "videoUrlInput")
        source = self.window.findChild(QQuickItem, "downloadSourceType")
        fetch = self.window.findChild(QQuickItem, "getVideoButton")
        status = self.window.findChild(QQuickItem, "lookupStatus")
        link = "  https://example.test/entry  "
        field.setProperty("text", link)
        sheet.open()
        QTest.qWait(250)
        backend.setProperty("accept", False)
        QMetaObject.invokeMethod(field, "accepted")
        self.assertTrue(sheet.property("visible"))
        self.assertEqual(field.property("text"), link)

        backend.setProperty("accept", True)
        for index, (kind, outcome) in enumerate(zip(("video", "model", "playlist"), ("empty", "failed", "stopped"))):
            with self.subTest(kind=kind, outcome=outcome):
                source.setProperty("currentIndex", index)
                QMetaObject.invokeMethod(field, "accepted")
                self.assertEqual(backend.property("request"), f"{kind} {link.strip()}")
                self.assertFalse(fetch.isEnabled())
                self.assertEqual(field.property("text"), link)
                backend.finish(outcome)
                QTest.qWait(300)
                self.assertFalse(sheet.property("visible"))
                self.assertTrue(status.isVisible())
                sheet.open()
                QTest.qWait(250)
                self.assertEqual(field.property("text"), link)
                self.assertEqual(fetch.property("text"), "Retry")
                self.assertTrue(fetch.isEnabled())

        QMetaObject.invokeMethod(field, "accepted")
        field.setProperty("text", "https://example.test/next")
        backend.finish("added")
        self.assertEqual(field.property("text"), "https://example.test/next")
        QMetaObject.invokeMethod(field, "accepted")
        backend.finish("added")
        self.assertEqual(field.property("text"), "")
        self.assertFalse(fetch.isEnabled())
        self.assertFalse(self.warnings, self.warnings)

    def test_anonymous_mode_hides_paths_and_inactive_input(self):
        settings = self.window.property("appSettings")
        field = self.window.findChild(QQuickItem, "videoUrlInput")
        field.setProperty("text", "https://example.test/entry")
        settings.setProperty("android_output_folder", "content://storage/tree/primary%3AMy%20Folder")
        self.assertEqual(self.page.property("currentOutputFolderName"), "My Folder")
        settings.setProperty("anonymous_mode", True)
        self.assertEqual(self.page.property("currentOutputFolderName"), "")
        self.assertNotIn("example", field.property("displayText"))
        settings.setProperty("anonymous_mode", False)
        self.assertEqual(field.property("displayText"), field.property("text"))
        settings.setProperty("android_output_folder", "content://storage/tree/%broken")
        self.assertEqual(self.page.property("currentOutputFolderName"), "Selected folder")
        self.assertFalse(self.warnings, self.warnings)

    def test_selection_tracks_eligible_rows_and_protects_active_transfers(self):
        self.page.setProperty("selectionMode", True)
        self.page.setProperty("expandedJob", "job0")
        QTest.qWait(50)
        start = self.page.findChild(QQuickItem, "downloadSelectedButton")
        card = self.queue.property("currentItem")
        self.assertFalse(start.isEnabled())
        self.model.set_all_selected(True)
        self.assertEqual(start.property("text"), "Download selected (3)")
        self.model.set_status("job0", "queued")
        self.assertEqual(start.property("text"), "Download selected (2)")
        for name in ("downloadRemoveButton", "downloadSelectCheck", "downloadQualityCombo"):
            self.assertFalse(card.findChild(QQuickItem, name).isEnabled(), name)
        self.assertTrue(card.findChild(QQuickItem, "downloadStartButton").isEnabled())
        self.model.set_status("job0", "finishing")
        self.assertFalse(card.findChild(QQuickItem, "downloadStartButton").isEnabled())
        for job in self.model.job_ids():
            self.model.remove_video(job)
        QTest.qWait(30)
        self.assertFalse(self.page.property("selectionMode"))
        self.assertEqual(self.page.property("expandedJob"), "")
        self.assertFalse(self.warnings, self.warnings)

    def test_queue_keeps_long_translated_actions_and_video_count_visible(self):
        manager = self.page.findChild(QQuickItem, "openDownloadManagerButton")
        clear = self.page.findChild(QQuickItem, "clearDownloadListButton")
        add = next(item for item in visual_items(self.page) if item.property("text") == "Add videos" and item.isVisible())
        count = next(item for item in visual_items(self.page) if item.property("text") == "7 videos")
        manager.setProperty("text", "Transferências")
        add.setProperty("text", "Adicionar vídeos")
        clear.setProperty("text", "Limpar lista de downloads")
        count.setProperty("text", "7 vídeos na fila")
        for width in (320, 400, 800):
            with self.subTest(width=width):
                self.window.resize(width, 720)
                QTest.qWait(50)
                for item in (manager, add, clear, count):
                    self.assertGreaterEqual(item.width() + 1, item.implicitWidth())
                    self.assertLessEqual(item.mapToScene(QPointF(item.width(), 0)).x(), width)
                self.assertFalse(count.property("truncated"))
        self.assertFalse(self.warnings, self.warnings)

    def test_queue_uses_available_space_and_details_expand(self):
        for width, height in [(320, 640), (400, 800), (800, 400), (600, 960), (1280, 800)]:
            with self.subTest(width=width, height=height):
                self.window.resize(width, height)
                QTest.qWait(50)
                self.assertLessEqual(self.queue.width(), width)
                self.assertGreater(self.queue.height(), height * .5)
                self.assertEqual(self.queue.property("count"), 7)
        self.window.resize(320, 640)
        self.page.setProperty("expandedJob", "job0")
        self.page.setProperty("selectionMode", True)
        QTest.qWait(50)
        combos = [item for item in visual_items(self.page) if item.property("currentText") == "720"]
        self.assertTrue(combos, "Expanded details preserve the selected quality")
        self.assertGreater(self.queue.height(), 200)
        self.assertEqual(self.warnings, [])

    def test_add_sheet_opens_and_filters_remain_available(self):
        self.window.resize(320, 640)
        button = next(item for item in visual_items(self.page) if item.property("text") == "Add videos")
        QMetaObject.invokeMethod(button, "clicked")
        QTest.qWait(300)
        sheet = self.window.findChild(object, "mobileAddSheet")
        self.assertTrue(sheet.property("visible"))
        editor = self.window.findChild(QQuickItem, "videoSelection")
        self.assertTrue(editor.isVisible())
        editor.setDraft({"title": {"op": "contains", "literal": "Example"},
                         "duration": {"op": "between", "lo": "1", "hi": "10"}}, False)
        QTest.qWait(60)
        scope = editor.findChild(QQuickItem, "listRangeButton")
        editor.change("scope", {"op": "between", "lo": "12", "hi": "120"})
        scope.forceActiveFocus()
        QTest.qWait(100)
        self.assertTrue(scope.property("checked"))
        self.assertTrue(scope.hasActiveFocus())
        self.assertLessEqual(scope.mapToScene(QPointF(0, scope.height())).y(), self.window.height() - 12)
        self.assertEqual(self.warnings, [])


if __name__ == "__main__":
    unittest.main()
