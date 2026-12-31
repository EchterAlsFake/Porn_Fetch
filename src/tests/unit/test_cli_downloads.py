"""CLI download lifecycle, integrity and cancellation regressions."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from src.cli.download_progress import DownloadProgress
from src.cli.downloads import DownloadController, DownloadState, download_gallery, download_video, has_resume_state
from src.cli.settings import CliSettings
from src.shared.download_progress import progress_percentage
from src.shared.file_io import image_extension


class Video:
    __module__ = "eporner_api.api"
    url = "https://example.test/clip"


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = self.root / "video.mp4"
        self.checkpoint = Path(f"{self.target}.raw-state.json")
        self.controller = DownloadController(url=Video.url, target=self.target, state_directory=self.root)
        self.store = self.controller.paused_store
        self.settings = CliSettings(skip_existing=True, write_metadata=False)
        self.video = Video()
        self.video.video_qualities = AsyncMock(return_value=[720, 1080])
        self.video.download = AsyncMock(return_value=True)

    async def download(self, **kwargs):
        return await download_video(self.video, self.target, "best", self.settings, has_premium=False,
                                    controller=self.controller, **kwargs)

    async def test_wizard_purge_preserves_unverified_files_and_invalid_queue_entries(self):
        from src.cli.flows.resume import handle_resume_paused

        self.store.save([None])
        self.controller.pause()
        self.target.write_bytes(b"unknown")
        self.checkpoint.write_text("{}")
        self.store.add("https://example.test/other", self.root / "other.mp4", "Other", "720")
        ctx = SimpleNamespace(console=Mock())
        with (patch("src.cli.download_state.data_dir", return_value=self.root),
              patch("src.cli.prompts.select") as select, patch("src.cli.prompts.confirm") as confirm):
            select.return_value.ask_async = AsyncMock(return_value="clear_all")
            confirm.return_value.ask_async = AsyncMock(return_value=True)
            await handle_resume_paused(ctx)
        items = self.store.load()
        self.assertEqual(len(items), 2)
        self.assertIsNone(items[0])
        self.assertEqual(items[1]["url"], Video.url)
        self.assertTrue(self.checkpoint.is_file())
        self.assertEqual(self.target.read_bytes(), b"unknown")

    def test_malformed_queue_is_backed_up_before_adding_a_new_job(self):
        self.store.path.write_bytes(b"[broken")
        with self.assertLogs("src.cli.download_state", level="WARNING"):
            self.controller.pause()
        backup, = self.root.glob("*.bak")
        self.assertEqual(backup.read_bytes(), b"[broken")
        self.assertEqual(self.store.load()[0]["url"], Video.url)

    async def test_cancel_before_write_does_not_remove_existing_video(self):
        self.settings.skip_existing = False
        self.target.write_bytes(b"original")
        self.video.download.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.download()
        self.controller.cancel(cleanup=True)
        self.assertEqual(self.target.read_bytes(), b"original")

    async def test_interrupt_waits_for_checkpoint_before_returning_control(self):
        started = asyncio.Event()

        async def transfer(config, **kwargs):
            started.set()
            await config.stop_event.wait()
            await asyncio.to_thread(config.path.write_bytes, b"partial")
            self.checkpoint.write_text("{}")
            return False

        self.video.download.side_effect = transfer
        async with asyncio.timeout(3):
            task = asyncio.create_task(self.download())
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(self.checkpoint.exists())
        self.controller.cancel(cleanup=True)
        self.assertFalse(self.target.exists())
        self.assertFalse(self.checkpoint.exists())

    async def test_noop_overwrite_cannot_claim_existing_bytes(self):
        self.target.write_bytes(b"old")
        self.settings.skip_existing = False
        self.assertEqual((await self.download()).status, "failed")
        self.assertEqual(self.target.read_bytes(), b"old")

    async def test_cancel_after_transfer_cannot_remove_or_pause_finished_file(self):
        async def transfer(config, **kwargs):
            config.path.write_bytes(b"complete")
            return True

        self.video.download.side_effect = transfer
        with patch("src.shared.library_export.finalize_video", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await self.download(metadata=SimpleNamespace())
        self.assertFalse(self.controller.pause_on_interrupt())
        self.controller.cancel(cleanup=True)
        self.assertEqual(self.controller.state, DownloadState.COMPLETED)
        self.assertEqual(self.target.read_bytes(), b"complete")
        self.assertEqual(self.store.load(), [])

    async def test_late_stop_does_not_discard_successful_raw_file(self):
        async def transfer(config, **kwargs):
            config.path.write_bytes(b"complete")
            self.controller.cancel(cleanup=True)
            return True

        self.video.download.side_effect = transfer
        self.assertEqual((await self.download()).status, "completed")
        self.assertEqual(self.target.read_bytes(), b"complete")

    async def test_pause_then_purge_removes_verified_preallocation(self):
        async def transfer(config, **kwargs):
            self.checkpoint.write_text('{"progress":[0]}')
            with config.path.open("wb") as stream:
                stream.truncate(100000)
                self.controller.pause()
            return False

        self.video.download.side_effect = transfer
        self.assertEqual((await self.download()).status, "paused")
        self.assertTrue(self.store.purge(self.store.load()[0]))
        self.assertFalse(self.target.exists())
        self.assertFalse(has_resume_state(self.target, state_directory=self.root))
        self.assertEqual(self.store.load(), [])

    async def test_purge_keeps_replaced_file_and_recovery_evidence(self):
        async def transfer(config, **kwargs):
            self.checkpoint.write_text("{}")
            config.path.write_bytes(b"partial")
            self.controller.pause()
            return False

        self.video.download.side_effect = transfer
        await self.download()
        self.target.write_bytes(b"replacement")
        self.assertFalse(self.store.purge(self.store.load()[0]))
        self.assertTrue(self.checkpoint.is_file())
        self.controller.resume()
        with self.assertRaisesRegex(ValueError, "changed"):
            await self.download()
        self.assertEqual(self.target.read_bytes(), b"replacement")

    async def test_legacy_partial_without_ownership_is_never_promoted_by_purge(self):
        self.checkpoint.write_text('{"progress":[0]}')
        self.target.write_bytes(b"unverified")
        self.controller.pause()
        self.assertFalse(self.store.purge(self.store.load()[0]))
        self.assertTrue(self.target.exists())
        self.assertTrue(has_resume_state(self.target, state_directory=self.root))

    async def test_cancel_waits_for_writer_before_cleanup(self):
        async def transfer(config, **kwargs):
            self.controller.cancel(cleanup=True)
            config.path.write_bytes(b"late bytes")
            self.checkpoint.write_text("{}")
            return False

        self.video.download.side_effect = transfer
        self.assertEqual((await self.download()).status, "cancelled")
        self.assertFalse(self.target.exists())
        self.assertFalse(self.checkpoint.exists())

    async def test_another_paused_job_blocks_skip_before_reporting_completion(self):
        self.target.write_bytes(b"keep")
        self.store.add("https://example.test/other", self.target, "Other", "720")
        other = self.store.load()
        with self.assertRaisesRegex(ValueError, "Another paused"):
            await self.download()
        self.assertEqual(self.controller.state, DownloadState.FAILED)
        self.assertEqual(self.store.load(), other)
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.video.download.assert_not_awaited()

    async def test_skip_verifies_history_before_completing_or_removing_paused_job(self):
        from src.database import PocketBaseTracker
        from src.shared.file_integrity import file_sha256

        self.settings.track_videos = True
        self.target.write_bytes(b"saved bytes")
        self.store.add(Video.url, self.target, "Clip", "720")
        tracker = PocketBaseTracker(self.root)
        tracker._client = AsyncMock()
        tracker._videos[Video.url] = {"output_path": str(self.target), "sha256": file_sha256(self.target)}
        self.target.write_bytes(b"changed bytes")
        with patch("src.cli.tracker.ensure_cli_tracker", return_value=tracker):
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                await self.download()
            self.assertEqual(len(self.store.load()), 1)
            self.target.write_bytes(b"saved bytes")
            self.assertTrue((await self.download()).skipped)
        self.assertEqual(self.store.load(), [])
        self.video.download.assert_not_awaited()

    async def test_early_gallery_cancellation_has_no_output_directory(self):
        from src.cli.tracker import record_cli_download
        from src.database import PocketBaseTracker

        self.settings.track_videos = True
        self.controller.stop_event.set()
        album = SimpleNamespace(url="https://example.test/album", title="Album")
        result = await download_gallery(album, self.root, controller=self.controller)
        self.assertEqual(result.status, "cancelled")
        tracker = PocketBaseTracker(enabled=False)
        tracker.save_video = AsyncMock()
        with patch("src.cli.tracker.ensure_cli_tracker", return_value=tracker):
            await record_cli_download(self.settings, album, result, target=self.root)
        record, = tracker.save_video.await_args_list
        self.assertIsNone(record.args[0].output_path)

    async def test_skip_preserves_unrelated_jobs_and_reports_wizard_progress(self):
        self.target.write_bytes(b"keep")
        self.store.add("https://example.test/other", self.root / "other.mp4", "Other", "720")
        other = self.store.load()
        progress = []
        outcome = await self.download(progress=lambda done, total, unit: progress.append((done, total, unit)))
        self.assertTrue(outcome.skipped)
        self.assertEqual(progress, [(100, 100, "percent")])
        self.assertEqual(self.controller.state, DownloadState.COMPLETED)
        self.assertEqual(self.store.load(), other)
        self.video.download.assert_not_awaited()

    async def test_failed_reports_retain_resume_data(self):
        self.store.add(Video.url, self.target, "Clip", "720")
        for result in (True, None, False, SimpleNamespace(status="completed", missing=[3]),
                       SimpleNamespace(status="unexpected")):
            with self.subTest(result=result):
                self.video.download.return_value = result
                outcome = await self.download()
                self.assertEqual(outcome.status, "failed")
                self.assertEqual(self.controller.state, DownloadState.FAILED)
                self.assertTrue(self.store.load())
        self.assertTrue(list((self.root / "resume" / "states").glob("*.public")))

    async def test_ambiguous_result_with_bytes_cannot_be_skipped_on_retry(self):
        async def transfer(config, **kwargs):
            config.path.write_bytes(b"partial")
            return SimpleNamespace(status="completed", missing=[2])

        self.video.download.side_effect = transfer
        for _ in range(2):
            self.assertEqual((await self.download()).missing_segments, (2,))
        self.assertEqual(self.video.download.await_count, 2)

    async def test_empty_file_and_directory_are_not_completed_downloads(self):
        self.target.touch()
        self.assertEqual((await self.download()).status, "failed")
        self.target.unlink()
        self.target.mkdir()
        with self.assertRaisesRegex(ValueError, "regular file"):
            await self.download()

    async def test_already_paused_controller_never_starts_provider(self):
        self.controller.pause()
        self.assertEqual((await self.download()).status, "paused")
        self.video.download.assert_not_awaited()
        self.video.video_qualities.assert_not_awaited()

    async def test_failure_state_on_provider_exception(self):
        self.video.download.side_effect = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "offline"):
            await self.download()
        self.assertEqual(self.controller.state, DownloadState.FAILED)

    async def test_no_allowed_quality_never_calls_provider(self):
        for offered in ([1080], ["auto", "hd"], []):
            with self.subTest(offered=offered), self.assertRaisesRegex(ValueError, "permitted"):
                await self.download(available_qualities=offered)
        self.video.download.assert_not_awaited()

    async def test_async_quality_and_ordered_progress(self):
        progress = []

        async def transfer(config, **kwargs):
            self.assertEqual(str(config.quality), "720")
            await asyncio.to_thread(config.callback, 1, 4)
            config.callback(1, 4)
            config.callback(2, 4)
            config.callback(1, 4)
            config.callback(4, 4)
            config.path.write_bytes(b"ok")
            asyncio.get_running_loop().call_soon(config.callback, 3, 4)
            return True

        self.video.download.side_effect = transfer
        await self.download(progress=progress.append)
        await asyncio.sleep(0)
        self.assertEqual(progress, [25, 50, 100])
        self.video.video_qualities.assert_awaited_once()

    async def test_unknown_totals_and_partial_counts_never_report_completion(self):
        self.assertEqual(progress_percentage(29.0, 100.0), 29)
        self.assertEqual(progress_percentage(10**18 - 1, 10**18), 99)
        self.assertIsNone(progress_percentage(10, float("nan")))
        self.assertEqual(progress_percentage(20, 10, allow_complete=False), 99)
        for arity in (1, 2, 3):
            seen = []
            callbacks = (seen.append, lambda pos, total: seen.append((pos, total)),
                         lambda pos, total, unit: seen.append((pos, total, unit)))
            progress = DownloadProgress(callbacks[arity - 1])
            report = progress.for_unit("bytes")
            report(1, None)
            report(2, float("inf"))
            report(3, 10)
            report(10, 10)
            if arity == 1:
                self.assertEqual(seen, [None, 30])
            else:
                self.assertEqual(seen, [(1, 0, "bytes")[:arity], (2, 0, "bytes")[:arity], (3, 10, "bytes")[:arity]])
            progress.finish()
            report(5, 10)
            self.assertEqual(seen[-1], 100 if arity == 1 else (100, 100, "percent")[:arity])

    async def test_gallery_repairs_empty_files_and_rejects_error_pages(self):
        directory = self.root / "album"
        directory.mkdir()
        image = directory / "0001.jpg"
        image.touch()
        fetch = AsyncMock(side_effect=[b"<html>not an image</html>", b"\xff\xd8\xfftest"])
        album = SimpleNamespace(title="album", core=SimpleNamespace(fetch_bytes=fetch),
                                get_all_images=AsyncMock(return_value=["https://example.test/1.jpg"]))
        with self.assertRaisesRegex(ValueError, "supported image"):
            await download_gallery(album, self.root, controller=self.controller)
        self.assertEqual(self.controller.state, DownloadState.FAILED)
        self.assertEqual(image.read_bytes(), b"")
        with patch("src.shared.file_io.os.replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                await download_gallery(album, self.root, controller=self.controller)
        self.assertEqual(list(directory.iterdir()), [image])
        self.assertEqual(image.read_bytes(), b"")

    def test_gallery_image_signatures(self):
        for data, extension in [(b"GIF89atest", ".gif"), (b"\x00\x00\x00\x18ftypavif", ".avif"),
                                (b"RIFF1234WEBP", ".webp"), (b"", None)]:
            self.assertEqual(image_extension(data), extension)
