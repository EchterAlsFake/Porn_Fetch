"""Unit tests for PocketBaseTracker and CLI tracking integration."""

from __future__ import annotations

import asyncio
import io
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from rich.console import Console

from src.cli.downloads import DownloadOutcome
from src.cli.settings import CliSettings
from src.cli.tracker import (
    close_cli_tracker,
    get_cli_tracker,
    print_dashboard_stats,
    print_failed_downloads,
    print_origin_iterators,
    record_cli_download,
)
from src.database.core import (
    PocketBaseError,
    PocketBaseService,
    PocketBaseTracker,
    _read_legacy_sqlite,
)
from src.shared.media import VideoObject


class PocketBaseStatusBucketTests(unittest.TestCase):
    def test_status_bucketing(self):
        successful_samples = [
            "completed", "Completed", "COMPLETED", "complete", "downloaded",
            "finished", "success", "successful", " SUCCESSFUL ",
        ]
        for s in successful_samples:
            self.assertEqual(
                PocketBaseTracker.status_bucket(s),
                "successful",
                f"Expected '{s}' to bucket into 'successful'",
            )

        failed_samples = [
            "failed", "Failed", "FAILED", "error", "failure",
            "Download failed with timeout", "Network failure",
        ]
        for s in failed_samples:
            self.assertEqual(
                PocketBaseTracker.status_bucket(s),
                "failed",
                f"Expected '{s}' to bucket into 'failed'",
            )

        other_samples = [
            "paused", "Paused", "cancelled", "Cancelled", "pending",
            "downloading", "", None, "in_progress",
        ]
        for s in other_samples:
            self.assertEqual(
                PocketBaseTracker.status_bucket(s),
                "other",
                f"Expected '{s}' to bucket into 'other'",
            )


