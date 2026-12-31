"""Offline checks of update cancellation, handoff and staging ownership."""
import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.backend import update_cache, update_service
from src.backend.update_service import AutoUpdater, CheckUpdates, launch_maintenance_tool
from src.shared import android_updates
from src.shared.update_channels import UpdateUnavailable


class UpdateLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_drains_android_worker_before_retry_and_blocks_late_handoff(self):
        started = threading.Event()
        release = threading.Event()
        attempts = []

        def prepare(settings, current, progress, cancel, offer):
            attempts.append(cancel)
            if len(attempts) == 1:
                started.set()
                cancel.wait(3)
                progress(100, 100)
                release.wait(3)
            return {"version": "5.0", "abi": "arm64-v8a"}

        updater = AutoUpdater()
        events = []
        updater.finished.connect(lambda: events.append("finished"))
        updater.updateProgress.connect(lambda count, total: events.append((count, total)))
        with (patch.object(android_updates, "is_android_device", return_value=True),
              patch.object(android_updates, "prepare_install", prepare),
              patch.object(android_updates, "request_install") as install):
            task = asyncio.create_task(updater.run())
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                task.cancel()
                self.assertTrue(await asyncio.to_thread(attempts[0].wait, 2))
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                self.assertEqual(events, [])
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(events, [(0, 0), "finished"])
            install.assert_not_called()
            await updater.run()
            self.assertIsNot(attempts[0], attempts[1])
            self.assertTrue(attempts[0].is_set())
            self.assertFalse(attempts[1].is_set())
            install.assert_called_once_with({"version": "5.0", "abi": "arm64-v8a"})

    async def test_required_stable_feed_and_optional_beta(self):
        missing = SimpleNamespace(status_code=404)
        with patch.object(update_service.service_core, "request", return_value=missing):
            self.assertIsNone(await CheckUpdates._check_repository("beta"))
            for channel in ("stable", "beta"):
                with self.assertRaises(UpdateUnavailable):
                    await CheckUpdates.check_signed_repository(channel=channel)

    async def test_partial_check_requires_valid_offer_and_never_ignores_verification_failure(self):
        stable = {"version": "5.0", "channel": "stable"}
        with patch.object(CheckUpdates, "_check_repository", side_effect=[stable, TimeoutError()]):
            self.assertEqual(await CheckUpdates.check_signed_repository(channel="beta"),
                             {**stable, "partial_check": True})
        for responses, error in (([None, TimeoutError()], TimeoutError), ([stable, ValueError()], ValueError)):
            with patch.object(CheckUpdates, "_check_repository", side_effect=responses), self.assertRaises(error):
                await CheckUpdates.check_signed_repository(channel="beta")

    def test_progress_retains_endpoints_and_coalesces_packets(self):
        progress = Mock()
        report = update_service._progress_reporter(progress)
        with patch.object(update_service.time, "monotonic", return_value=10):
            for count in range(101):
                report(count, 100)
        self.assertEqual([call.args for call in progress.call_args_list], [(0, 100), (100, 100)])


class DesktopStagingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / "verified-updates"
        self.tool = self.root / "maintenancetool"
        self.enterContext(patch.object(update_service, "shared_data_dir", return_value=self.root))
        self.enterContext(patch.object(update_service, "find_maintenance_tool", return_value=self.tool))
        self.launch = self.enterContext(patch.object(update_service.subprocess, "Popen"))
        self.shutdown = Mock()
        self.updater = AutoUpdater(request_shutdown=self.shutdown)
        xml = (b"<Updates><PackageUpdate><Name>to.pornfetch.echteralsfake</Name><Version>5.0</Version>"
               b"<ReleaseDate>1970-01-01</ReleaseDate></PackageUpdate></Updates>")
        targets = {"Updates.xml": SimpleNamespace(length=len(xml))}
        self.offer = {"metadata": SimpleNamespace(signed=SimpleNamespace(targets=targets)),
                      "repository_url": "https://example.invalid/", "version": "5.0", "release_timestamp": 1}

        async def download(url, target, path, **kwargs):
            path.write_bytes(xml)

        self.download = self.enterContext(patch.object(update_service.service_core, "download_verified",
                                                       side_effect=download))

    async def test_insufficient_space_prevents_download(self):
        with patch("src.shared.update_io.shutil.disk_usage", return_value=SimpleNamespace(free=1)):
            with self.assertRaises(OSError):
                await self.updater._run(update=self.offer)
        self.download.assert_not_awaited()
        self.assertEqual(list(self.cache.iterdir()), [])

    async def test_launch_failure_removes_update_and_uninstall_directories(self):
        self.launch.side_effect = OSError("cannot launch")
        with self.assertRaisesRegex(OSError, "cannot launch"):
            await self.updater._run(update=self.offer)
        with self.assertRaisesRegex(OSError, "cannot launch"):
            launch_maintenance_tool(self.tool, "uninstall")
        self.shutdown.assert_not_called()
        self.assertEqual(list(self.cache.iterdir()), [])

    async def test_cancellation_after_verification_discards_repository(self):
        ready = asyncio.Event()

        async def pause():
            ready.set()
            await asyncio.Event().wait()

        self.updater.before_update = pause
        task = asyncio.create_task(self.updater.run(update=self.offer))
        await asyncio.wait_for(ready.wait(), 3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.launch.assert_not_called()
        self.shutdown.assert_not_called()
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_prune_retains_active_recent_unknown_and_untracked_stages(self):
        stale = [update_cache.create_stage(self.cache, uninstall=flag) for flag in (True, False)]
        active, recent, unknown = [update_cache.create_stage(self.cache) for _ in range(3)]
        legacy = self.cache / "repository-unmarked"
        legacy.mkdir()
        update_cache.begin_handoff(unknown)
        for stage in [*stale, recent]:
            update_cache.hand_off(stage, 1234)
        for stage in [*stale, active, unknown]:
            os.utime(stage.with_suffix(".owner"), (1, 1))
        with patch.object(update_cache, "_owner_exited", side_effect=lambda pid: pid == 1234):
            update_cache.prune_stages(self.cache)
        for stage in stale:
            self.assertFalse(stage.exists())
            self.assertFalse(stage.with_suffix(".owner").exists())
        for stage in (active, recent, unknown, legacy):
            self.assertTrue(stage.is_dir())
