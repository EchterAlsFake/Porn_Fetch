"""GUI feature boundaries; no license-service lifecycle or real HTTP requests."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import QObject, QSettings

from src.backend.application import Backend
from src.backend.config import SettingsManager
from src.backend.download_manager import DownloadListModel
from src.backend.license_bridge import LicenseBridge
from src.backend.video_processor import ProcessVideos
from src.licensing import LicenseStatus
from src.shared.access import public_collection_items
from src.shared.media import VideoFilters
from src.tests.integration.test_download_queue import video
from src.tests.integration.test_license_integration import FakeLicenseClient


async def source():
    for index in range(12):
        yield index


class GuiPremiumFeatures(unittest.IsolatedAsyncioTestCase):
    def test_premium_unlock_keeps_saved_quality(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "settings.ini")
            for quality in (6, 5, 8):
                settings = SettingsManager(QSettings(path, QSettings.IniFormat))
                settings.quality = quality
                settings.apply_premium_quality_default()
                self.assertEqual(settings.quality, quality)

    def test_first_premium_access_selects_best_once_and_preserves_later_choices(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "settings.ini")
            settings = SettingsManager(QSettings(path, QSettings.IniFormat))
            backend = SimpleNamespace(has_premium_access=lambda: False)
            with patch("src.backend.application.app_settings", settings):
                Backend._apply_premium_quality_default(backend)
                self.assertEqual(settings.quality, 5)
                backend.has_premium_access = lambda: True
                Backend._apply_premium_quality_default(backend)
                self.assertEqual(settings.mappings_quality[settings.quality], "best")
                settings.quality = 8
                Backend._apply_premium_quality_default(backend)
                self.assertEqual(settings.quality, 8)
            settings.sync()
            reloaded = SettingsManager(QSettings(path, QSettings.IniFormat))
            reloaded.apply_premium_quality_default()
            self.assertEqual(reloaded.quality, 8)

    async def test_saved_premium_quality_survives_startup_and_license_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "settings.ini")
            saved = SettingsManager(QSettings(path, QSettings.IniFormat))
            saved.apply_premium_quality_default()
            settings = SettingsManager(QSettings(path, QSettings.IniFormat))

            backend = Backend.__new__(Backend)
            QObject.__init__(backend)
            backend._enforce_parallel_access = Mock()
            backend._update_activity = Mock()
            backend._prepared_items = 0
            client = FakeLicenseClient()
            client.status = LicenseStatus("valid", True)
            bridge = LicenseBridge(client)
            self.addAsyncCleanup(bridge.close)

            with patch("src.backend.application.app_settings", settings), \
                 patch("src.backend.download_manager.app_settings", settings):
                backend._downloads_model = DownloadListModel(backend, premium_access=backend.has_premium_access)
                backend.set_license_bridge(bridge)
                self.assertEqual(settings.quality, 6)
                self.assertEqual(settings.get_int("Video/quality"), 0)

                item = video("quality-preference")
                item.qualities = [720, 1080]
                backend.video_added_signal(item)
                self.assertEqual(item.selected_quality, "720")

                startup = bridge.start()
                assert startup is not None
                await startup
                self.assertEqual(settings.quality, 0)
                self.assertEqual(item.selected_quality, "1080")

                client.status = LicenseStatus("expired_grace", False)
                await bridge._run_check(force=True)
                self.assertEqual(settings.quality, 6)
                self.assertEqual(item.selected_quality, "720")
                self.assertEqual(settings.get_int("Video/quality"), 0)

                backend.set_default_quality(6)
                client.status = LicenseStatus("valid", True)
                await bridge._run_check(force=True)
                self.assertEqual(settings.quality, 6)
                self.assertEqual(settings.get_int("Video/quality"), 6)

    async def test_live_download_fixture_uses_the_same_entitlement_in_qml_and_backend(self):
        from PySide6.QtGui import QGuiApplication

        from src.tests.smoke.download_gui import DownloadWindow

        app = QGuiApplication.instance() or QGuiApplication([])
        for premium in (False, True):
            gui = DownloadWindow(5, self.enterContext(tempfile.TemporaryDirectory()), premium=premium)
            try:
                self.assertEqual(gui.backend.has_premium_access(), premium)
                self.assertEqual(gui.backend.downloads.has_premium_access(), premium)
                assert gui.backend._license_bridge is not None
                self.assertFalse(gui.backend._license_bridge.busy)
                await gui.backend._license_bridge.close()
                self.assertEqual(gui.window.property("bridge").property("isPremium"), premium)
            finally:
                await gui.shutdown()
        app.processEvents()

    async def test_public_profiles_and_playlists_are_capped_but_account_lists_are_not(self):
        from src.shared.provider_routing import ContentKind

        for premium in (False, True):
            fetched = []

            async def process(**options):
                fetched.extend([item async for item in options["iterator"]])

            backend = SimpleNamespace(has_premium_access=lambda: premium, notifications=Mock(),
                                      tr=lambda text: text, process_videos=process, showMessage=Mock(),
                                      _iterator_display_name=lambda *args: "source", logger=Mock(),
                                      accountFetchStateChanged=Mock(), _account_fetch_in_progress=False,
                                      _fetch_stop=asyncio.Event(), _account_generation={}, _account_jobs={},
                                      _preparation_had_errors=False, _prepared_items=0)
            for kind, method in ((ContentKind.PROFILE, Backend._process_model_url),
                                 (ContentKind.COLLECTION, Backend._process_playlist_url)):
                fetched.clear()
                with patch("src.backend.application.route_url", return_value=SimpleNamespace(kind=kind, provider="pornhub", profile_mode=None)), \
                     patch("src.backend.application.resolve_container", AsyncMock(return_value=object())), \
                     patch("src.backend.application.container_stream", side_effect=lambda *a, **kw: source()), \
                     patch("src.backend.application.clients.client_for", return_value=object()):
                    await method(backend, "https://example.test/collection", "", VideoFilters())
                self.assertEqual(fetched, list(range(12 if premium else 5)))
            fetched.clear()
            with patch("src.backend.account_controller.get_account_video_iterator", return_value=(source(), "Account playlist")):
                await Backend._run_fetch_account_videos(backend, "PornHub", "playlist", "account-playlist")
            self.assertEqual(fetched, list(range(12)))

    async def test_previously_loaded_public_rows_beyond_preview_cannot_start_for_free(self):
        item = video("old-public-row")
        item.origin_iterator_url = "https://example.test/channel"
        item.index = 6
        backend = SimpleNamespace(_is_shutting_down=False, _download_tasks={},
                                  _downloads_model=Mock(get_video=Mock(return_value=item)),
                                  has_premium_access=lambda: False, notifications=Mock(),
                                  tr=lambda text: text, _spawn=Mock())
        Backend.download_video(backend, item.identifier)
        backend._spawn.assert_not_called()
        self.assertEqual(backend.notifications.publish.call_args.kwargs["key"], "bulk-preview")

    async def test_range_cannot_skip_past_free_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = SimpleNamespace(retries=1, output_path=directory, result_limit=100,
                                       log_level=1, log_level_map={1: "INFO"}, processing_delay=0)
            with patch("src.backend.video_processor.app_settings", settings):
                manager = Mock()
                processor = ProcessVideos(public_collection_items(source(), False), "$title",
                                          VideoFilters(start_index=6), manager, asyncio.Event())
                processor.process_single_video = AsyncMock()
                await processor.start_processing()
                processor.process_single_video.assert_not_awaited()
                manager.add_video.assert_not_called()

    async def test_parallel_setting_and_runtime_limit_follow_entitlement(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = SettingsManager(QSettings(str(Path(directory) / "settings.ini"), QSettings.IniFormat))
            backend = Backend.__new__(Backend)
            QObject.__init__(backend)
            client = FakeLicenseClient()
            client.status = LicenseStatus("valid", True)
            bridge = LicenseBridge(client)
            self.addAsyncCleanup(bridge.close)
            backend._download_tasks = {}
            backend._downloads_model = Mock()
            backend.creator_bridge = Mock()
            backend._update_activity = Mock()
            backend.notifications = Mock()
            with patch("src.backend.application.app_settings", settings):
                settings.parallel_downloads = 4
                settings.parallelDownloadsChanged.connect(backend.update_parallel_downloads)
                backend.set_license_bridge(bridge)
                self.assertEqual(settings.parallel_downloads, 1)
                self.assertEqual(backend._download_semaphore._value, 1)
                backend.set_parallel_downloads(2)
                self.assertEqual(settings.parallel_downloads, 1)
                self.assertEqual(settings.get_int("Performance/semaphore"), 4)
                startup = bridge.start()
                assert startup is not None
                await startup
                self.assertEqual(settings.parallel_downloads, 4)
                self.assertEqual(backend._download_semaphore._value, 4)
                backend._downloads_model.reset_mock()
                backend.creator_bridge.reset_mock()
                check = bridge._start(bridge._run_check)
                assert check is not None
                await check
                backend._downloads_model.enforce_quality_access.assert_not_called()
                backend.creator_bridge.refreshAccess.assert_not_called()
                backend.set_parallel_downloads(3)
                self.assertEqual(settings.parallel_downloads, 3)
                self.assertEqual(backend._download_semaphore._value, 3)
                client.status = LicenseStatus("expired_grace", False)
                await bridge._run_check()
                self.assertEqual(settings.parallel_downloads, 1)
                self.assertEqual(backend._download_semaphore._value, 1)
                settings.sync()
                reloaded = SettingsManager(QSettings(str(Path(directory) / "settings.ini"), QSettings.IniFormat))
                self.assertEqual(reloaded.parallel_downloads, 3)
