from __future__ import annotations

from PySide6.QtCore import QLocale, QObject, QSizeF, Qt, QUrl
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest

from src.shared.access import MAX_CONCURRENCY
from src.tests.integration.settings_support import SettingsGUITestBase


class TestPerformanceTabGUI(SettingsGUITestBase):
    """Verifies that every change made on the Performance settings tab modifies the actual settings file."""

    def test_nonzero_minimums(self):
        for control in ("downloadWorkersSpinBox", "videosConcurrencySpinBox", "pagesConcurrencySpinBox", "timeoutSpinBox"):
            with self.subTest(control=control):
                self.assertEqual(self.find_control(control).property("from"), 1)

    def test_mobile_and_desktop_show_the_full_saved_range(self):
        settings = self.settings_manager
        settings.timeout = 500
        settings.network_delay = 112
        settings.download_workers = MAX_CONCURRENCY
        settings.parallel_downloads = MAX_CONCURRENCY
        settings.retries = 80
        settings.speed_limit = 2.75
        self.qml_url = self.qml_url.resolved(QUrl("AndroidSettingsPage.qml"))
        mobile = self.load_settings_page()
        mobile.setProperty("section", 1)
        for page in (self.root, mobile):
            for name, value, maximum in (
                ("timeout", 500, 600), ("networkDelay", 112, 120), ("retries", 80, 100),
                ("downloadWorkers", MAX_CONCURRENCY, MAX_CONCURRENCY),
                ("parallelDownloads", MAX_CONCURRENCY, MAX_CONCURRENCY),
                ("speedLimit", 275, 10000),
            ):
                with self.subTest(page=page.objectName(), setting=name):
                    box = page.findChild(QObject, name + "SpinBox")
                    self.assertIsNotNone(box)
                    self.assertEqual(box.property("to"), maximum)
                    self.assertEqual(box.property("value"), value)
        self.bridge.set_premium(False)
        self.assertEqual(mobile.findChild(QObject, "parallelDownloadsSpinBox").property("to"), 1)
        self.assert_file_value("Performance/semaphore", MAX_CONCURRENCY)

    def test_decimal_keyboard_accepts_locale_and_discards_incomplete_edit(self):
        window = QQuickWindow()
        window.resize(970, 660)
        self.root.setParentItem(window.contentItem())
        self.root.setSize(QSizeF(window.size()))
        self.root.setProperty("section", 1)
        self.addCleanup(window.close)
        window.show()
        QTest.qWait(50)
        box = self.find_control("speedLimitSpinBox")
        box.setProperty("locale", QLocale("de_DE"))
        box.forceActiveFocus()
        QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
        for key in (Qt.Key_2, Qt.Key_Comma, Qt.Key_7, Qt.Key_5, Qt.Key_Return):
            QTest.keyClick(window, key)
        self.assert_file_value("Performance/speed_limit", 2.75)
        QTest.keyClick(window, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClick(window, Qt.Key_Backspace)
        self.find_control("downloadWorkersSpinBox").forceActiveFocus()
        self.assertEqual(box.property("displayText"), "2,75")
        self.assert_file_value("Performance/speed_limit", 2.75)

    def test_download_workers_spinbox(self) -> None:
        self.simulate_spinbox("downloadWorkersSpinBox", 32)
        self.assertEqual(self.settings_manager.download_workers, 32)
        self.assert_file_value("Performance/download_workers", 32)

    def test_network_delay_spinbox(self) -> None:
        self.simulate_spinbox("networkDelaySpinBox", 5)
        self.assertEqual(self.settings_manager.network_delay, 5)
        self.assert_file_value("Performance/network_delay", 5)

    def test_parallel_downloads_spinbox(self) -> None:
        self.simulate_spinbox("parallelDownloadsSpinBox", 4)
        self.assertEqual(self.settings_manager.parallel_downloads, 4)
        self.assert_file_value("Performance/semaphore", 4)

    def test_parallel_downloads_are_locked_to_one_without_premium(self) -> None:
        self.bridge.set_premium(False)
        control = self.find_control("parallelDownloadsSpinBox")
        self.assertEqual(control.property("to"), 1)
        self.simulate_spinbox("parallelDownloadsSpinBox", 2)
        self.assertEqual(self.settings_manager.parallel_downloads, 1)
        self.bridge.set_premium(True)
        self.simulate_spinbox("parallelDownloadsSpinBox", 3)
        self.assertEqual(self.settings_manager.parallel_downloads, 3)

    def test_retries_spinbox(self) -> None:
        self.simulate_spinbox("retriesSpinBox", 8)
        self.assertEqual(self.settings_manager.retries, 8)
        self.assert_file_value("Performance/retries", 8)

    def test_timeout_spinbox(self) -> None:
        self.simulate_spinbox("timeoutSpinBox", 25)
        self.assertEqual(self.settings_manager.timeout, 25)
        self.assert_file_value("Performance/timeout", 25)

    def test_processing_delay_spinbox(self) -> None:
        self.simulate_spinbox("processingDelaySpinBox", 3)
        self.assertEqual(self.settings_manager.processing_delay, 3)
        self.assert_file_value("Performance/processing_delay", 3)

    def test_speed_limit_decimal_spinbox(self) -> None:
        self.simulate_decimal_spinbox("speedLimitSpinBox", 14.5)
        self.assertAlmostEqual(self.settings_manager.speed_limit, 14.5, places=2)
        self.assert_file_value("Performance/speed_limit", 14.5)

    def test_videos_concurrency_spinbox(self) -> None:
        self.simulate_spinbox("videosConcurrencySpinBox", 16)
        self.assertEqual(self.settings_manager.videos_concurrency, 16)
        self.assert_file_value("Performance/videos_concurrency", 16)

    def test_pages_concurrency_spinbox(self) -> None:
        self.simulate_spinbox("pagesConcurrencySpinBox", 5)
        self.assertEqual(self.settings_manager.pages_concurrency, 5)
        self.assert_file_value("Performance/pages_concurrency", 5)

    def test_response_cache_size_spinbox(self) -> None:
        self.simulate_spinbox("responseCacheSizeSpinBox", 64)
        self.assertEqual(self.settings_manager.response_cache_size, 64)
        self.assert_file_value("Performance/response_cache_size", 64)

    def test_response_cache_ttl_spinbox(self) -> None:
        self.simulate_spinbox("responseCacheTTLSpinBox", 600)
        self.assertEqual(self.settings_manager.response_cache_ttl, 600)
        self.assert_file_value("Performance/response_cache_ttl", 600)

    def test_segment_cache_size_spinbox(self) -> None:
        self.simulate_spinbox("segmentCacheSizeSpinBox", 16)
        self.assertEqual(self.settings_manager.segment_cache_size, 16)
        self.assert_file_value("Performance/segment_cache_size", 16)

    def test_segment_cache_ttl_spinbox(self) -> None:
        self.simulate_spinbox("segmentCacheTTLSpinBox", 900)
        self.assertEqual(self.settings_manager.segment_cache_ttl, 900)
        self.assert_file_value("Performance/segment_cache_ttl", 900)

    def test_request_initial_retry_delay_decimal_spinbox(self) -> None:
        self.simulate_decimal_spinbox("requestInitialRetryDelaySpinBox", 1.75)
        self.assertAlmostEqual(self.settings_manager.request_initial_retry_delay, 1.75, places=2)
        self.assert_file_value("Performance/request_initial_retry_delay", 1.75)

    def test_request_retry_max_delay_decimal_spinbox(self) -> None:
        self.simulate_decimal_spinbox("requestRetryMaxDelaySpinBox", 45.0)
        self.assertAlmostEqual(self.settings_manager.request_retry_max_delay, 45.0, places=2)
        self.assert_file_value("Performance/request_retry_max_delay", 45.0)

    def test_request_retry_multiplier_decimal_spinbox(self) -> None:
        self.simulate_decimal_spinbox("requestRetryMultiplierSpinBox", 3.5)
        self.assertAlmostEqual(self.settings_manager.request_retry_multiplier, 3.5, places=2)
        self.assert_file_value("Performance/request_retry_multiplier", 3.5)

    def test_request_retry_jitter_decimal_spinbox(self) -> None:
        self.simulate_decimal_spinbox("requestRetryJitterSpinBox", 0.8)
        self.assertAlmostEqual(self.settings_manager.request_retry_jitter, 0.8, places=2)
        self.assert_file_value("Performance/request_retry_jitter", 0.8)

