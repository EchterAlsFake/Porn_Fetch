"""Offline recovery, access and save scheduling against the actual Qt queue."""
from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("PORN_FETCH_TEST_ENV", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.backend import clients
from src.backend.download_recovery import DownloadRecovery
from src.shared.download_recovery import queue_record, read_queue, write_queue
from src.shared.media import VideoObject
from src.tests.support.backend import make_test_backend


class DownloadRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.directory / "queue.json"
        self.backend = make_test_backend()
        self.model = self.backend.downloads

    def video(self, job="job"):
        return VideoObject(
            url="https://www.xvideos.com/video.1/example", title="Example", author="Creator",
            length=3, tags=["tag"], thumbnail_url="", video_id="1", publish_date=None,
            qualities=[240, 720, 1080], status="pending", selected_quality="240",
            identifier=job, output_path=self.directory / f"{job}.mp4",
        )

    def recovery(self):
        recovery = DownloadRecovery(self.backend, self.path)
        recovery.RETRY_DELAYS = (0, 0)
        recovery.SAVE_DELAY = .01
        self.addAsyncCleanup(recovery.close)
        return recovery

    async def test_unreadable_or_newer_queue_survives_add_and_shutdown(self):
        for content in (b"{broken", b'{"schema":2,"rows":[]}'):
            self.path.write_bytes(content)
            self.backend = make_test_backend()
            recovery = self.recovery()
            recovery.restore()
            self.backend.download_manager.add_video(self.video())
            await recovery.save()
            await recovery.close()
            self.assertEqual(self.path.read_bytes(), content)
            self.assertEqual(self.backend.notifications.property("latest")["severity"], "warning")

    async def test_mixed_invalid_duplicate_and_valid_rows_keep_private_backup(self):
        one, two = queue_record(self.video(), 40), queue_record(self.video("second"), 17)
        write_queue(self.path, [one, one, one | {"identifier": "../bad"}, {"title": "bad"}, two])
        original = self.path.read_bytes()
        recovery = self.recovery()
        recovery.restore()
        self.assertEqual(self.model.job_ids(), ["job", "second"])
        self.assertEqual(self.model.job_progress("second"), 17)
        self.model.update_progress("job", 60)
        await recovery.close()
        backup, = self.directory.glob("queue.json.*.bak")
        self.assertEqual(backup.read_bytes(), original)
        self.assertIn(backup.name, self.backend.notifications.property("latest")["message"])
        self.assertEqual([progress for _, progress in read_queue(self.path)], [60, 17])

    async def test_failed_backup_protects_original_and_keeps_good_rows(self):
        write_queue(self.path, [queue_record(self.video()), {}])
        original = self.path.read_bytes()
        recovery = self.recovery()
        with patch("src.backend.download_recovery.preserve_queue", side_effect=OSError):
            recovery.restore()
        self.assertEqual(self.model.job_ids(), ["job"])
        self.backend.remove_video("job")
        await recovery.close()
        self.assertEqual(self.path.read_bytes(), original)

    async def test_restore_keeps_permitted_selection_and_deferred_premium_preference(self):
        one = queue_record(self.video(), 31)
        two = queue_record(self.video("hd"), 7) | {"selected_quality": "1080"}
        write_queue(self.path, [one, two])
        recovery = self.recovery()
        recovery.restore()
        self.backend._enforce_quality_access()
        self.assertEqual(self.model.get_video("job").selected_quality, "240")
        self.assertEqual(self.model.get_video("hd").selected_quality, "720")
        await recovery.save()
        self.assertEqual(read_queue(self.path)[1][0].selected_quality, "1080")
        with patch.object(self.model, "_premium_access", return_value=True):
            self.model.enforce_quality_access()
            self.assertEqual(self.model.get_video("hd").selected_quality, "1080")
        self.model.enforce_quality_access()
        self.assertEqual(self.model.get_video("hd").selected_quality, "720")
        self.assertEqual(self.model.session_history.rowCount(), 0)

    async def test_manual_default_and_active_quality_choices_are_distinct(self):
        for job in ("manual", "auto", "active"):
            self.backend.download_manager.add_video(self.video(job))
        self.model.set_video_quality("manual", "240")
        self.model.update_all_qualities(11)  # 240
        self.model.set_status("active", "downloading")
        self.model.update_all_qualities(6)  # 720
        self.assertEqual(self.model.get_video("manual").selected_quality, "240")
        self.assertEqual(self.model.get_video("auto").selected_quality, "720")
        self.assertFalse(self.model.set_video_quality("active", "720"))
        self.assertEqual(self.model.get_video("active").selected_quality, "240")
        self.assertEqual(self.model.session_history._items[0]["selectedQuality"], "240")
        for status in ("remuxing", "finishing", "cancelled"):
            self.model.set_status("active", status)
            active = self.backend.download_manager.get_video("active")
            assert active is not None
            self.assertEqual(active.status, status)
            self.assertEqual(self.model.get_status("active"), status)
        self.assertEqual(self.model.get_video("active").selected_quality, "240")

    async def test_choice_equal_to_default_stays_pinned_after_restart(self):
        recovery = self.recovery()
        for job in ("automatic", "manual"):
            self.backend.download_manager.add_video(self.video(job))
        self.model.update_all_qualities(6)
        await recovery.save()
        self.assertTrue(self.model.set_video_quality("manual", "720"))
        await recovery.close()
        self.backend = make_test_backend()
        self.recovery().restore()
        model = self.backend.downloads
        model.update_all_qualities(11)
        self.assertEqual(model.get_video("automatic").selected_quality, "240")
        self.assertEqual(model.get_video("manual").selected_quality, "720")

    async def test_duplicate_jobs_are_rejected_before_publication_and_missing_ids_are_unique(self):
        manager = self.backend.download_manager
        first = self.video()
        manager.add_video(first)
        with self.assertRaises(ValueError):
            manager.add_video(self.video())
        with self.assertRaises(ValueError):
            self.model.add_video(self.video(), "720")
        self.assertIs(manager.get_video("job"), first)
        self.assertEqual(self.model.job_ids(), ["job"])
        self.assertEqual(self.model.rowCount(self.model.index(0, 0)), 0)
        for _ in range(2):
            video = self.video()
            video.identifier = None
            manager.add_video(video)
            self.assertIs(manager.get_video(video.identifier), video)
        self.assertEqual(len(set(self.model.job_ids())), 3)
        removed = []
        self.model.rowsRemoved.connect(lambda _, first, last: removed.append((first, last)))
        self.backend._clear_download_list()
        self.assertEqual(removed, [(0, 2)])
        self.assertFalse(self.model.job_ids())
        self.assertIsNone(manager.get_video("job"))

    async def test_unchanged_rows_are_reused_and_ui_only_edits_never_write(self):
        for job in ("one", "two"):
            self.backend.download_manager.add_video(self.video(job))
        recovery = self.recovery()
        await recovery.save()
        with (patch("src.backend.download_recovery.write_queue", wraps=write_queue) as writer,
              patch.object(self.model, "recovery_entry", wraps=self.model.recovery_entry) as capture):
            self.model.set_all_selected(True)
            self.model.set_all_selected(False)
            self.model.set_error("one", "error")
            self.model.set_preparing("one", True)
            self.assertFalse(recovery.dirty)
            self.assertIsNone(recovery.task)
            self.model.update_progress("two", 12)
            await asyncio.sleep(.03)
            writer.assert_not_called()
            self.model.set_status("two", "cancelled")
            await asyncio.wait_for(asyncio.shield(recovery.task), 1)
            await recovery.close()
            writer.assert_called_once()
            capture.assert_called_once_with("two")
        self.assertEqual(read_queue(self.path)[1][1], 12)

    async def test_changes_during_write_are_retained_and_snapshot_is_independent(self):
        recovery = self.recovery()
        started, resume = threading.Event(), threading.Event()
        snapshots = []
        def block(path, rows):
            started.set()
            if not resume.wait(3):
                raise TimeoutError("writer stalled")
            snapshots.append((rows[0]["progress"], list(rows[0]["tags"])))
            write_queue(path, rows)
        with patch("src.backend.download_recovery.write_queue", side_effect=block):
            video = self.video()
            self.backend.download_manager.add_video(video)
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                assert video.tags is not None
                video.tags.append("new")
                self.model.update_progress("job", 30)
            finally:
                resume.set()
            await recovery.close()
        self.assertEqual(snapshots, [(0, ["tag"]), (30, ["tag", "new"])])

    async def test_bounded_retries_preserve_dirty_state_and_shutdown_retries(self):
        recovery = self.recovery()
        with patch("src.backend.download_recovery.write_queue", side_effect=OSError) as writer:
            self.backend.download_manager.add_video(self.video())
            assert recovery.task is not None
            await recovery.task
            self.assertEqual(writer.call_count, 3)
            self.assertTrue(recovery.dirty)
            self.assertEqual(self.backend.notifications.property("latest")["severity"], "warning")
        await recovery.close()
        self.assertFalse(recovery.dirty)
        self.assertEqual(len(read_queue(self.path)), 1)

    async def test_restored_unlabelled_mp4_requires_fresh_source_and_premium(self):
        class Direct(clients.yp_Video):
            pass

        for premium, direct in ((True, True), (False, True), (True, False)):
            self.backend = make_test_backend(premium=premium)
            row = self.video()
            row.url = "https://www.youporn.com/watch/196323191/"
            row.qualities, row.selected_quality = [], None
            write_queue(self.path, [queue_record(row, 5)])
            recovery = self.recovery()
            native = Direct(url=row.url, core=Mock()) if direct else SimpleNamespace()
            native.is_hls = False
            native.download = AsyncMock(return_value=SimpleNamespace(status="cancelled"))
            with (patch.object(clients, "get_video", return_value=native) as lookup,
                  patch.object(clients, "load_video_attributes", return_value=row),
                  patch("src.backend.application.report_exception", return_value="offline"),
                  patch("src.backend.application.TEMP_DIRECTORY_STATES", self.directory / "states"),
                  patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", self.directory / "segments")):
                recovery.restore()
                lookup.assert_not_awaited()
                self.backend.resume_download("job")
                await self.backend._download_tasks["job"]
                lookup.assert_awaited_once()
                self.assertEqual(native.download.await_count, int(premium and direct))
            await recovery.close()
