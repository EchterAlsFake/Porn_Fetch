"""Desktop keyboard workflows in the normal app shell with isolated, offline transfers."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


class DesktopShortcutTests(unittest.TestCase):
    def test_keyboard_workflow_in_production_window(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, XDG_CONFIG_HOME=directory + "/config", XDG_DATA_HOME=directory + "/data",
                       XDG_CACHE_HOME=directory + "/cache", PORN_FETCH_LOG_DIR=directory + "/logs #1",
                       QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QML_DISABLE_DISK_CACHE="1")
            env.pop("PORN_FETCH_TEST_ENV", None)
            bootstrap = """import sys
sys.argv = ["main.py", "--smoke-test"]
from src.backend.config import app_settings
app_settings.language = 1
from src.backend import application_startup as application
gui = application.initialize_gui()
from src.tests.integration.test_desktop_shortcuts import run_workflow
run_workflow(application, gui)
"""
            proc = subprocess.run([sys.executable, "-c", bootstrap],
                                  cwd=ROOT, env=env, text=True, capture_output=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout[-2000:] + proc.stderr[-6000:])


def run_workflow(application, gui):
    import traceback
    from unittest.mock import patch

    from PySide6.QtCore import QEvent, QObject, Qt, QTimer
    from PySide6.QtGui import QKeyEvent, QKeySequence
    from PySide6.QtQml import QQmlExpression, qmlContext
    from PySide6.QtTest import QTest

    from src.shared.media import VideoObject

    downloaded = []
    opened_folders = []
    errors = []

    def fetch(backend, url, title, filters):
        assert url == "https://www.pornhub.com/playlist/1234"
        for i in range(3):
            video = VideoObject(url, f"Sample {i}", "Creator", 2, [], "", f"media-{i}", None, [480], "pending",
                                identifier=str(i))
            backend._downloads_model.add_video(video, "480")
        return True

    def exercise(window):
        available = window.screen().availableGeometry()
        assert 0 < window.width() <= available.width(), (window.size(), available)
        assert 0 < window.height() <= available.height(), (window.size(), available)
        assert window.minimumWidth() <= window.width()
        assert window.minimumHeight() <= window.height()
        key = Qt.Key
        ctrl = Qt.ControlModifier
        def press(code, modifier=Qt.NoModifier):
            QTest.keyClick(window, code, modifier)
            QTest.qWait(20)

        def obj(name):
            item = window.findChild(QObject, name)
            assert item is not None, name
            return item

        def palette(query, execute=True):
            press(key.Key_K, ctrl)
            assert picker.property("visible"), "action picker did not open"
            assert window.activeFocusItem() == search
            for char in query:
                QTest.keyClick(window, char)
            QTest.qWait(20)
            assert obj("actionResults").property("count"), query
            if execute:
                press(key.Key_Return)
                QTest.qWait(320)
                assert not picker.property("visible"), query

        picker = obj("desktopActionPicker")
        search = obj("actionSearch")
        tabs = obj("mainNavigation")
        rows = obj("downloadList")
        backend = gui.engine.rootContext().contextProperty("backend")
        model = backend._downloads_model
        # A notification must dismiss Websites even with Queue already selected underneath.
        window.openDesktopPage(7)
        assert window.property("showingWebsites") and tabs.property("currentIndex") == 0
        gui.engine.rootContext().contextProperty("systemNotifier").activated.emit()
        assert not window.property("showingWebsites") and tabs.property("currentIndex") == 0
        tabs.setProperty("currentIndex", 4)
        window.requestActivate()
        press(key.Key_L, ctrl)
        video = obj("videoUrlInput")
        assert window.activeFocusItem() == video
        video.setProperty("text", "editable text")
        press(key.Key_A, ctrl)
        assert video.property("selectedText") == "editable text"
        palette("playlist url")
        playlist = obj("videoUrlInput")
        assert window.activeFocusItem() == playlist
        gui.app.clipboard().setText("https://www.pornhub.com/playlist/1234")
        press(key.Key_V, ctrl)
        press(key.Key_Return, ctrl)
        assert not model.rowCount(), "Modified Enter started an ordinary URL fetch"
        press(key.Key_Return)
        assert model.rowCount() == 3 and window.activeFocusItem() == playlist
        press(key.Key_F6)
        assert obj("downloadsPage").property("downloadShortcut"), "Download Selected missing native shortcut label"
        assert rows.property("activeFocus"), window.activeFocusItem().objectName()
        press(key.Key_Space)
        held = QKeyEvent(QEvent.KeyPress, key.Key_Space, Qt.NoModifier, " ", True)
        gui.app.sendEvent(window, held)
        assert model.selected_job_ids() == ["0"]
        press(key.Key_Down)
        press(key.Key_Down)
        press(key.Key_Space)
        assert model.selected_job_ids() == ["0", "2"], (model.selected_job_ids(), rows.property("currentIndex"), window.activeFocusItem().objectName())
        assert obj("downloadSelectedButton").property("text") == "Download selected (2)"
        press(key.Key_Return, ctrl)
        assert downloaded == ["0", "2"], downloaded
        press(key.Key_A, ctrl)
        assert model.selectedCount == 3
        press(key.Key_A, ctrl | Qt.ShiftModifier)
        assert model.selectedCount == 0
        press(key.Key_Space)
        press(key.Key_F1)
        assert picker.property("visible")
        press(key.Key_Return, ctrl)
        press(key.Key_L, ctrl)
        assert downloaded == ["0", "2"] and window.activeFocusItem() == search
        press(key.Key_Escape)
        QTest.qWait(320)
        assert rows.property("activeFocus")
        palette("output folder")
        assert opened_folders == [True]
        with patch("PySide6.QtGui.QDesktopServices.openUrl", return_value=True) as open_url:
            palette("logs")
            open_url.assert_called_once()
            folder = open_url.call_args.args[0]
            assert folder.isLocalFile()
            path = Path(folder.toLocalFile())
            assert path.samefile(os.environ["PORN_FETCH_LOG_DIR"])
            assert (path / "PornFetch.log").is_file()

            palette("system data")
            button = obj("openLogFolderButton")
            assert button.property("visible") and button.property("enabled")
            button.forceActiveFocus()
            open_url.return_value = False
            press(key.Key_Space)
            assert open_url.call_count == 2
            notice = backend.notifications.latest
            assert notice["key"] == "log-folder" and notice["severity"] == "warning"
            assert "PornFetch.log" in notice["message"]
            assert obj("directFeedbackDialog").property("visible")
            press(key.Key_Escape)
            QTest.qWait(320)
        for word in ("tracking", "history", "track", "theme", "dark"):
            palette(word)
            target = "darkModeSwitch" if word in ("theme", "dark") else "trackVideosCheckBox"
            assert window.activeFocusItem() == obj(target), word
        palette("output path")
        assert tabs.property("currentIndex") == 4 and window.activeFocusItem() == obj("outputPathInput")
        palette("focus download queue")
        QTest.keySequence(window, QKeySequence(QKeySequence.StandardKey.Back))
        assert tabs.property("currentIndex") == 4
        QTest.keySequence(window, QKeySequence(QKeySequence.StandardKey.Forward))
        assert tabs.property("currentIndex") == 0
        palette("edit custom title")
        assert window.activeFocusItem() == obj("downloadTitlePattern")
        obj("downloadTitleOptionsButton").clicked.emit()
        QTest.qWait(120)
        press(key.Key_L, ctrl)
        press(key.Key_Return, ctrl)
        assert obj("titleOptionsDialog").property("visible") and downloaded == ["0", "2"]
        press(key.Key_Escape)
        QTest.qWait(320)
        obj("downloadKeyboardButton").clicked.emit()
        QTest.qWait(100)
        assert picker.property("visible") and picker.property("reference")
        press(key.Key_Escape)
        QTest.qWait(320)
        palette("search providers")
        assert window.activeFocusItem() == obj("accountSearch")
        press(key.Key_F, ctrl)
        assert window.activeFocusItem() == obj("accountSearch")
        press(key.Key_L, ctrl)
        press(key.Key_F6, Qt.ShiftModifier)
        assert window.activeFocusItem() != video
        press(key.Key_F6)
        assert window.activeFocusItem() == video
        creators = obj("creatorsPage")
        QQmlExpression(qmlContext(creators), creators, "dataSource = previewModel").evaluate()
        palette("creators")
        press(key.Key_N, ctrl)
        assert obj("creatorSubscriptionDialog").property("visible")
        press(key.Key_Escape)
        QTest.qWait(320)
        creators.restoreSource("s1")
        QTest.qWait(40)
        scan = obj("creatorScanButton")
        assert scan.property("text") == "Scan now"
        press(key.Key_R, ctrl)
        assert scan.property("text") == "Stop scan"
        palette("recent scans")
        assert creators.property("historyOpen")
        press(key.Key_L, ctrl)
        model.remove_video("2")
        assert model.selectedCount == 0

        screenshots = os.environ.get("PF_SHORTCUT_PREVIEWS")
        if screenshots:
            settings = gui.engine.rootContext().contextProperty("appSettings")
            for width, height, dark, contrast, query, name in [
                (1360, 800, True, False, "folder", "dark"),
                (900, 600, False, False, "settings", "light"),
                (1050, 700, True, True, "", "contrast"),
            ]:
                settings.dark_mode = dark
                settings.high_contrast = contrast
                window.resize(width, height)
                palette(query, False)
                QTest.qWait(150)
                assert window.grabWindow().save(str(Path(screenshots) / (name + ".png")))
                press(key.Key_Escape)
                QTest.qWait(320)

    def opened(window, url):
        if url.fileName() != "Main.qml":
            return
        def check():
            try:
                exercise(window)
            except Exception:
                errors.append(traceback.format_exc())
        QTimer.singleShot(30, check)

    gui.engine.objectCreated.connect(opened)
    from src.backend.application import Backend
    with patch.object(Backend, "process_playlist_url", fetch), \
         patch.object(Backend, "download_video", lambda self, job, cleanup: downloaded.append(job)), \
         patch.object(Backend, "open_output_folder", lambda self: opened_folders.append(True)):
        application.main(gui)
    if errors:
        raise AssertionError(errors[0])
