"""Filesystem races, cancellation and portable library input without a running database."""
import asyncio
import errno
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from src.database.creators import MEMBERSHIPS, VIDEOS
from src.database.integrity import verify_downloads
from src.database.relocate import apply_relocation, plan_relocation
from src.database.transfer import COLLECTIONS, export_library, read_library


class LibraryFilesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / "old" / "nested" / "media.mp4"
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(b"fixture")
        self.target = self.root / "new" / "nested" / "media.mp4"
        self.row = dict(id="a" * 15, status="completed", output_path=str(self.source), identity="fixture")
        self.repo = SimpleNamespace(all=self.rows, client=SimpleNamespace(request=AsyncMock()))
        self.batch = self.enterContext(patch("src.database.relocate.batch", new_callable=AsyncMock))

    async def rows(self, collection, **kwargs):
        if collection == VIDEOS:
            yield self.row

    async def plan(self, mode="move"):
        return await plan_relocation(self.repo, str(self.root / "old"), str(self.root / "new"), mode)

    async def test_relocation_rejects_ambiguous_destinations(self):
        old = str(self.root / "old")
        for value in ["relative", str(self.source)]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                await plan_relocation(self.repo, old, value, "move")
        if os.name != "nt":
            with self.assertRaisesRegex(ValueError, "full folder paths"):
                await plan_relocation(self.repo, old, r"D:\missing-drive", "locate")

    async def test_existing_export_is_refused_before_collecting_records_or_backing_up(self):
        destination = self.root / "already.zip"
        destination.write_bytes(b"original")
        with (patch("src.database.transfer.records") as records,
              patch("src.database.transfer.native_backup") as backup,
              self.assertRaises(FileExistsError)):
            await export_library(self.repo, self.root, destination)
        records.assert_not_called()
        backup.assert_not_called()
        self.assertEqual(destination.read_bytes(), b"original")

    async def test_source_replaced_after_commit_is_retained(self):
        async def replace():
            self.source.unlink()
            self.source.write_bytes(b"new local content")

        retained = await apply_relocation(self.repo, await self.plan(), paths_updated=replace)
        self.assertEqual(retained, 1)
        self.assertEqual(self.source.read_bytes(), b"new local content")
        self.assertEqual(self.target.read_bytes(), b"fixture")

    async def test_destination_replaced_after_commit_prevents_source_deletion(self):
        async def replace():
            self.target.write_bytes(b"different")

        retained = await apply_relocation(self.repo, await self.plan(), paths_updated=replace)
        self.assertEqual(retained, 1)
        self.assertEqual(self.source.read_bytes(), b"fixture")
        self.assertEqual(self.target.read_bytes(), b"different")

    async def test_change_after_preview_stops_move(self):
        plan = await self.plan()
        before = self.source.stat()
        self.source.write_bytes(b"changed")
        os.utime(self.source, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "changed"):
            await apply_relocation(self.repo, plan)
        self.batch.assert_not_awaited()
        self.assertFalse(self.target.exists())

    @unittest.skipUnless(os.name == "nt", "Windows last-write timestamp reuse")
    async def test_same_size_edit_after_commit_keeps_both_files(self):
        for path in (self.source, self.target):
            with self.subTest(path=path):
                async def edit():
                    before = path.stat()
                    path.write_bytes(b"changed")
                    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

                retained = await apply_relocation(self.repo, await self.plan(), paths_updated=edit)
                self.assertEqual(retained, 1)
                self.assertTrue(self.source.exists())
                self.assertTrue(self.target.exists())
                self.assertEqual(path.read_bytes(), b"changed")
                self.target.unlink()
                self.source.write_bytes(b"fixture")

    @unittest.skipUnless(os.name == "nt", "Windows last-write timestamp reuse")
    async def test_locate_rechecks_a_legacy_file_without_a_saved_checksum(self):
        self.target.parent.mkdir(parents=True)
        self.source.rename(self.target)
        plan = await self.plan("locate")
        before = self.target.stat()
        self.target.write_bytes(b"changed")
        os.utime(self.target, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "changed"):
            await apply_relocation(self.repo, plan)
        self.batch.assert_not_awaited()

    async def test_rollback_leaves_an_unrelated_replacement_alone(self):
        def replace(path, stop):
            path.unlink()
            path.write_bytes(b"someone else's file")
            raise OSError("read failed")

        with patch("src.database.relocate.file_digest", side_effect=replace), self.assertRaises(OSError):
            await apply_relocation(self.repo, await self.plan())
        self.batch.assert_not_awaited()
        self.assertEqual(self.source.read_bytes(), b"fixture")
        self.assertEqual(self.target.read_bytes(), b"someone else's file")

    async def test_missing_commit_response_keeps_both_files(self):
        self.batch.side_effect = TimeoutError()
        with self.assertRaisesRegex(ValueError, "could not be confirmed"):
            await apply_relocation(self.repo, await self.plan())
        self.assertEqual(self.source.read_bytes(), self.target.read_bytes())

    async def test_symlink_inside_new_root_cannot_redirect_a_move_or_relink(self):
        plan = await self.plan()
        outside = self.root / "unrelated"
        outside.mkdir()
        self.target.parents[1].mkdir()
        try:
            self.target.parent.symlink_to(outside, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        with self.assertRaisesRegex(ValueError, "symbolic links"):
            await apply_relocation(self.repo, plan)
        self.assertEqual(list(outside.iterdir()), [])
        (outside / self.target.name).write_bytes(b"fixture")
        with self.assertRaisesRegex(ValueError, "symbolic links"):
            await self.plan("locate")
        self.batch.assert_not_awaited()

    async def test_cancelling_move_joins_worker_and_removes_its_copy(self):
        started = threading.Event()
        stopped = threading.Event()

        def verify(path, stop):
            started.set()
            stop.wait(3)
            stopped.set()
            raise InterruptedError()

        with patch("src.database.relocate.file_digest", side_effect=verify):
            task = asyncio.create_task(apply_relocation(self.repo, await self.plan()))
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
        self.assertTrue(stopped.is_set())
        self.assertFalse(self.target.exists())
        self.assertTrue(self.source.exists())
        self.batch.assert_not_awaited()

    async def test_cancelled_integrity_scan_stops_hashing_before_returning(self):
        stop, started, stopped = threading.Event(), threading.Event(), threading.Event()

        def digest(path, event, **kwargs):
            started.set()
            event.wait(3)
            stopped.set()
            raise InterruptedError()

        with patch("src.database.integrity.file_digest", side_effect=digest):
            task = asyncio.create_task(verify_downloads(self.repo, asyncio.Lock(), asyncio.Lock(), stop))
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
        self.assertTrue(stopped.is_set())
        self.repo.client.request.assert_not_awaited()

    async def test_cancelled_export_releases_native_backup_only_after_writer_stops(self):
        started, release = threading.Event(), threading.Event()
        backup = self.root / "snapshot.zip"
        backup.write_bytes(b"native")

        def write(*args):
            started.set()
            release.wait(3)

        with (patch("src.database.transfer.native_backup", return_value=backup),
              patch("src.database.transfer._write_export", side_effect=write)):
            task = asyncio.create_task(export_library(self.repo, self.root, self.root / "export.zip"))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.sleep(0)
                self.repo.client.request.assert_not_awaited()
                self.assertFalse(task.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.repo.client.request.assert_awaited_once_with("DELETE", "/api/backups/snapshot.zip")

    @unittest.skipIf(os.name == "nt", "Windows uses exclusive rename")
    async def test_export_without_hardlinks_is_private_and_never_replaces(self):
        backup = self.root / "snapshot.zip"
        backup.write_bytes(b"native")
        destination = self.root / "export.zip"
        with (patch("src.database.transfer.native_backup", return_value=backup),
              patch("src.database.transfer.os.link", side_effect=OSError(errno.ENOTSUP, "no hardlinks"))):
            await export_library(self.repo, self.root, destination)
            self.assertEqual(destination.stat().st_mode & 0o077, 0)
            original = destination.read_bytes()
            with self.assertRaises(FileExistsError):
                await export_library(self.repo, self.root, destination)
            self.assertEqual(destination.read_bytes(), original)

    def test_invalid_export_is_rejected_before_import(self):
        path = self.root / "export.zip"
        with ZipFile(path, "w"):
            pass
        with self.assertRaises(ValueError):
            read_library(path)
        tables = {name: [] for name in COLLECTIONS}
        data = {"format": "pornfetch-library", "version": 1, "collections": tables}
        for payload in (
            data | {"version": True},
            data | {"collections": tables | {VIDEOS: [self.row, self.row | {"id": "b" * 15}]}},
            data | {"collections": tables | {VIDEOS: [self.row | {"owner": ["invalid"]}]}},
            data | {"collections": tables | {VIDEOS: [self.row | {"sha256": "bad"}]}},
            data | {"collections": tables | {MEMBERSHIPS: [{"id": "a" * 15}]}},
        ):
            with self.subTest(payload=payload), ZipFile(path, "w") as archive:
                archive.writestr("library.json", json.dumps(payload))
            with self.assertRaises(ValueError):
                read_library(path)

    async def test_cancelled_batch_finishes_before_restoring_limits(self):
        from src.database.client import PocketBaseClient
        from src.database.transfer import batch

        client = PocketBaseClient("http://127.0.0.1", timeout=5)
        previous = {"enabled": False, "maxRequests": 20}
        started, release = threading.Event(), threading.Event()
        sequence = []

        def send(method, path, body, query, authenticated, timeout):
            if method == "GET":
                return {"batch": previous}
            if method == "PATCH":
                sequence.append("restore" if body["batch"] == previous else "enable")
            if method == "POST":
                sequence.append(timeout)
                started.set()
                release.wait(3)
                sequence.append("finished")
            return {}

        with patch.object(client, "_request_sync", side_effect=send):
            task = asyncio.create_task(batch(SimpleNamespace(client=client), [{"method": "POST"}]))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                self.assertEqual(client.timeout, 5)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(sequence, ["enable", 180, "finished", "restore"])
        self.assertFalse(client.batch_settings_lock.locked())