class PocketBasePayloadTests(unittest.TestCase):
    def test_incomplete_attempt_does_not_inherit_a_previous_file_checksum(self):
        video = VideoObject("https://example.test/clip", "", "", None, [], "", "1", None, [], "paused",
                            output_path=Path("other.mp4"), sha256="stale", file_fingerprint={"size": "12"})
        payload = PocketBaseTracker.create_video_payload(video)
        self.assertEqual(payload["sha256"], "")
        self.assertIsNone(payload["file_fingerprint"])
        self.assertEqual(payload["integrity_checked"], "")

    def test_changed_file_keeps_expected_digest_without_claiming_verified_bytes(self):
        from src.shared.file_integrity import file_digest

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "clip.mp4"
            path.write_bytes(b"first")
            digest, fingerprint = file_digest(path)
            video = VideoObject("https://example.test/clip", "", "", None, [], "", "1", None, [], "completed",
                                output_path=path, sha256=digest, file_fingerprint=fingerprint)
            path.write_bytes(b"replacement")
            payload = PocketBaseTracker.create_video_payload(video)
            self.assertEqual(payload["sha256"], digest)
            self.assertIsNone(payload["file_fingerprint"])
            self.assertFalse(payload["integrity"])

    def test_create_video_payload_single_file(self):
        with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
            tmp.write(b"x" * (2 * 1024 * 1024))  # 2 MB
            tmp.flush()

            video = VideoObject(
                url="https://example.com/video/123",
                title="Test Video 1",
                author="Alpha Creator",
                length=12,
                tags=["hd", "exclusive"],
                thumbnail_url="https://example.com/thumb.jpg",
                video_id="vid_123",
                publish_date=datetime(2026, 3, 10, 15, 30, tzinfo=timezone.utc),
                qualities=[720, 1080],
                status="completed",
                identifier="ident_123",
                output_path=Path(tmp.name),
                selected_quality="1080",
                origin_iterator_url="https://example.com/model/alpha",
                origin_iterator_name="Alpha",
                is_hls=True,
                missing_segments=[1, 2],
                is_from_account=True,
            )

            payload = PocketBaseTracker.create_video_payload(video, {"id": "orig_abc"})
            self.assertEqual(payload["url"], "https://example.com/video/123")
            self.assertEqual(payload["title"], "Test Video 1")
            self.assertEqual(payload["video_id"], "vid_123")
            self.assertEqual(payload["author"], "Alpha Creator")
            self.assertEqual(payload["length"], "12")
            self.assertEqual(payload["status"], "completed")
            self.assertEqual(payload["tags"], ["hd", "exclusive"])
            self.assertEqual(payload["qualities"], [720, 1080])
            self.assertEqual(payload["selected_quality"], "1080")
            self.assertEqual(payload["file_size_mb"], 2.0)
            self.assertEqual(payload["is_hls"], True)
            self.assertEqual(payload["missing_segments"], [1, 2])
            self.assertEqual(payload["is_from_account"], True)
            self.assertEqual(payload["origin_iterator_url"], "https://example.com/model/alpha")
            self.assertEqual(payload["origin_iterator"], "orig_abc")
            self.assertTrue("2026-03-10" in payload["publish_date"])

    def test_create_video_payload_directory(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            p = Path(tmp_dir)
            (p / "img1.jpg").write_bytes(b"x" * (1024 * 1024))
            (p / "img2.jpg").write_bytes(b"x" * (1024 * 1024))

            video = VideoObject(
                url="https://example.com/album/456",
                title="Test Gallery",
                author="Beta Creator",
                length=None,
                tags=[],
                thumbnail_url="",
                video_id="album_456",
                publish_date=None,
                qualities=[],
                status="completed",
                output_path=p,
            )
            payload = PocketBaseTracker.create_video_payload(video)
            self.assertEqual(payload["file_size_mb"], 2.0)
            self.assertEqual(payload["origin_iterator"], "")


class PocketBaseDashboardStatsTests(unittest.TestCase):
    def test_equal_display_names_keep_separate_counts_without_exposing_urls(self):
        tracker = PocketBaseTracker()
        tracker._iterators = {
            "https://example.test/one": {"id": "one", "name": "Studio"},
            "https://example.test/two": {"id": "two", "name": "Studio"},
            "https://example.test/three": {"id": "three", "name": "https://private.test/profile?token=secret"},
        }
        tracker._videos = {
            "a": {"status": "completed", "origin_iterator": "one"},
            "b": {"status": "failed", "origin_iterator_url": "https://example.test/one"},
            "c": {"status": "paused", "origin_iterator": "two"},
            "d": {"status": "failed", "origin_iterator": "deleted", "origin_iterator_url": "https://lost.test"},
            "e": {"status": "completed"},
            "f": {"status": "failed", "origin_iterator": "three"},
        }
        stats = tracker.get_dashboard_stats()
        self.assertNotIn("https:", str(stats))
        self.assertNotIn("secret", str(stats))
        self.assertEqual(len(stats["sources"]), 5)
        sources = {row["name"]: row for row in stats["sources"]}
        self.assertEqual(sources["Studio (1)"]["successful"], 1)
        self.assertEqual(sources["Studio (1)"]["failed"], 1)
        self.assertEqual(sources["Studio (2)"]["other"], 1)
        self.assertEqual(sources["Direct downloads"]["total"], 1)
        tracker._videos = dict(reversed(tracker._videos.items()))
        self.assertEqual(stats, tracker.get_dashboard_stats())

    def test_activity_compares_instants_and_ignores_invalid_dates_and_sizes(self):
        tracker = PocketBaseTracker()
        tracker._videos = {
            "a": {"downloaded_at": "2026-09-10 20:05:00.000Z", "file_size_mb": 10.25},
            "b": {"downloaded_at": "2026-09-11T00:01:00+05:00", "file_size_mb": -4},
            "c": {"downloaded_at": "unknown", "file_size_mb": "nan"},
            "d": {"downloaded_at": "2026-09-10T18:09:00", "file_size_mb": "unknown"},
            "e": {"downloaded_at": "", "file_size_mb": float("inf")},
        }
        stats = tracker.get_dashboard_stats()
        self.assertEqual(stats["lastDownloaded"], "2026-09-10 20:05:00.000Z")
        self.assertEqual(stats["totalSizeMb"], 10.2)
        self.assertEqual(stats["other"], 5)

    def test_dashboard_stats_empty(self):
        tracker = PocketBaseTracker(enabled=False)
        stats = tracker.get_dashboard_stats()
        self.assertFalse(stats["enabled"])
        self.assertEqual(stats["total"], 0)
        self.assertEqual(stats["successful"], 0)
        self.assertEqual(stats["failed"], 0)
        self.assertEqual(stats["other"], 0)
        self.assertEqual(stats["successRate"], 0)
        self.assertEqual(stats["totalSizeMb"], 0.0)
        self.assertEqual(stats["sources"], [])

    def test_dashboard_stats_aggregation(self):
        tracker = PocketBaseTracker(enabled=True)
        tracker._iterators = {
            "https://origin.com/profile1": {"id": "orig_1", "name": "Model 1", "url": "https://origin.com/profile1"},
            "https://origin.com/profile2": {"id": "orig_2", "name": "Model 2", "url": "https://origin.com/profile2"},
        }
        tracker._videos = {
            "v1": {"url": "v1", "status": "completed", "file_size_mb": 100.0, "downloaded_at": "2026-09-01T10:00:00", "origin_iterator": "orig_1"},
            "v2": {"url": "v2", "status": "successful", "file_size_mb": 200.0, "downloaded_at": "2026-09-02T10:00:00", "origin_iterator": "orig_1"},
            "v3": {"url": "v3", "status": "failed", "file_size_mb": 0.0, "downloaded_at": "2026-09-03T10:00:00", "origin_iterator": "orig_1"},
            "v4": {"url": "v4", "status": "completed", "file_size_mb": 300.0, "downloaded_at": "2026-09-04T10:00:00", "origin_iterator": "orig_2"},
            "v5": {"url": "v5", "status": "paused", "file_size_mb": 50.0, "downloaded_at": "2026-09-05T10:00:00", "origin_iterator": ""},
        }

        stats = tracker.get_dashboard_stats()
        self.assertTrue(stats["enabled"])
        self.assertEqual(stats["total"], 5)
        self.assertEqual(stats["successful"], 3)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(stats["other"], 1)
        self.assertEqual(stats["successRate"], 75)
        self.assertEqual(stats["totalSizeMb"], 650.0)
        self.assertEqual(stats["lastDownloaded"], "2026-09-05T10:00:00")

        sources = {s["name"]: s for s in stats["sources"]}
        self.assertIn("Model 1", sources)
        self.assertEqual(sources["Model 1"]["total"], 3)
        self.assertEqual(sources["Model 1"]["successful"], 2)
        self.assertEqual(sources["Model 1"]["failed"], 1)

        self.assertIn("Model 2", sources)
        self.assertEqual(sources["Model 2"]["total"], 1)
        self.assertEqual(sources["Model 2"]["successful"], 1)

        self.assertIn("Direct downloads", sources)
        self.assertEqual(sources["Direct downloads"]["total"], 1)
        self.assertEqual(sources["Direct downloads"]["other"], 1)

    def test_get_failed_videos(self):
        tracker = PocketBaseTracker(enabled=True)
        tracker._videos = {
            "v1": {"title": "Vid 1", "url": "https://v1", "video_id": "1", "status": "failed", "origin_iterator_url": "https://orig1"},
            "v2": {"title": "Vid 2", "url": "https://v2", "video_id": "2", "status": "completed", "origin_iterator_url": "https://orig1"},
            "v3": {"title": "Vid 3", "url": "https://v3", "video_id": "3", "status": "failed", "origin_iterator_url": "https://orig2"},
        }
        all_failed = tracker.get_failed_videos()
        self.assertEqual(len(all_failed), 2)

        orig1_failed = tracker.get_failed_videos("https://orig1")
        self.assertEqual(len(orig1_failed), 1)
        self.assertEqual(orig1_failed[0]["video_id"], "1")


class LegacySQLiteReaderTests(unittest.TestCase):
    def test_read_legacy_sqlite(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete_on_close=False) as tmp_db:
            with closing(sqlite3.connect(tmp_db.name)) as conn:
                conn.execute("CREATE TABLE originiterator (url TEXT PRIMARY KEY, name TEXT)")
                conn.execute(
                    "CREATE TABLE videorecord ("
                    "url TEXT PRIMARY KEY, title TEXT, video_id TEXT, author TEXT, "
                    "length TEXT, thumbnail_url TEXT, publish_date TEXT, status TEXT, "
                    "tags_json TEXT, qualities_json TEXT, identifier TEXT, output_path TEXT, "
                    "selected_quality TEXT, file_size_mb REAL, downloaded_at TEXT, "
                    "is_hls INTEGER, missing_segments TEXT, is_from_account INTEGER, "
                    "origin_iterator_url TEXT"
                    ")"
                )
                conn.execute("INSERT INTO originiterator VALUES ('https://origin.com', 'Source Alpha')")
                conn.execute(
                    "INSERT INTO videorecord VALUES ("
                    "'https://video.com/1', 'Title 1', 'vid1', 'Author A', '15', 'https://thumb', "
                    "'2026-01-01', 'completed', '[\"tag1\", \"tag2\"]', '[720, 1080]', 'ident1', "
                    "'/path/1.mp4', '1080', 123.4, '2026-01-01T12:00:00', 1, '[5]', 0, 'https://origin.com'"
                    ")"
                )
                conn.commit()

            origins, videos = _read_legacy_sqlite(Path(tmp_db.name))
            self.assertEqual(len(origins), 1)
            self.assertEqual(origins[0]["name"], "Source Alpha")
            self.assertEqual(origins[0]["url"], "https://origin.com")

            self.assertEqual(len(videos), 1)
            v = videos[0]
            self.assertEqual(v["title"], "Title 1")
            self.assertEqual(v["tags"], ["tag1", "tag2"])
            self.assertEqual(v["qualities"], [720, 1080])
            self.assertEqual(v["file_size_mb"], 123.4)
            self.assertEqual(v["missing_segments"], [5])
            self.assertTrue(v["is_hls"])


class PocketBaseServiceTests(unittest.TestCase):
    def test_find_binary_not_found(self):
        service = PocketBaseService("/tmp/nonexistent_data")
        with patch.dict("os.environ", {}, clear=True):
            with patch("shutil.which", return_value=None), \
                    patch("src.database.service.Path.is_file", return_value=False):
                with self.assertRaises(PocketBaseError):
                    service.find_binary(custom_path="/tmp/nonexistent_pocketbase_binary")

    def test_find_binary_custom_valid(self):
        with tempfile.NamedTemporaryFile(suffix=".exe" if sys.platform == "win32" else "") as tmp:
            if sys.platform != "win32":
                os.chmod(tmp.name, 0o755)
            service = PocketBaseService("/tmp/data", binary_path=tmp.name)
            found = service.find_binary()
            self.assertEqual(found, Path(tmp.name).resolve())


class TrackerStartupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tracker = PocketBaseTracker(self.enterContext(tempfile.TemporaryDirectory()))
        self.addAsyncCleanup(self.tracker.close)
        self.service = self.tracker._service = MagicMock()
        self.client = AsyncMock()
        self.client.list_records.return_value = []
        self.service.start = AsyncMock(return_value=self.client)
        self.service.stop = AsyncMock()

    async def test_background_save_detaches_mutable_fields_and_uses_public_account_url(self):
        url = "https://www.pornhub.com/view_video.php?viewkey=abc"
        video = VideoObject(url + "&token=private", "Saved", "", None, ["tag"], "", "1", None, [720], "failed",
                            missing_segments=[2], is_from_account=True)
        self.client.find_by_url.return_value = None
        self.client.create_record.side_effect = lambda collection, data: data
        task = self.tracker.spawn_save_video(video)
        video.status = "completed"
        video.qualities.append(1080)
        assert video.tags and video.missing_segments
        video.tags.clear()
        video.missing_segments.append(3)
        saved = await task
        self.assertEqual((saved["tags"], saved["missing_segments"], saved["qualities"]), (["tag"], [2], [720]))
        self.assertEqual(saved["status"], "failed")
        self.assertEqual(saved["url"], url)
        self.assertIn("token=private", video.url)
        self.client.find_by_url.assert_awaited_once_with("video_records", url)
        self.assertEqual(list(self.tracker._videos), [url])

    async def test_history_refresh_cannot_publish_stale_data_over_a_save(self):
        await self.tracker.start()
        loading, release = asyncio.Event(), asyncio.Event()

        async def read(*args, **kwargs):
            loading.set()
            await release.wait()
            return []

        self.client.list_records.side_effect = read
        self.client.find_by_url.return_value = None
        self.client.create_record.side_effect = lambda collection, data: data
        refresh = asyncio.create_task(self.tracker.refresh_cache())
        await asyncio.wait_for(loading.wait(), 2)
        saving = asyncio.create_task(self.tracker.record_download("https://example.test/clip"))
        try:
            await asyncio.sleep(0)
            self.assertTrue(self.tracker._save_lock.locked())
            self.client.create_record.assert_not_awaited()
        finally:
            release.set()
            await asyncio.gather(refresh, saving)
        self.assertEqual(self.tracker.get_dashboard_stats()["total"], 1)

    async def test_cancel_during_commit_keeps_the_committed_record_in_cache(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def write(collection, data):
            entered.set()
            await release.wait()
            return data

        self.client.find_by_url.return_value = None
        self.client.create_record.side_effect = write
        task = asyncio.create_task(self.tracker.record_download("https://example.test/clip"))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.tracker.get_dashboard_stats()["successful"], 1)

    async def test_cancel_during_checksum_joins_the_worker_before_releasing_history(self):
        file = self.tracker.data_path / "clip.mp4"
        file.write_bytes(b"data")
        entered, released = threading.Event(), threading.Event()

        def digest(path, stop):
            entered.set()
            if stop.wait(3):
                released.set()
            raise InterruptedError()

        with patch("src.database.tracker.file_digest", side_effect=digest):
            task = asyncio.create_task(self.tracker.record_download("https://example.test/clip", output_path=file))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(released.is_set())
        self.assertFalse(self.tracker._save_lock.locked())
        self.client.create_record.assert_not_awaited()

    async def test_start_retries_service_and_cache_failures(self):
        self.service.start.side_effect = [PocketBaseError("offline"), self.client, self.client]
        self.client.list_records.side_effect = [PocketBaseError("cache"), [], [], []]
        for message in ("offline", "cache"):
            with self.assertLogs("src.database.tracker", level="WARNING"), self.assertRaisesRegex(PocketBaseError, message):
                await self.tracker.start()
            self.assertIsNone(self.tracker._client)
        self.assertIs(await self.tracker.start(), self.client)
        self.assertEqual(self.service.start.await_count, 3)
        self.assertGreaterEqual(self.service.stop.await_count, 1)

    async def test_concurrent_start_waits_for_cache_and_survives_cancelled_waiter(self):
        loading, resume = asyncio.Event(), asyncio.Event()

        async def list_records(*args, **kwargs):
            loading.set()
            await resume.wait()
            return []

        self.client.list_records.side_effect = list_records
        first = asyncio.create_task(self.tracker.start())
        await asyncio.wait_for(loading.wait(), 2)
        second = asyncio.create_task(self.tracker.open_database())
        await asyncio.sleep(0)
        first.cancel()
        try:
            with self.assertRaises(asyncio.CancelledError):
                await first
            self.assertFalse(second.done())
        finally:
            resume.set()
            await asyncio.gather(second, return_exceptions=True)
        self.assertIs(await second, self.client)
        self.service.start.assert_awaited_once()

    async def test_refresh_only_loads_each_collection_once_on_cold_start(self):
        await self.tracker.refresh_cache()
        self.assertEqual(self.client.list_records.await_count, 2)
        await self.tracker.refresh_cache()
        self.assertEqual(self.client.list_records.await_count, 4)
        await self.tracker.close()
        self.assertIsNone(self.tracker._client)
        await self.tracker.start()
        self.assertEqual(self.service.start.await_count, 2)


class CliTrackerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await close_cli_tracker()

    async def test_viewing_statistics_preserves_the_download_session(self):
        from src.cli.flows.statistics import handle_statistics_dashboard

        tracker = MagicMock()
        tracker.start = AsyncMock()
        tracker.refresh_cache = AsyncMock()
        tracker.save_video = AsyncMock(return_value={"id": "record"})
        tracker.close = AsyncMock()
        tracker.get_dashboard_stats.return_value = {"enabled": True, "total": 1}
        settings = CliSettings(track_videos=True)
        ctx = SimpleNamespace(settings=settings, console=Console(file=io.StringIO()))
        video = VideoObject("https://example.com/video", "Fixture", "", None, [], "", "1", None, [], "pending")
        with patch("src.cli.tracker.PocketBaseTracker", return_value=tracker) as create, \
                patch("src.cli.flows.statistics.questionary.select") as select:
            select.return_value.ask_async = AsyncMock(side_effect=["overview", "back"])
            await record_cli_download(settings, video, "completed")
            await handle_statistics_dashboard(ctx)
            self.assertEqual(await record_cli_download(settings, video, "completed"), {"id": "record"})
            create.assert_called_once()
            self.assertEqual(tracker.save_video.await_count, 2)
            tracker.refresh_cache.assert_awaited_once()
            tracker.close.assert_not_awaited()

    async def test_changing_database_paths_closes_the_previous_session(self):
        old, new = MagicMock(), MagicMock()
        old.close, new.close = AsyncMock(), AsyncMock()
        with patch("src.cli.tracker.PocketBaseTracker", side_effect=[old, new]):
            settings = CliSettings(track_videos=True)
            self.assertIs(await get_cli_tracker(settings), old)
            self.assertIs(await get_cli_tracker(settings.overridden(pocketbase_data_path="another-directory")), new)
            old.close.assert_awaited_once()

    async def test_record_disabled_returns_none(self):
        settings = CliSettings(track_videos=False)
        video = VideoObject(
            url="https://example.com/vid", title="Vid", author="A",
            length=10, tags=[], thumbnail_url="", video_id="1",
            publish_date=None, qualities=[720], status="completed",
        )
        outcome = DownloadOutcome("completed", Path("/tmp/vid.mp4"))
        result = await record_cli_download(settings, video, outcome)
        self.assertIsNone(result)

    async def test_history_is_a_snapshot_of_one_attempt(self):
        video = VideoObject("https://example.test/clip", "Clip", "A", 5, [], "", "1", None, [720], "pending",
                            sha256="stale", missing_segments=[3], selected_quality="480")
        settings = CliSettings(track_videos=True)
        tracker = SimpleNamespace(save_video=AsyncMock())
        with patch("src.cli.tracker.ensure_cli_tracker", return_value=tracker):
            await record_cli_download(settings, video, DownloadOutcome("failed", Path("one"), (2,)),
                                      origin_url="https://example.test/profile", origin_name="Profile", quality=720)
            await record_cli_download(settings, video, DownloadOutcome("completed", Path("two")),
                                      origin_url=video.url, origin_name="A")
        failed, completed = [call.args[0] for call in tracker.save_video.await_args_list]
        self.assertEqual((video.status, video.missing_segments, video.selected_quality), ("pending", [3], "480"))
        self.assertEqual((failed.status, failed.missing_segments, failed.selected_quality), ("failed", [2], "720"))
        self.assertEqual(failed.origin_iterator_name, "Profile")
        self.assertIsNone(completed.origin_iterator_url)
        self.assertIsNone(completed.origin_iterator_name)
        self.assertFalse(completed.missing_segments)
        self.assertFalse(completed.sha256)
        self.assertEqual(completed.output_path, Path("two"))

    async def test_skipped_download_never_writes_history(self):
        with patch("src.cli.tracker.ensure_cli_tracker") as ensure:
            await record_cli_download(CliSettings(track_videos=True), SimpleNamespace(url="https://example.test/clip"),
                                      DownloadOutcome("completed", Path("existing"), skipped=True))
            ensure.assert_not_awaited()

    async def test_provider_errors_do_not_fail_a_download(self):
        class Album:
            url = "https://example.test/album"

            @property
            def title(self):
                raise ValueError("provider unavailable")

        with patch("src.cli.tracker.ensure_cli_tracker", return_value=SimpleNamespace(save_video=AsyncMock())), \
                self.assertLogs("src.cli.tracker", level="WARNING"):
            self.assertIsNone(await record_cli_download(CliSettings(track_videos=True), Album(), "completed"))

    async def test_stats_reflect_disabled_preference_and_close_inspection(self):
        from src.cli.batch import run_stats

        tracker = MagicMock()
        tracker.start, tracker.refresh_cache, tracker.close = AsyncMock(), AsyncMock(), AsyncMock()
        tracker.get_dashboard_stats.return_value = {"enabled": True}
        with patch("src.cli.tracker.PocketBaseTracker", return_value=tracker), \
                patch("src.cli.tracker.print_dashboard_stats") as display:
            self.assertEqual(await run_stats(CliSettings(track_videos=False)), 0)
        self.assertFalse(display.call_args.args[0]["enabled"])
        tracker.close.assert_awaited_once()

    async def test_equivalent_database_paths_reuse_session(self):
        tracker = MagicMock(close=AsyncMock())
        with patch("src.cli.tracker.PocketBaseTracker", return_value=tracker) as create:
            settings = CliSettings(pocketbase_data_path="~/history", pocketbase_binary="./bin/pocketbase")
            await get_cli_tracker(settings)
            await get_cli_tracker(settings.overridden(pocketbase_data_path=str(Path.home() / "history"),
                                                      pocketbase_binary=str(Path.cwd() / "bin/pocketbase")))
            create.assert_called_once()

    async def test_unfinished_history_does_not_show_a_zero_percent_failure_rate(self):
        out = io.StringIO()
        print_dashboard_stats({"total": 3, "other": 3}, Console(file=out, width=100))
        self.assertIn("—", out.getvalue())
        self.assertNotIn("0%", out.getvalue())

    async def test_print_dashboard_stats(self):
        console = Console(record=True)
        stats = {
            "enabled": True,
            "total": 10,
            "successful": 8,
            "failed": 1,
            "other": 1,
            "successRate": 89,
            "totalSizeMb": 2048.0,
            "lastDownloaded": "2026-09-18T20:00:00",
            "sources": [
                {"name": "PornHub Model", "total": 6, "successful": 5, "failed": 1, "other": 0},
                {"name": "Direct downloads", "total": 4, "successful": 3, "failed": 0, "other": 1},
            ],
        }
        print_dashboard_stats(stats, console)
        output = console.export_text()
        self.assertIn("PocketBase Download Statistics", output)
        self.assertIn("89%", output)
        self.assertIn("2.00 GiB", output)
        self.assertIn("PornHub Model", output)

    async def test_print_failed_downloads_empty_and_populated(self):
        console = Console(record=True)
        print_failed_downloads([], console)
        self.assertIn("No failed downloads recorded", console.export_text())

        console = Console(record=True)
        print_failed_downloads([
            {"title": "Broken Stream", "video_id": "123", "status": "failed", "url": "https://broken.com"},
        ], console)
        output = console.export_text()
        self.assertIn("Broken Stream", output)
        self.assertIn("123", output)

    async def test_print_origin_iterators(self):
        console = Console(record=True)
        print_origin_iterators([
            {"name": "Sweetie Fox", "url": "https://xvideos.com/sweetie-fox"},
        ], console)
        self.assertIn("Sweetie Fox", console.export_text())


if __name__ == "__main__":
    unittest.main()
