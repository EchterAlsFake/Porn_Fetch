import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.backend.download_cleanup import clean, plan_cleanup


class DownloadCleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Cleanup rejects symlinked ancestors, including macOS /tmp.
        self.root = Path(tmp.name).resolve() / "profile"
        self.cache = self.root / "cache"
        self.output = self.root / "downloads"
        self.output.mkdir(parents=True)
        self.job = "1" * 32
        self.segment = self.cache / "segments" / self.job / "seg_0001.ts"
        self.segment.parent.mkdir(parents=True)
        self.segment.write_bytes(b"part")
        self.stop = Event()

    def plan(self):
        return plan_cleanup(self.cache, self.output, None, "")

    async def test_confirmation_retains_queue_files_and_new_downloads(self):
        from src.backend import application

        queue = self.cache / "download-queue.json"
        queue.write_text("[]")
        backend = SimpleNamespace(notifications=Mock(), cleanupChanged=Mock(), tr=lambda text: text)
        with patch.object(application, "TEMP_DIRECTORY", self.cache), \
                patch.object(application, "app_settings", SimpleNamespace(output_path=self.output, android_output_folder="")):
            await application.Backend._cleanup(backend, False)
            backend.notifications.request_decision.assert_called_once()
            self.assertTrue(self.segment.exists())
            other = self.segment.with_name("seg_0002.ts")
            other.write_bytes(b"new")
            await application.Backend._cleanup(backend, True)
            self.assertFalse(self.segment.exists())
            self.assertTrue(other.exists())
            self.assertTrue(queue.exists())
            backend.notifications.publish.assert_called_once_with(
                "Space freed: " + application.QLocale().formattedDataSize(4), "Cleanup complete", key="cleanup")

    async def test_old_raw_and_hls_parts_only(self):
        suffix = ".unverified-" + "a" * 32
        files = ["video.mp4" + suffix, "video.mp4.raw-state.json" + suffix, "clip.mp4.tmp" + suffix]
        keep = ["video.mp4", "file.mp4.raw-state.json", "file.mp4", "other.mp4" + suffix, "unrelated.tmp"]
        for name in files + keep:
            (self.output / name).write_bytes(b"abc")
        self.assertEqual(await clean(self.plan(), self.stop), 13)
        self.assertEqual(sorted(p.name for p in self.output.iterdir()), sorted(keep))

    async def test_cancel_changed_files_and_symlinks(self):
        files = self.plan()
        self.stop.set()
        self.assertEqual(await clean(files, self.stop), 0)
        self.stop.clear()
        self.segment.write_bytes(b"replacement")
        self.assertEqual(await clean(files, self.stop), 0)
        try:
            self.segment.with_name("seg_77.ts").symlink_to(self.segment)
        except OSError:
            self.skipTest("Links unavailable")
        self.assertEqual(len(self.plan()), 1)
        alias = self.root.with_name("alias")
        alias.symlink_to(self.root, target_is_directory=True)
        files = plan_cleanup(alias / "cache", self.output, None, "")
        self.assertEqual(len(files), 1)
        self.assertEqual(await clean(files, self.stop), 0)
        self.assertTrue(self.segment.exists())

    async def test_private_copies_require_matching_export(self):
        exported = self.root / "export"
        exported.mkdir()
        for name in ("same.mp4", "missing.mp4", "different.mp4"):
            (self.output / name).write_bytes(b"video")
        (exported / "same.mp4").write_bytes(b"video")
        (exported / "different.mp4").write_bytes(b"other")
        files = plan_cleanup(self.cache, self.output, self.output, exported.as_uri())
        self.assertEqual(await clean(files, self.stop), 9)
        self.assertEqual((exported / "same.mp4").read_bytes(), b"video")
        self.assertFalse((self.output / "same.mp4").exists())
        self.assertTrue((self.output / "missing.mp4").exists())
        self.assertTrue((self.output / "different.mp4").exists())

    async def test_android_data_alias_preserves_checks_below_the_private_root(self):
        alias = self.root.with_name("android-user")
        try:
            alias.symlink_to(self.root, target_is_directory=True)
            (self.cache / "creator-downloads").symlink_to(self.output, target_is_directory=True)
        except OSError:
            self.skipTest("Links unavailable")
        exported = self.root / "shared"
        exported.mkdir()
        data = (b"\x47\x40\x00\x10" + bytes(184)) * 5
        for name in ("new", "legacy", "different"):
            (self.output / f"{name}.mp4").write_bytes(data)
        (exported / "new.ts").write_bytes(data)
        (exported / "legacy.mp4").write_bytes(data)
        (exported / "different.ts").write_bytes(b"x" * len(data))
        (exported / "different.mp4").write_bytes(b"y" * len(data))
        private = alias / "downloads"
        plan = plan_cleanup(alias / "cache", private, private, exported.as_uri())
        self.assertEqual(len(plan), 4)
        self.assertEqual(await clean(plan, self.stop), 4 + 2 * len(data))
        self.assertEqual(list(self.output.iterdir()), [self.output / "different.mp4"])
        self.assertEqual((exported / "new.ts").read_bytes(), data)
        self.assertEqual((exported / "legacy.mp4").read_bytes(), data)

    async def test_shared_downloads_lookup_is_read_only_and_preserves_resuming_files(self):
        from src.backend.android_storage import SHARED_DOWNLOADS

        exported = self.root / "shared.mp4"
        exported.write_bytes(b"finished")
        private = self.output / "shared.mp4"
        private.write_bytes(exported.read_bytes())
        resuming = self.output / "next.mp4"
        resuming.write_bytes(exported.read_bytes())
        files = plan_cleanup(self.cache, self.output, self.output, SHARED_DOWNLOADS)
        Path(f"{resuming}.raw-state.json").write_text("{}")
        with patch("src.backend.download_cleanup.save_shared_download", return_value=str(exported)) as lookup:
            self.assertEqual(await clean(files, self.stop), 12)
            lookup.assert_any_await(private, True, lookup_only=True, display_name=private.name)
        self.assertTrue(resuming.exists())
        self.assertFalse(private.exists())
        self.assertEqual(exported.read_bytes(), b"finished")

    async def test_checkpoint_cleanup_keeps_standalone_public_marker(self):
        states = self.cache / "states"
        states.mkdir()
        standalone = states / ("b" * 32 + ".public")
        checkpoint = states / self.job
        marker = checkpoint.with_suffix(".public")
        for path in (standalone, checkpoint, marker):
            path.write_bytes(b"data")
        self.assertEqual(await clean(self.plan(), self.stop), 12)
        self.assertEqual(list(states.iterdir()), [standalone])
