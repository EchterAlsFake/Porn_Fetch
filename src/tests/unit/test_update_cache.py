"""Cross-frontend ownership checks with disposable stages and simulated launches."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.shared import update_cache as cache


class UpdateCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "updates"
        self.stage = cache.create_stage(self.folder, prefix="repository-")
        self.marker = self.stage.with_suffix(".owner")

    def test_bad_prefix_cannot_create_an_untracked_stage(self):
        with self.assertRaises(ValueError):
            cache.create_stage(self.folder, prefix="../other-")
        self.assertEqual(list(self.root.iterdir()), [self.folder])

    def test_only_canonical_pid_files_authorize_tracking(self):
        exited = Mock(return_value=True)
        for data in (b"", b"+42", b"4_2", b"0042", b"-1", b"42\n", b"2147483648", b"1" * 10000, b"\xff"):
            with self.subTest(data=data[:12]):
                self.marker.write_bytes(data)
                os.utime(self.marker, (1, 1))
                self.assertFalse(cache.tracked(self.stage))
                cache.prune_stages(self.folder, "repository-", age=60, exited=exited)
                cache.discard_stage(self.stage)
                self.assertTrue(self.stage.exists())
        exited.assert_not_called()

    def test_links_cannot_redirect_updates_or_cleanup(self):
        alias = self.root / "alias"
        try:
            alias.symlink_to(self.folder, target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        with self.assertRaises(ValueError):
            cache.create_stage(alias, prefix="repository-")
        cache.discard_stage(alias / self.stage.name)
        self.assertTrue(self.stage.exists())
        real = self.stage.rename(self.root / "unrelated")
        self.stage.symlink_to(real, target_is_directory=True)
        self.assertFalse(cache.tracked(self.stage))
        self.stage.unlink()
        real.rename(self.stage)
        marker = self.marker.rename(self.root / "pid")
        self.marker.symlink_to(marker)
        self.assertFalse(cache.tracked(self.stage))
        cache.discard_stage(self.stage)
        self.assertTrue(self.stage.exists())

    def test_missing_pending_or_foreign_ownership_blocks_launch_and_discard(self):
        with patch.object(cache.subprocess, "Popen") as launch:
            for pid in (None, 0, os.getpid() + 1):
                self.marker.unlink(missing_ok=True)
                if pid is not None:
                    self.marker.write_text(str(pid))
                with self.assertRaises(ValueError):
                    cache.launch_helper(self.stage, ["helper"])
                cache.discard_stage(self.stage)
                self.assertTrue(self.stage.is_dir())
            launch.assert_not_called()

    def test_recheck_after_inspecting_backup_or_process(self):
        os.utime(self.marker, (1, 1))

        def change_owner(stage):
            cache.begin_handoff(stage)
            return True

        cache.prune_stages(self.folder, "repository-", age=60, exited=lambda pid: True, complete=change_owner)
        self.assertTrue(self.stage.is_dir())
        self.assertEqual(self.marker.read_bytes(), b"0")

    def test_frozen_child_can_take_over_from_its_bootloader(self):
        cache.begin_handoff(self.stage)
        cache.hand_off(self.stage, 123)
        with patch.object(cache.os, "getppid", return_value=123):
            cache.hand_off(self.stage, os.getpid())
        self.assertEqual(self.marker.read_text(), str(os.getpid()))
        cache.hand_off(self.stage, 456)
        cache.discard_stage(self.stage)
        self.assertTrue(self.stage.is_dir())

    def test_record_failure_after_successful_launch_retains_pending_stage(self):
        def start(command):
            self.assertEqual(self.marker.read_bytes(), b"0")
            self.enterContext(patch.object(cache, "atomic_write", side_effect=OSError("disk full")))
            return Mock(pid=42)

        with (patch.object(cache.subprocess, "Popen", side_effect=start) as launch,
              self.assertLogs(cache.logger, "WARNING")):
            cache.launch_helper(self.stage, ["helper"])
        launch.assert_called_once()
        cache.discard_stage(self.stage)
        self.assertEqual(self.marker.read_bytes(), b"0")
        self.assertTrue(self.stage.is_dir())
