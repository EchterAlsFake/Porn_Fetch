"""Exercise live filename highlighting through the real QML editor and backend slot."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"

from PySide6.QtCore import Property, QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QTextCharFormat, QTextDocument
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickTextDocument  # noqa: F401
from PySide6.QtTest import QTest

from src.backend.application import Backend
from src.backend.title_highlighter import TitleFormatHighlighter
from src.shared.download_options import PLACEHOLDERS


class EditorBackend(QObject):
    inputErrorsChanged = Signal()
    showMessage = Signal(str)

    def __init__(self):
        super().__init__()
        self._title_highlighters = {}
        self._input_errors = {}

    @Property("QVariantMap", notify=inputErrorsChanged)
    def inputErrors(self):
        return dict(self._input_errors)

    @Slot(str)
    def clear_input_error(self, field):
        Backend.clear_input_error(self, field)

    @Slot(QObject, bool, bool)
    def highlight_title_format(self, document, dark, high_contrast):
        Backend.highlight_title_format(self, document, dark, high_contrast)


class TitleFormattingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_initial_theme_is_ready_and_reapplied_only_when_changed(self):
        document = QTextDocument("$title")
        highlighter = TitleFormatHighlighter(document)
        self.assertEqual(document.firstBlock().layout().formats()[0].length, 6)
        with patch.object(highlighter, "rehighlight", wraps=highlighter.rehighlight) as refresh:
            highlighter.set_theme(True, False)
            refresh.assert_not_called()
            highlighter.set_theme(False, True)
            highlighter.set_theme(False, True)
            refresh.assert_called_once()
        formats = document.firstBlock().layout().formats()
        self.assertEqual(formats[0].format.foreground().color().name(), "#000080")

    def test_contrast_at_minimum_light_brightness_and_other_modes(self):
        def luminance(color):
            def linear(c):
                return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            return 0.05 + sum(weight * linear(channel) for weight, channel in
                              zip((0.2126, 0.7152, 0.0722), color.getRgbF()))

        document = QTextDocument("$title $$ $unknown")
        highlighter = TitleFormatHighlighter(document)
        for dark, contrast, surface in ((False, False, "#bfbfbf"), (True, False, "#1e1e24"),
                                        (False, True, "#ffffff"), (True, True, "#000000")):
            highlighter.set_theme(dark, contrast)
            background = luminance(QColor(surface))
            formats = document.firstBlock().layout().formats()
            self.assertEqual(len(formats), 3)
            for entry in formats:
                foreground = luminance(entry.format.foreground().color())
                self.assertGreaterEqual(max(background, foreground) / min(background, foreground), 4.5)

    def test_malformed_expressions_and_paths_do_not_swallow_neighbors(self):
        document = QTextDocument()
        highlighter = TitleFormatHighlighter(document)
        for text, expected in (
            ("👩🏽‍💻 ${author.name} $title ${publish_date:%Y}", ["${author.name}", "${publish_date:%Y}"]),
            ("${title $video_id ${bad name} $9", ["${title", "${bad name}", "$9"]),
            ("😀/${oops/../$title/", ["${oops", "..", "/"]),
            ("${publish_date:%Y/%m/%d}/$title", ["${publish_date:%Y/%m/%d}"]),
            ("../$author/../$title\\", ["..", "..", "\\"]),
            ("$${title} $$ $title..mp4 $", ["$"]),
            ("$author/$index - ${title}_$video_id", []),
            (" ".join(f"${name} ${{{name}}}" for name in sorted(PLACEHOLDERS)), []),
        ):
            with self.subTest(text=text):
                document.setPlainText(text)
                highlighter.rehighlight()
                encoded = text.encode("utf-16-le")
                errors = [encoded[f.start * 2:(f.start + f.length) * 2].decode("utf-16-le")
                          for f in document.firstBlock().layout().formats()
                          if f.format.underlineStyle() == QTextCharFormat.UnderlineStyle.WaveUnderline]
                self.assertEqual(errors, expected)

    def test_pasted_lines_do_not_create_artificial_path_boundaries(self):
        document = QTextDocument("$author/\n../$title")
        highlighter = TitleFormatHighlighter(document)
        highlighter.rehighlight()
        for block in (document.firstBlock(), document.lastBlock()):
            self.assertFalse(any(f.format.underlineStyle() == QTextCharFormat.UnderlineStyle.WaveUnderline
                                 for f in block.layout().formats()))

    def test_typing_highlights_tokens_without_changing_the_template(self):
        backend = EditorBackend()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("backend", backend)
        warnings = []
        engine.warnings.connect(lambda messages: warnings.extend(str(e) for e in messages))
        ui = Path(__file__).resolve().parents[2] / "frontend/UI/TitleFixture.qml"
        engine.loadData(b"""import QtQuick
import QtQuick.Controls
ApplicationWindow {
    visible: true; width: 500; height: 220
    TitleFormatField { objectName: "editor"; width: parent.width - 32; x: 16; y: 16 }
}""", QUrl.fromLocalFile(str(ui)))
        self.assertTrue(engine.rootObjects(), warnings)
        window = engine.rootObjects()[0]
        field = window.findChild(QObject, "editor")
        text = "\U0001f600 $title ${author} $$ $unknown $"
        field.setProperty("text", text)
        QTest.qWait(30)
        document = field.property("textDocument").textDocument()
        formats = document.firstBlock().layout().formats()
        self.assertEqual(document.toPlainText(), text)
        # The emoji occupies two UTF-16 units; the first token starts at 3.
        self.assertEqual(formats[0].start, 3)
        errors = [f for f in formats if f.format.underlineStyle() == QTextCharFormat.WaveUnderline]
        self.assertEqual(len(errors), 2)

        backend._input_errors = {"filters": "Filter error", "video": "URL error"}
        self.assertFalse(Backend._start_filtered_fetch(backend, None, "", text, {}, "single"))
        self.assertIn("Invalid title template", field.property("validationError"))
        window.requestActivate()
        field.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
        for character in "$video_id":
            QTest.keyClick(window, character)
        QTest.qWait(30)
        self.assertEqual(document.toPlainText(), "$video_id")
        self.assertEqual(field.property("validationError"), "")
        self.assertEqual(backend._input_errors, {"filters": "Filter error", "video": "URL error"})
        formats = document.firstBlock().layout().formats()
        self.assertEqual(len(formats), 1)
        self.assertNotEqual(formats[0].format.underlineStyle(), QTextCharFormat.WaveUnderline)
        self.assertEqual(warnings, [])
        window.close()
        from src.backend.qml_lifecycle import destroy_qml_engine
        destroy_qml_engine(engine)
        self.assertFalse(backend._title_highlighters)
