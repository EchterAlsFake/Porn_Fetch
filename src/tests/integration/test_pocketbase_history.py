"""CLI recording, restart and existing-file checks on a disposable PocketBase server."""
import asyncio
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.cli.downloads import DownloadController, DownloadOutcome, download_video
from src.cli.settings import CliSettings
from src.cli.tracker import close_cli_tracker, load_cli_history, record_cli_download
from src.database.creators import CreatorRepository
from src.database.errors import PocketBaseError
from src.database.integrity import verify_downloads
from src.database.relocate import plan_relocation
from src.database.transfer import batch
from src.shared.file_integrity import file_sha256
from src.shared.media import VideoObject

BINARY = os.environ.get("PORN_FETCH_TEST_POCKETBASE")


@unittest.skipUnless(BINARY, "Set PORN_FETCH_TEST_POCKETBASE for real download history checks")
class PocketBaseHistoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addAsyncCleanup(close_cli_tracker)
        self.settings = CliSettings(
            track_videos=True, skip_existing=True, pocketbase_binary=BINARY,
            pocketbase_data_path=str(self.root / "database"), legacy_database_path=str(self.root / "old.db"),
        )

    async def test_skip_and_failed_retry_preserve_checksum_across_restart(self):
        url = "https://example.test/clip"
        video = VideoObject(url, "Clip", "", None, [], "", "1", None, [720], "pending")
        target = self.root / "clip.mp4"
        target.write_bytes(b"trusted bytes")
        checksum = file_sha256(target)
        await record_cli_download(self.settings, video, DownloadOutcome("completed", target))
        await close_cli_tracker()
        target.write_bytes(b"modified bytes")
        controller = DownloadController(url=url, target=target, state_directory=self.root)
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            await download_video(SimpleNamespace(url=url), target, "720", self.settings, has_premium=False,
                                 controller=controller, metadata=video, destination_ready=True)
        await record_cli_download(self.settings, video, DownloadOutcome("completed", target, skipped=True))
        history = await load_cli_history(self.settings)
        self.assertEqual(history._videos[url]["sha256"], checksum)
        self.assertEqual(history._videos[url]["status"], "completed")
        await record_cli_download(self.settings, video, "failed")
        await close_cli_tracker()
        history = await load_cli_history(self.settings)
        self.assertEqual(history._videos[url]["sha256"], checksum)
        self.assertEqual(history._videos[url]["output_path"], str(target))
        self.assertEqual(history._videos[url]["status"], "failed")

    async def test_interrupted_legacy_import_only_adds_missing_records(self):
        history = await load_cli_history(self.settings)
        url = "https://example.test/clip"
        target = self.root / "current.mp4"
        target.write_bytes(b"current file")
        await history.record_download(url, "Current", output_path=target)
        await close_cli_tracker()
        with closing(sqlite3.connect(self.root / "old.db")) as db:
            db.execute("CREATE TABLE originiterator (url TEXT, name TEXT)")
            db.execute("CREATE TABLE videorecord (url TEXT, title TEXT, status TEXT)")
            db.executemany("INSERT INTO videorecord VALUES (?, ?, 'failed')",
                           [(url, "Old"), ("https://example.test/missing", "Missing")])
            db.commit()
        history = await load_cli_history(self.settings)
        self.assertEqual(history._videos[url]["status"], "completed")
        self.assertEqual(history._videos[url]["title"], "Current")
        self.assertEqual(history._videos[url]["sha256"], file_sha256(target))
        self.assertEqual(history._videos["https://example.test/missing"]["title"], "Missing")

    async def test_unrelated_or_corrupt_sqlite_does_not_disable_history_or_mark_imported(self):
        source = self.root / "old.db"
        marker = self.root / "database/.sqlite_import_complete"
        for data in (b"not a database", b""):
            source.write_bytes(data)
            with self.assertLogs("src.database.legacy", level="WARNING"):
                history = await load_cli_history(self.settings)
            self.assertTrue(history.is_running)
            self.assertFalse(marker.exists())
            self.assertEqual(source.read_bytes(), data)
            await close_cli_tracker()

    async def test_unusable_url_does_not_block_valid_rows_or_prevent_repair(self):
        source = self.root / "old.db"
        marker = self.root / "database/.sqlite_import_complete"
        with closing(sqlite3.connect(source)) as db:
            db.execute("CREATE TABLE originiterator (url TEXT, name TEXT)")
            db.execute("CREATE TABLE videorecord (url TEXT, is_from_account INTEGER)")
            db.execute("INSERT INTO videorecord VALUES ('https://example.test/ok',0),('https://[broken',1)")
            db.commit()
        with self.assertLogs("src.database.legacy", level="WARNING"):
            tracker = await load_cli_history(self.settings)
        self.assertEqual(list(tracker._videos), ["https://example.test/ok"])
        self.assertFalse(marker.exists())
        await close_cli_tracker()
        with closing(sqlite3.connect(source)) as db:
            db.execute("UPDATE videorecord SET url='https://example.test/fixed' WHERE is_from_account=1")
            db.commit()
        tracker = await load_cli_history(self.settings)
        self.assertEqual(set(tracker._videos), {"https://example.test/ok", "https://example.test/fixed"})
        self.assertTrue(marker.is_file())

    async def test_account_import_normalizes_fields_and_preserves_source_relations(self):
        source = self.root / "old.db"
        url = "https://www.pornhub.com/view_video.php?viewkey=test"
        raw = url + "&token=private"
        origin = "https://example.test/profile"
        with closing(sqlite3.connect(source)) as db:
            db.execute("CREATE TABLE originiterator (url TEXT, name TEXT)")
            db.execute("INSERT INTO originiterator VALUES (?, NULL)", (origin + "?token=private",))
            db.execute("CREATE TABLE videorecord (url TEXT, video_id TEXT, title TEXT, thumbnail_url TEXT, "
                       "origin_iterator_url TEXT, is_from_account TEXT, is_hls TEXT, file_size_mb TEXT, "
                       "tags_json TEXT, qualities_json TEXT, missing_segments TEXT, length INTEGER, "
                       "publish_date TEXT, downloaded_at TEXT, status TEXT)")
            db.execute("INSERT INTO videorecord VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                raw, raw, raw, raw, origin + "?token=private", "true", "0", "nan", '["ok"]',
                '{"bad":1}', "[NaN]", 0, "not a date", "2026-03-04 00:30:00+02:00", "failed"))
            db.commit()
        original = source.read_bytes()
        tracker = await load_cli_history(self.settings)
        row = tracker._videos[url]
        self.assertNotIn("private", str(row) + str(tracker._iterators))
        self.assertEqual(row["video_id"], url)
        self.assertEqual(row["origin_iterator"], tracker._iterators[origin]["id"])
        self.assertEqual(row["length"], "0")
        self.assertEqual(row["tags"], ["ok"])
        self.assertEqual(row["file_size_mb"], 0)
        self.assertFalse(row["is_hls"] or row["qualities"] or row["missing_segments"] or row["publish_date"])
        self.assertTrue(row["downloaded_at"].startswith("2026-03-03 22:30:00"))
        self.assertEqual(source.read_bytes(), original)
        self.assertTrue((self.root / "database/.sqlite_import_complete").is_file())

    async def test_large_legacy_import_resumes_after_failed_batch(self):
        source = self.root / "old.db"
        marker = self.root / "database/.sqlite_import_complete"
        with closing(sqlite3.connect(source)) as db:
            db.execute("CREATE TABLE originiterator (url TEXT, name TEXT)")
            db.execute("CREATE TABLE videorecord (url TEXT, title TEXT)")
            db.executemany("INSERT INTO videorecord VALUES (?, 'Old')",
                           [(f"https://example.test/{n}",) for n in range(505)])
            db.commit()

        calls = []
        async def fail_second(repo, operations):
            calls.append(len(operations))
            if len(calls) == 2:
                raise PocketBaseError("interrupted")
            await batch(repo, operations)

        with patch("src.database.legacy.batch", side_effect=fail_second), \
                self.assertLogs("src.database.legacy", level="WARNING"):
            history = await load_cli_history(self.settings)
        self.assertEqual(calls, [500, 5])
        self.assertFalse(marker.exists())
        self.assertEqual(len(history._videos), 500)
        await history.record_download("https://example.test/1", "New")
        await close_cli_tracker()
        history = await load_cli_history(self.settings)
        self.assertEqual(history._videos["https://example.test/1"]["title"], "New")
        self.assertEqual(len(history._videos), 505)
        self.assertEqual(marker.read_text(), "Imported 5 video records\n")

    async def test_history_reuses_origin_name_and_parses_string_dates(self):
        history = await load_cli_history(self.settings)
        origin = "https://example.test/profile"
        await history.record_download("https://example.test/first", origin_iterator_url=origin,
                                      origin_iterator_name="Profile")
        record = await history.record_download("https://example.test/second", origin_iterator_url=origin,
                                               publish_date="2026-03-04T00:30:00+02:00")
        self.assertTrue(record["publish_date"].startswith("2026-03-03 22:30:00"))
        self.assertEqual(history.get_available_iterators()[0]["name"], "Profile")

    async def test_checksum_read_failure_does_not_replace_the_original_baseline(self):
        history = await load_cli_history(self.settings)
        url = "https://example.test/clip"
        path = self.root / "video.mp4"
        path.write_bytes(b"original")
        saved = await history.record_download(url, output_path=path)
        path.write_bytes(b"different")
        with patch("src.database.tracker.file_digest", side_effect=OSError("read failed")):
            retry = await history.record_download(url, output_path=path)
        self.assertEqual(retry["sha256"], saved["sha256"])
        self.assertFalse(retry["file_fingerprint"])
        self.assertFalse(retry["integrity"])
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            await history.verify_existing(url, path)

    async def test_account_url_parameters_are_not_needed_to_verify_after_restart(self):
        history = await load_cli_history(self.settings)
        url = "https://www.pornhub.com/view_video.php?viewkey=abc"
        path = self.root / "video.mp4"
        path.write_bytes(b"fixture")
        saved = await history.record_download(url + "&token=private", output_path=path, is_from_account=True)
        self.assertEqual((saved["url"], saved["video_id"]), (url, url))
        await close_cli_tracker()
        history = await load_cli_history(self.settings)
        path.write_bytes(b"altered")
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            await history.verify_existing(url + "&token=changed", path)

    async def test_concurrent_direct_and_collection_downloads_survive_restart(self):
        direct = SimpleNamespace(url="https://example.test/album", title="Album", album_id=42)
        gallery = self.root / "album"
        gallery.mkdir()
        (gallery / "1.jpg").write_bytes(b"x" * 1024**2)
        video = VideoObject("https://example.test/movie", "Clip", "", None, [], "", "2", None, [720], "pending")
        origin = "https://example.test/profile"
        await asyncio.gather(
            record_cli_download(self.settings, direct, DownloadOutcome("completed", gallery)),
            record_cli_download(self.settings, video, DownloadOutcome("failed", self.root / "video", (4,)),
                                origin_url=origin, origin_name="Profile"),
        )
        await close_cli_tracker()
        history = await load_cli_history(self.settings)
        self.assertEqual([row["url"] for row in history.get_available_iterators()], [origin])
        self.assertEqual(history._videos[video.url]["missing_segments"], [4])
        stats = history.get_dashboard_stats()
        self.assertEqual(stats["totalSizeMb"], 1.0)
        self.assertEqual(stats["total"], 2)
        self.assertEqual({row["name"] for row in stats["sources"]}, {"Profile", "Direct downloads"})

    async def test_desktop_file_operations_leave_cli_gallery_directories_alone(self):
        album = SimpleNamespace(url="https://www.pornhub.com/album/42", title="Album", album_id=42)
        old = self.root / "media"
        gallery = old / "album"
        gallery.mkdir(parents=True)
        (gallery / "1.jpg").write_bytes(b"fixture")
        await record_cli_download(self.settings, album, DownloadOutcome("completed", gallery))
        history = await load_cli_history(self.settings)
        repo = CreatorRepository(await history.open_database())
        await repo.enable_batches()
        clip = old / "clip.mp4"
        clip.write_bytes(b"video")
        await history.record_download("https://example.test/clip", output_path=clip)
        result = await verify_downloads(repo, asyncio.Lock(), history._save_lock, threading.Event(), full=True)
        self.assertIsNotNone(result)
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["unreadable"], 0)
        plan = await plan_relocation(repo, str(old), str(self.root / "new"), "move")
        self.assertEqual(set(plan["files"]), {clip})
        self.assertFalse(plan["missing"])
        await history.refresh_cache()
        self.assertEqual(history._videos[album.url]["status"], "completed")
        self.assertEqual(history._videos[album.url]["output_path"], str(gallery))
