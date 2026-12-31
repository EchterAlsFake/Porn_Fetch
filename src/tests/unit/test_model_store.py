"""Tracking data integrity across CLI sessions and overlapping scans."""
import json
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from filelock import Timeout

from src.cli.model_store import ModelStore, ModelStoreError

PROFILE = "https://www.xvideos.com/pornstars/example"
ALIAS = " http://WWW.XVIDEOS.COM/pornstars/example/?page=5#top "
FIRST = "https://www.xvideos.com/video.abc/original"
RENAMED = "https://xvideos.com/video.abc/renamed"
SECOND = "https://www.xvideos.com/video.def/title"


def _add_pending(path, barrier, prefix):
    store = ModelStore(path)
    for i in range(5):
        barrier.wait(timeout=15)
        store.update_pending(PROFILE, [f"https://www.xvideos.com/video.{prefix}{i}/title"])


class ModelStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "models.json"
        self.store = ModelStore(self.path)

    def test_concurrent_processes_keep_each_others_additions(self):
        self.store.add(PROFILE)
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        writers = [ctx.Process(target=_add_pending, args=(self.path, barrier, key)) for key in "ab"]
        try:
            for writer in writers:
                writer.start()
            for writer in writers:
                writer.join(30)
                self.assertEqual(writer.exitcode, 0)
        finally:
            for writer in writers:
                if writer.is_alive():
                    writer.terminate()
                    writer.join()
        self.assertEqual(self.store.counts(PROFILE), (0, 10))

    def test_saved_embed_and_watch_urls_merge_with_completed_winning(self):
        profile = "https://www.youporn.com/channel/example"
        embed = "https://www.youporn.com/embed/123/"
        watch = "https://www.youporn.com/watch/123/"
        self.path.write_text(json.dumps({profile: {"downloaded": [embed], "pending": [watch]}}))
        self.assertEqual(self.store.counts(profile), (1, 0))
        self.assertEqual(self.store.update_pending(profile, [watch]), 0)

    def test_merge_legacy_aliases_downloaded_wins_and_preserves_extension_data(self):
        self.path.write_text(json.dumps({
            ALIAS: {"pending": [FIRST, SECOND], "custom": {"version": 1}},
            PROFILE: {"downloaded": [RENAMED], "pending": [RENAMED]},
        }))
        self.assertEqual(self.store.models(), [(PROFILE, {"downloaded": [RENAMED], "pending": [SECOND]})])
        self.assertEqual(self.store.track(ALIAS, [FIRST], mode="uploads"), 0)
        saved = json.loads(self.path.read_text())
        self.assertEqual(list(saved), [PROFILE])
        self.assertEqual(saved[PROFILE]["custom"], {"version": 1})
        self.assertEqual(ModelStore(self.path).models()[0][1].get("mode"), "uploads")

    def test_explicit_tracking_is_atomic_and_unchanged_scans_do_not_rewrite(self):
        with patch.object(self.store, "_write", wraps=self.store._write) as write:
            self.assertEqual(self.store.track(ALIAS, [FIRST, RENAMED], mode="both"), 1)
            self.assertFalse(self.store.add(PROFILE))
            self.assertEqual(self.store.track(PROFILE, [RENAMED], mode="both"), 0)
            self.assertEqual(self.store.update_pending(ALIAS, [FIRST]), 0)
            self.store.mark_downloaded(PROFILE, SECOND)
            write.assert_called_once()
            self.store.mark_downloaded(ALIAS, RENAMED)
            self.store.mark_downloaded(PROFILE, FIRST)
            self.assertEqual(self.store.update_pending(PROFILE, [RENAMED]), 0)
            self.assertEqual(write.call_count, 2)
        self.assertEqual(self.store.models(), [(PROFILE, {"mode": "both", "downloaded": [FIRST], "pending": []})])

    def test_removal_survives_late_scan_and_completion(self):
        self.store.track(PROFILE, [FIRST], mode="videos")
        self.assertTrue(ModelStore(self.path).remove(ALIAS))
        with patch.object(self.store, "_write") as write:
            self.assertEqual(self.store.update_pending(PROFILE, [SECOND]), 0)
            self.store.mark_downloaded(PROFILE, FIRST)
            self.assertEqual(self.store.models(), [])
            write.assert_not_called()

    def test_reject_invalid_input_without_committing_partial_changes(self):
        private = "https://user:secret@www.xvideos.com/"
        for url in (" ", FIRST, "file:///tmp", private + "pornstars/test", PROFILE + "\x00",
                    "https://www.xvideos.com:invalid/pornstars/test"):
            with self.subTest(url=url), self.assertRaises(ModelStoreError) as raised:
                self.store.add(url)
            self.assertNotIn("secret", str(raised.exception))
        for links in (FIRST, [FIRST, PROFILE], [private + "video.abc/test"], [""]):
            with self.subTest(links=links), self.assertRaises(ModelStoreError):
                self.store.track(PROFILE, links, mode="both")
        with self.assertRaises(ModelStoreError):
            self.store.add(PROFILE, mode="invalid")
        self.assertFalse(self.path.exists())

    def test_import_only_when_enabled_valid_and_missing(self):
        legacy = self.root / "model_database.json"
        original = json.dumps({PROFILE: {"pending": [FIRST]}})
        legacy.write_text(original)
        legacy.chmod(0o644)
        with patch("src.cli.model_store.data_dir", return_value=self.root / "default"), patch.object(
            Path, "cwd", return_value=self.root
        ):
            self.assertEqual(ModelStore(legacy_paths=[]).models(), [])
            self.assertEqual(ModelStore(self.path).models(), [])
            self.assertEqual(ModelStore().counts(PROFILE), (0, 1))
        store = ModelStore(self.path, legacy_paths=[legacy])
        self.assertFalse(self.path.exists())
        self.assertEqual(store.counts(PROFILE), (0, 1))
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(store.remove(PROFILE))
        self.assertEqual(store.models(), [])
        self.assertEqual(legacy.read_text(), original)

    def test_invalid_legacy_database_cannot_create_or_replace_database(self):
        legacy = self.root / "old.json"
        store = ModelStore(self.path, legacy_paths=[legacy])
        for raw in ("{", json.dumps({PROFILE: {"pending": [FIRST, None]}})):
            legacy.write_text(raw)
            with self.assertRaises(ModelStoreError):
                store.add(PROFILE)
            self.assertFalse(self.path.exists())
            self.assertEqual(legacy.read_text(), raw)

    def test_unreadable_or_unsupported_database_is_never_overwritten(self):
        repeated = f'{{"{PROFILE}": {{"pending": []}}, "{PROFILE}": {{"pending": []}}}}'.encode()
        for raw in (b"{", b"\xff", b"[]", b'{"schema": 2, "profiles": {}}', b'{"invalid": null}', repeated):
            self.path.write_bytes(raw)
            with self.assertRaises(ModelStoreError):
                self.store.add(PROFILE)
            self.assertEqual(self.path.read_bytes(), raw)

    def test_partial_recovery_warns_and_backs_up_only_before_a_change(self):
        raw = json.dumps({PROFILE: {"pending": [FIRST, None], "downloaded": "invalid"}, "secret": None})
        self.path.write_text(raw)
        with self.assertLogs("src.cli.model_store", level="WARNING") as logs:
            self.assertEqual(self.store.counts(PROFILE), (0, 1))
            self.assertEqual(self.store.update_pending(PROFILE, [FIRST]), 0)
            self.assertEqual(list(self.root.glob("*.bak")), [])
            with patch("src.cli.model_store.private_backup", side_effect=OSError), self.assertRaises(OSError):
                self.store.update_pending(PROFILE, [SECOND])
            self.assertEqual(self.path.read_text(), raw)
            self.assertEqual(self.store.update_pending(PROFILE, [SECOND]), 1)
        backup, = self.root.glob("*.bak")
        self.assertEqual(backup.read_text(), raw)
        if os.name == "posix":
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertIn(backup.name, str(logs.output))
        self.assertNotIn("secret", str(logs.output))
        self.assertEqual(self.store.counts(PROFILE), (0, 2))

    def test_failed_publication_leaves_original_and_no_temporary_file(self):
        self.store.add(PROFILE)
        original = self.path.read_bytes()
        with patch("src.shared.file_io.os.replace", side_effect=OSError), self.assertRaises(OSError):
            self.store.update_pending(PROFILE, [FIRST])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.root.glob(".pornfetch-*")), [])
        self.assertEqual(self.store.update_pending(PROFILE, [FIRST]), 1)

    def test_lock_timeout_has_actionable_error(self):
        with patch("src.cli.model_store.FileLock", side_effect=Timeout("lock")), self.assertRaisesRegex(
            ModelStoreError, "busy"
        ):
            self.store.add(PROFILE)
        self.assertFalse(self.path.exists())
