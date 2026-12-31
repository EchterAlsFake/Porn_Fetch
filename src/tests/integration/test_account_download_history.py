"""Account listings through the GUI queue and shared history, with synthetic media."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("PORN_FETCH_TEST_ENV", "1")

from PySide6.QtCore import QSettings

from src.backend.config import SettingsManager
from src.backend.license_bridge import LicenseBridge
from src.cli.settings import CliSettings
from src.cli.tracker import close_cli_tracker, load_cli_history
from src.database.bridge import DatabaseBridge
from src.database.tracker import PocketBaseTracker
from src.licensing import LicenseStatus
from src.shared.file_integrity import file_sha256
from src.tests.integration.test_download_queue import video as fixture_video
from src.tests.integration.test_license_integration import FakeLicenseClient
from src.tests.support.backend import make_account_backend

BINARY = os.environ.get("PORN_FETCH_TEST_POCKETBASE")
WATCH = "https://www.pornhub.com/view_video.php?viewkey=example"


class AccountDownloadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = str(self.root / "settings.ini")
        settings = self.settings = SettingsManager(QSettings(self.profile, QSettings.IniFormat))
        settings.output_path = str(self.root / "videos")
        settings.pocketbase_data_path = str(self.root / "history")
        settings.track_videos = True
        settings.write_metadata = False
        settings.require_protected_connection = False
        settings.quality = 0  # Best
        settings.parallel_downloads = 3
        for module in ("application", "download_manager", "video_processor"):
            self.enterContext(patch(f"src.backend.{module}.app_settings", settings))
        self.enterContext(patch("src.backend.application.TEMP_DIRECTORY_STATES", self.root / "states"))
        self.enterContext(patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", self.root / "segments"))
        backend = self.backend = make_account_backend(self.root / "account")
        backend._account_states["pornhub"] = {"phase": "connected", "configured": True}
        settings.parallelDownloadsChanged.connect(backend.update_parallel_downloads)
        self.client = FakeLicenseClient()
        self.bridge = LicenseBridge(self.client)
        self.addAsyncCleanup(self.bridge.close)
        backend.set_license_bridge(self.bridge)
        self.client.status = LicenseStatus("valid", True)
        await self.bridge._run_check(force=True)

    async def queue_favorite(self):
        async def favorites():
            yield SimpleNamespace(core=SimpleNamespace(account_only=True), url=WATCH + "&token=private",
                                  title="Example", video_id="example")

        async def metadata(video):
            item = fixture_video("example")
            item.url = WATCH
            item.qualities = [720, 1080]
            item.selected_quality = None
            item.source_video = video
            return item

        self.player = SimpleNamespace(url=WATCH, is_hls=False)
        self.resolve = self.enterContext(patch("src.backend.clients.get_video", AsyncMock(return_value=self.player)))
        self.enterContext(patch("src.backend.clients.load_video_attributes", side_effect=metadata))
        with patch("src.backend.account_controller.get_account_video_iterator", return_value=(favorites(), "Favorites")):
            self.backend.fetch_account_videos("pornhub", "favorites")
            fetch = self.backend._account_fetch_task
            assert fetch is not None
            await fetch
        job, = self.backend.downloads.job_ids()
        row = self.backend.downloads.get_video(job)
        self.assertTrue(row.is_from_account)
        self.assertEqual(row.selected_quality, "1080")
        self.resolve.assert_awaited_once_with(WATCH)
        return row

    @staticmethod
    async def transfer(source, output, quality, *args, **kwargs):
        output.write_bytes(b"fixture video")
        return True

    async def test_access_change_while_waiting_rechecks_quality_and_keeps_saved_preferences(self):
        row = await self.queue_favorite()

        # A queued job must re-evaluate access after getting its slot.
        blocked = self.backend._download_semaphore = asyncio.Semaphore(0)
        with patch("src.backend.download_executor.transfer_media", side_effect=self.transfer) as send:
            self.backend.download_video(row.identifier)
            task = self.backend._download_tasks[row.identifier]
            await asyncio.sleep(0)
            try:
                self.client.status = LicenseStatus("expired_grace", False)
                await self.bridge._run_check(force=True)
                self.assertEqual(self.settings.parallel_downloads, 1)
                self.assertEqual(self.settings.quality, 6)
            finally:
                blocked.release()
                await asyncio.wait_for(task, 5)
            self.assertEqual(row.status, "completed")
            send.assert_awaited_once()
            self.assertEqual(send.await_args_list[0].args[:3], (self.player, row.output_path, "720"))
        self.assertEqual(self.resolve.await_count, 2)
        self.assertTrue(all(call.args == (WATCH,) for call in self.resolve.await_args_list))
        self.settings.sync()
        reopened = SettingsManager(QSettings(self.profile, QSettings.IniFormat))
        self.assertEqual(reopened.quality, 0)
        self.assertEqual(reopened.parallel_downloads, 3)

    @unittest.skipUnless(BINARY, "Set PORN_FETCH_TEST_POCKETBASE to exercise shared history")
    async def test_gui_completion_drains_to_cli_history_without_account_parameters(self):
        tracker = PocketBaseTracker(self.settings.pocketbase_data_path, enabled=self.settings.track_videos,
                                    binary_path=BINARY)
        database = DatabaseBridge(tracker=tracker)
        self.addAsyncCleanup(database.close)
        self.backend.bind_database_bridge(database)
        row = await self.queue_favorite()

        with patch("src.backend.download_executor.transfer_media", side_effect=self.transfer):
            self.backend.download_video(row.identifier)
            await asyncio.wait_for(self.backend._download_tasks[row.identifier], 5)
        await database.close()
        self.assertEqual(row.status, "completed")
        self.assertFalse(database.busy)
        self.assertFalse(tracker.is_running)

        self.addAsyncCleanup(close_cli_tracker)
        cli = CliSettings(track_videos=False, pocketbase_binary=BINARY,
                          pocketbase_data_path=self.settings.pocketbase_data_path,
                          legacy_database_path=str(self.root / "legacy.db"))
        history = await load_cli_history(cli)
        self.assertEqual(list(history._videos), [WATCH])
        record = history._videos[WATCH]
        self.assertNotIn("token=private", str(record))
        self.assertTrue(record["is_from_account"])
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["selected_quality"], "1080")
        self.assertEqual(record["sha256"], file_sha256(row.output_path))
        verified = await history.verify_existing(WATCH + "&token=replaced", row.output_path)
        assert verified is not None
        self.assertEqual(verified[0], record["sha256"])
