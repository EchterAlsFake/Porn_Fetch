"""Exercise the targeted filter through Qt's actual logging callbacks."""

import io
import unittest
import warnings
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QLoggingCategory, qCCritical, qCWarning, qInstallMessageHandler, qWarning

from src.backend import qt_logging

WARNING = (
    "virtual void QtWaylandClient::QWaylandTextInputv3::disableSurface(wl_surface*) "
    "Trying to disable 0x555c58a75f60 but 0x0 is focused"
)


class QtLoggingTests(unittest.TestCase):
    def setUp(self):
        previous = qInstallMessageHandler(None)
        self.addCleanup(qInstallMessageHandler, previous)
        self.output = io.StringIO()
        self.system = SimpleNamespace(platform="linux", stderr=self.output, __stderr__=None)
        self.enterContext(patch.object(qt_logging, "sys", self.system))
        self.category = QLoggingCategory("qt.qpa.wayland.textinput")

    def install(self, platform="wayland"):
        restore = qt_logging.install_wayland_message_filter(platform)
        assert restore is not None
        self.addCleanup(restore)
        return restore

    def test_only_linux_wayland_backends_install_the_filter(self):
        original = Mock()
        qInstallMessageHandler(original)
        for system, platform in (("linux", "offscreen"), ("linux", "xcb"), ("linux", "waylandish"),
                                 ("darwin", "cocoa"), ("win32", "windows"), ("android", "wayland")):
            with self.subTest(system=system, platform=platform):
                self.system.platform = system
                self.assertIsNone(qt_logging.install_wayland_message_filter(platform))
                self.assertIs(qInstallMessageHandler(original), original)

    def test_only_unfocused_disable_warning_is_hidden(self):
        self.install()
        qCWarning(self.category, WARNING)
        self.assertEqual(self.output.getvalue(), "")

        different_focus = WARNING.replace("but 0x0", "but 0x1234")
        qCWarning(self.category, different_focus)
        qWarning("Unrelated QML warning")
        qCCritical(self.category, WARNING)
        other_category = QLoggingCategory("other.category")
        qCWarning(other_category, WARNING)

        output = self.output.getvalue()
        self.assertIn(different_focus, output)
        self.assertIn("Unrelated QML warning", output)
        self.assertIn("other.category: " + WARNING, output)
        self.assertEqual(output.count(WARNING), 2)

    def test_similar_warnings_remain_visible(self):
        self.install("wayland-egl")
        for message in ("extra context: " + WARNING, WARNING + " with details",
                        WARNING.replace("wl_surface*", "other*"), WARNING.replace("0x555c58a75f60", "0x0")):
            qCWarning(self.category, message)
            self.assertIn(message, self.output.getvalue())

    def test_existing_handler_is_preserved_and_installation_is_idempotent(self):
        original = Mock()
        qInstallMessageHandler(original)
        restore = self.install()
        self.assertIsNone(qt_logging.install_wayland_message_filter("wayland"))

        qCWarning(self.category, WARNING)
        original.assert_not_called()
        qWarning("Forwarded warning")
        original.assert_called_once()
        self.assertEqual(original.call_args.args[2], "Forwarded warning")
        restore()
        self.assertIs(qInstallMessageHandler(None), original)

    def test_restore_preserves_newer_handler_and_allows_reinstallation(self):
        restore = self.install()
        newer = Mock()
        qInstallMessageHandler(newer)
        restore()
        restore()
        qCWarning(self.category, WARNING)
        newer.assert_called_once()
        self.install()
        qCWarning(self.category, WARNING)
        newer.assert_called_once()
        qWarning("Forwarded again")
        self.assertEqual(newer.call_count, 2)

    def test_restored_stale_filter_is_transparent(self):
        restore = self.install()
        stale = qInstallMessageHandler(None)
        restore()
        self.assertIsNone(qInstallMessageHandler(stale))
        qCWarning(self.category, WARNING)
        self.assertIn(WARNING, self.output.getvalue())
        restore_new = self.install()
        restore_new()
        self.assertIsNone(qInstallMessageHandler(None))

    def test_gui_restores_previous_handler_even_if_teardown_fails(self):
        from src.backend.application_startup import Gui

        original = Mock()
        qInstallMessageHandler(original)
        gui = Gui(Mock(), Mock(), None, restore_qt_logging=self.install())

        def fail_cleanup(engine):
            qCWarning(self.category, WARNING)
            raise RuntimeError("Cleanup failed")

        with patch("src.backend.qml_lifecycle.destroy_qml_engine", fail_cleanup):
            with self.assertRaisesRegex(RuntimeError, "Cleanup failed"):
                gui.close()
        original.assert_not_called()
        self.assertIs(qInstallMessageHandler(None), original)

    def test_ordinary_logging_preserves_python_warning_deduplication(self):
        self.install()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("default")
            for _ in range(3):
                warnings.warn("Unrelated Python warning", UserWarning)
                qWarning("Ordinary Qt warning")
            self.assertEqual(len(caught), 1)
            qCCritical(self.category, "Critical Qt message")
            self.assertEqual(len(caught), 1)
        self.assertIn("Critical Qt message", self.output.getvalue())

    def test_missing_closed_and_broken_streams_use_original_stderr(self):
        self.install()
        closed = io.StringIO()
        closed.close()
        broken = Mock()
        broken.write.side_effect = BrokenPipeError
        self.system.__stderr__ = self.output
        for stream in (None, closed, broken):
            self.system.stderr = stream
            qWarning("Fallback diagnostic")
        self.assertEqual(self.output.getvalue().count("Fallback diagnostic"), 3)

    def test_unavailable_streams_and_descriptor_do_not_raise(self):
        self.install()
        self.system.stderr = None
        with patch.object(qt_logging.os, "write", side_effect=OSError) as write:
            qWarning("Last resort")
        write.assert_called_once()
        self.assertEqual(write.call_args.args[0], 2)
        self.assertIn(b"Last resort", write.call_args.args[1])

    def test_failed_previous_handler_and_formatter_fall_back_to_plain_text(self):
        qInstallMessageHandler(Mock(side_effect=RuntimeError("Handler failed")))
        self.install()
        with patch.object(qt_logging, "qFormatLogMessage", side_effect=ValueError):
            qWarning("Still visible")
        self.assertEqual(self.output.getvalue(), "Still visible\n")
