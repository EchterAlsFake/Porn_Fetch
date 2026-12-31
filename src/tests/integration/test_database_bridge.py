"""Integration checks for the Qt adapter around the database core."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from src.database.bridge import DatabaseBridge
from src.database.core import PocketBaseTracker


class DatabaseBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_dashboard_coalesces_changes_and_drops_stale_worker_results(self):
        started = asyncio.Event()
        release = asyncio.Event()
        snapshots = []
        results = []
        tracker = PocketBaseTracker()
        bridge = DatabaseBridge(tracker=tracker)
        self.addAsyncCleanup(bridge.close)
        bridge.dashboardReady.connect(results.append)

        async def read():
            snapshots.append(tracker.get_dashboard_stats())
            started.set()
            await release.wait()
            return snapshots[-1]

        with patch.object(tracker, "read_dashboard_stats", side_effect=read):
            bridge.requestDashboardStats()
            await asyncio.wait_for(started.wait(), 2)
            for i in range(10):
                tracker._videos[str(i)] = {"status": "completed"}
                bridge.requestDashboardStats()
            release.set()
            await asyncio.wait_for(bridge._dashboard_task, 2)
        self.assertEqual([stats["total"] for stats in snapshots], [0, 10])
        self.assertEqual(results, [tracker.get_dashboard_stats()])
        self.assertFalse(bridge.busy)

    async def test_dashboard_does_not_publish_after_close(self):
        tracker = PocketBaseTracker()
        bridge = DatabaseBridge(tracker=tracker)
        started = asyncio.Event()
        results = []
        bridge.dashboardReady.connect(results.append)

        async def read():
            started.set()
            await asyncio.Future()

        with patch.object(tracker, "read_dashboard_stats", side_effect=read):
            bridge.requestDashboardStats()
            await asyncio.wait_for(started.wait(), 2)
            await asyncio.wait_for(bridge.close(), 2)
            bridge.requestDashboardStats()
        self.assertFalse(bridge.busy)
        self.assertEqual(results, [])

    async def test_cold_refresh_reports_startup_failure_once_and_can_retry(self):
        tracker = PocketBaseTracker()
        service = AsyncMock()
        client = Mock(list_records=AsyncMock(return_value=[]))
        service.start.side_effect = [OSError("offline https://private.test/clip?token=secret"), OSError("retry"), client]
        tracker._service = service
        bridge = DatabaseBridge(tracker=tracker)
        self.addAsyncCleanup(bridge.close)
        messages = []
        bridge.initializationFailed.connect(messages.append)
        ready = asyncio.Event()
        bridge.busyChanged.connect(lambda: None if bridge.busy else ready.set())
        with self.assertLogs("src.database.tracker", level="WARNING") as logs:
            bridge.start()
            bridge.refresh()
            bridge.refresh()
            await asyncio.wait_for(ready.wait(), 2)
        self.assertEqual(len(messages), 1)
        self.assertTrue(bridge.historyReadFailed)
        self.assertIn("offline", messages[0])
        self.assertNotIn("private.test", str(messages) + str(logs.output))
        self.assertNotIn("secret", str(messages) + str(logs.output))
        service.start.assert_awaited_once()
        ready.clear()
        with self.assertLogs("src.database.tracker", level="WARNING"):
            bridge.refresh()
            await asyncio.wait_for(ready.wait(), 2)
        self.assertEqual(messages, [messages[0], "retry"])
        ready.clear()
        bridge.refresh()
        await asyncio.wait_for(ready.wait(), 2)
        self.assertEqual(service.start.await_count, 3)
        self.assertEqual(client.list_records.await_count, 2)
        self.assertFalse(bridge.historyReadFailed)
        self.assertEqual(len(messages), 2)

    async def test_concurrent_close_drains_writes_even_when_a_waiter_is_cancelled(self):
        saving = asyncio.Event()
        refreshing = asyncio.Event()
        async def refresh():
            refreshing.set()
            await asyncio.Future()
        write = asyncio.create_task(saving.wait())
        tracker = Mock(enabled=True, refresh_cache=refresh, close=AsyncMock())
        tracker.spawn_save_video.return_value = write
        bridge = DatabaseBridge(tracker=tracker)
        bridge.on_video_updated(Mock(pending_template=None))
        bridge.refresh()
        await refreshing.wait()
        first = asyncio.create_task(bridge.close())
        second = asyncio.create_task(bridge.close())
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.sleep(0)
        bridge.on_video_updated(Mock(pending_template=None))
        bridge.refresh()
        self.assertTrue(bridge.busy)
        tracker.close.assert_not_awaited()
        tracker.spawn_save_video.assert_called_once()
        saving.set()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await second
        await bridge.close()
        tracker.close.assert_awaited_once()
        self.assertTrue(write.result())
        self.assertIsNone(tracker.on_statistics_changed)
        self.assertFalse(bridge.busy)

    async def test_snapshot_and_refresh_failures_are_distinct_and_redacted(self):
        error = ValueError("invalid https://private.test/clip?token=secret")
        tracker = Mock(enabled=True, refresh_cache=AsyncMock(side_effect=error), close=AsyncMock())
        tracker.spawn_save_video.side_effect = error
        bridge = DatabaseBridge(tracker=tracker)
        self.addAsyncCleanup(bridge.close)
        messages = []
        bridge.initializationFailed.connect(messages.append)
        bridge.on_video_updated(Mock(pending_template=None))
        self.assertFalse(bridge.busy)
        self.assertFalse(bridge.historyReadFailed)
        ready = asyncio.Event()
        bridge.busyChanged.connect(lambda: None if bridge.busy else ready.set())
        bridge.refresh()
        bridge.refresh()
        await asyncio.wait_for(ready.wait(), 2)
        tracker.refresh_cache.assert_awaited_once()
        self.assertTrue(bridge.historyReadFailed)
        self.assertEqual(len(messages), 2)
        self.assertIn("save", messages[0])
        self.assertIn("refresh", messages[1])
        self.assertNotIn("secret", str(messages))

    async def test_busy_covers_startup_and_saving_until_both_finish(self):
        startup_done = asyncio.Event()
        save_done = asyncio.Event()
        startup = asyncio.create_task(startup_done.wait())
        save = asyncio.create_task(save_done.wait())
        tracker = Mock(enabled=True)
        tracker.schedule_startup.return_value = startup
        tracker.spawn_save_video.return_value = save
        bridge = DatabaseBridge(tracker=tracker)
        changes = []
        bridge.busyChanged.connect(lambda: changes.append(bridge.busy))

        bridge.start()
        video = Mock(pending_template="$title")
        bridge.on_video_updated(video)
        tracker.spawn_save_video.assert_not_called()
        video.pending_template = None
        bridge.on_video_updated(video)
        tracker.spawn_save_video.assert_called_once_with(video)
        self.assertTrue(bridge.busy)
        startup_done.set()
        await startup
        self.assertTrue(bridge.busy)
        save_done.set()
        await save
        self.assertFalse(bridge.busy)
        self.assertEqual(changes, [True, False])

    def test_database_bridge_wraps_tracker(self):
        tracker = PocketBaseTracker(enabled=False)
        bridge = DatabaseBridge(tracker=tracker)

        self.assertFalse(bridge._enabled)
        self.assertEqual(bridge.getDashboardStats()["total"], 0)
        self.assertEqual(bridge.getAvailableIterators(), [])
        self.assertEqual(bridge.getFailedVideosForIterator("https://test"), [])
        self.assertEqual(bridge._status_bucket("completed"), "successful")

    async def test_android_and_mobile_preview_do_not_start_or_save_tracking(self):
        for android, supported in ((True, True), (False, False)):
            with self.subTest(android=android, tracking_supported=supported), tempfile.TemporaryDirectory() as directory:
                data_path = Path(directory) / "history"
                with patch("src.database.bridge.IS_ANDROID", android), patch("src.database.bridge.app_settings") as settings:
                    # A persisted setting from an older installation must not re-enable tracking.
                    settings.track_videos = True
                    settings.pocketbase_data_path = str(data_path)
                    settings.legacy_database_path = str(Path(directory) / "legacy.sqlite3")
                    with patch("src.database.tracker.PocketBaseService") as service:
                        bridge = DatabaseBridge(tracking_supported=supported)
                        bridge.start()
                        bridge.on_video_updated(Mock())
                        await bridge.close()
                        service.assert_not_called()

                self.assertFalse(bridge._enabled)
                self.assertIsNone(bridge._service)
                self.assertIsNone(bridge.tracker._startup_task)
                self.assertEqual(bridge.tracker._tasks, set())
                self.assertFalse(bridge.getDashboardStats()["enabled"])
                self.assertEqual(bridge.getDashboardStats()["total"], 0)
                self.assertEqual(bridge.getAvailableIterators(), [])
                self.assertFalse(data_path.exists())

    def test_desktop_keeps_pocketbase_tracking_setting(self):
        with tempfile.TemporaryDirectory() as directory:
            for enabled in (True, False):
                with self.subTest(enabled=enabled), patch("src.database.bridge.IS_ANDROID", False):
                    with patch("src.database.bridge.app_settings") as settings:
                        settings.track_videos = enabled
                        settings.pocketbase_data_path = directory
                        settings.legacy_database_path = str(Path(directory) / "legacy.sqlite3")
                        with patch("src.database.tracker.PocketBaseService") as service:
                            bridge = DatabaseBridge()
                            self.assertEqual(bridge._enabled, enabled)
                            self.assertEqual(service.called, enabled)


if __name__ == "__main__":
    unittest.main()
