"""Exercise the CLI helper against disposable installations, including process death."""
import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from tuf.api.exceptions import DownloadHTTPError, DownloadLengthMismatchError

from src.cli import self_update
from src.cli import update_installer as installer
from src.shared import update_cache


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(installer, "data_dir", return_value=self.root / "data"))
        self.exe = self.root / "renamed-cli"
        self.exe.write_bytes(b"old cli")
        self.pocket = self.root / "pocketbase"
        self.pocket.write_bytes(b"old db")
        self.legal = self.root / "fixture_LEGAL.zip"
        self.legal.write_bytes(b"old legal")
        self.stage = update_cache.create_stage(self.root, prefix=installer.PREFIX)
        self.journal = installer._journal(self.exe)

    def prepare(self, extra=()):
        archive = self.root / "bundle.zip"
        files = ["fixture", "pocketbase", self.legal.name, *extra]
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("manifest.json", json.dumps(dict(
                executable="fixture", files=files, version="5.0", target="linux/amd64.zip",
                channel="stable", release_timestamp=123,
            )))
            for name in files:
                bundle.writestr(name, "new " + name)
        installer.stage_bundle(archive, self.stage, "linux/amd64.zip", "5.0", self.exe, 123, "stable")
        return installer.prepare_helper(self.stage, self.exe, None)

    def crash_after(self, name):
        digest = self.prepare()
        program = """
import os, sys
from pathlib import Path
from src.cli import update_installer as installer
stage, exe = map(Path, sys.argv[1:3])
installer.data_dir = lambda: stage.parent / 'data'
replace = os.replace
def interrupt(src, dst):
    replace(src, dst)
    if Path(src) == stage / 'new' / sys.argv[3]:
        os._exit(22)
installer.os.replace = interrupt
installer.apply_update(stage, exe, sys.argv[4])
"""
        process = subprocess.run([sys.executable, "-c", program, self.stage, self.exe, name, digest],
                                 cwd=Path(__file__).resolve().parents[3], timeout=15)
        self.assertEqual(process.returncode, 22)
        self.assertTrue(self.journal.exists())

    def test_interrupted_replacement_recovers_before_next_install(self):
        self.crash_after(self.pocket.name)
        self.assertEqual(self.pocket.read_bytes(), b"new pocketbase")
        self.assertEqual(self.exe.read_bytes(), b"old cli")
        installer.recover_interrupted(self.exe)
        self.assertEqual(self.pocket.read_bytes(), b"old db")
        self.assertFalse(self.journal.exists())

    def test_crash_after_final_swap_keeps_successful_install(self):
        self.crash_after(self.exe.name)
        installer.recover_interrupted(self.exe)
        self.assertEqual(self.exe.read_bytes(), b"new fixture")
        self.assertEqual(self.pocket.read_bytes(), b"new pocketbase")
        self.assertFalse(self.journal.exists())

    @unittest.skipIf(os.name == "nt", "POSIX executable permissions")
    def test_recovery_restores_permissions_even_when_contents_match(self):
        self.pocket.write_bytes(b"new pocketbase")
        self.pocket.chmod(0o644)
        self.crash_after(self.pocket.name)
        self.assertTrue(os.access(self.pocket, os.X_OK))
        installer.recover_interrupted(self.exe)
        self.assertEqual(self.pocket.stat().st_mode & 0o777, 0o644)

    def test_check_only_leaves_recovery_pending_until_next_install(self):
        self.crash_after(self.pocket.name)
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(self_update, "_installation_path", return_value=self.exe), \
                patch.object(self_update, "_find_offer", return_value=None), redirect_stdout(io.StringIO()):
            self.assertEqual(self_update.run_self_update(check_only=True, assume_yes=False), 0)
            self.assertTrue(self.journal.exists())
            self.assertEqual(self.pocket.read_bytes(), b"new pocketbase")
            self.assertEqual(self_update.run_self_update(check_only=False, assume_yes=False), 0)
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.pocket.read_bytes(), b"old db")

    def test_partial_rollback_attempts_every_file_and_preserves_later_edits(self):
        digest = self.prepare(["added"])
        replace = os.replace

        def fail(src, dst):
            if Path(src) in (self.stage / "new" / self.exe.name, self.stage / "previous" / self.legal.name):
                raise OSError("file in use")
            replace(src, dst)

        with patch.object(installer.os, "replace", fail):
            self.assertEqual(installer.apply_update(self.stage, self.exe, digest), 1)
        self.assertIn("incomplete", (self.stage / "result.txt").read_text())
        self.assertTrue(self.journal.exists())
        self.assertFalse((self.root / "added").exists())
        self.assertEqual(self.pocket.read_bytes(), b"old db")
        self.assertEqual(self.exe.read_bytes(), b"old cli")
        self.legal.write_bytes(b"user edited")
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            installer.recover_interrupted(self.exe)
        self.assertEqual(self.legal.read_bytes(), b"user edited")
        self.legal.write_bytes(b"new fixture_LEGAL.zip")
        installer.recover_interrupted(self.exe)
        self.assertEqual(self.legal.read_bytes(), b"old legal")
        self.assertFalse(self.journal.exists())

    def test_keyboard_interrupt_rolls_back_and_propagates(self):
        digest = self.prepare()
        replace = os.replace

        def interrupt(src, dst):
            replace(src, dst)
            if Path(src) == self.stage / "new" / self.pocket.name:
                raise KeyboardInterrupt

        with patch.object(installer.os, "replace", interrupt), self.assertRaises(KeyboardInterrupt):
            installer.apply_update(self.stage, self.exe, digest)
        self.assertEqual(self.pocket.read_bytes(), b"old db")
        self.assertFalse(self.journal.exists())

    def test_changed_plan_or_file_stops_before_replacement(self):
        digest = self.prepare()
        path = self.stage / "plan.json"
        plan = path.read_bytes()
        path.write_bytes(plan + b" ")
        with self.assertRaisesRegex(ValueError, "plan changed"):
            installer.apply_update(self.stage, self.exe, digest)
        path.write_bytes(plan)
        (self.stage / "new" / self.exe.name).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "file changed"):
            installer.apply_update(self.stage, self.exe, digest)
        self.assertEqual(self.exe.read_bytes(), b"old cli")
        self.assertFalse(self.journal.exists())

    def test_collisions_and_invalid_destinations_fail_before_extraction(self):
        for name in ("RENAMED-CLI", "pocketBase", "folder/document", "nested\\document"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.prepare([name])
        self.legal.unlink()
        self.legal.mkdir()
        with self.assertRaisesRegex(ValueError, "regular files"):
            self.prepare()
        self.assertFalse((self.stage / "new").exists())

    def test_space_includes_helper_and_backups(self):
        with patch.object(installer, "require_space", side_effect=OSError("disk full")) as space, \
                self.assertRaisesRegex(OSError, "disk full"):
            self.prepare()
        expected = sum(len(b) for b in (b"new fixture", b"new pocketbase", b"new fixture_LEGAL.zip",
                                       b"old db", b"old legal", b"old cli", b"old cli"))
        space.assert_called_once_with(self.stage, expected)
        self.assertFalse((self.stage / "new").exists())

    def test_cleanup_keeps_active_recent_and_unfinished_work(self):
        def stage(pid, *, complete=True, old=True):
            path = update_cache.create_stage(self.root, prefix=installer.PREFIX)
            if complete:
                (path / "complete").write_bytes(b"1")
            update_cache.hand_off(path, pid)
            if old:
                os.utime(path.with_suffix(".owner"), (1, 1))
            return path

        expired = stage(123)
        keep = [stage(123, old=False), stage(123, complete=False), stage(124), stage(0)]
        with patch.object(update_cache, "owner_exited", side_effect=lambda pid: pid == 123):
            installer.prune_stages(self.root)
        self.assertFalse(expired.exists())
        self.assertFalse(expired.with_suffix(".owner").exists())
        self.assertTrue(all(path.exists() for path in keep))


class CliUpdateWorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.exe = self.root / "cli"
        self.exe.write_bytes(b"old")
        offer = dict(cache=self.root, target=Mock(length=1), updater=Mock(), fetcher=Mock(),
                     name="linux/amd64.zip", version="5.0", released=123, channel="stable")
        self.enterContext(patch.object(self_update, "_find_offer", return_value=offer))
        self.enterContext(patch.object(self_update, "_installation_path", return_value=self.exe))
        self.launch = self.enterContext(patch.object(self_update.subprocess, "Popen"))
        self.errors = self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(redirect_stdout(io.StringIO()))

    async def test_cancel_waits_for_download_and_never_launches(self):
        started, stopped, release = threading.Event(), threading.Event(), threading.Event()

        def download(*args, cancel, **kwargs):
            started.set()
            if cancel.wait(5):
                stopped.set()
            release.wait(5)
            return self.root / "bundle.zip"

        with patch.object(self_update, "_download_update", download):
            task = asyncio.create_task(self_update.run_self_update_async(check_only=False, assume_yes=True))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                task.cancel()
                self.assertTrue(await asyncio.to_thread(stopped.wait, 3))
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.launch.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [self.exe])

    async def test_launch_failure_cleans_stage_without_signalling_success(self):
        self.launch.side_effect = OSError("failed at https://example.invalid/private")
        staged = Mock()
        with patch.object(self_update, "_prepare", return_value="digest"):
            result = await self_update.run_self_update_async(check_only=False, assume_yes=True, on_staged=staged)
        self.assertEqual(result, 1)
        self.assertNotIn("private", self.errors.getvalue())
        staged.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [self.exe])

    async def test_menu_callback_failure_preserves_launched_helper(self):
        self.launch.return_value.pid = 123
        staged = Mock(side_effect=RuntimeError("menu closed"))
        with patch.object(self_update, "_prepare", return_value="digest"):
            result = await self_update.run_self_update_async(check_only=False, assume_yes=True, on_staged=staged)
        self.assertEqual(result, 0)
        self.launch.assert_called_once()
        stage = Path(self.launch.call_args.args[0][2])
        self.assertTrue(stage.is_dir())
        self.assertEqual(stage.with_suffix(".owner").read_text(), "123")

    async def test_redirected_input_cannot_approve_an_install(self):
        with patch.object(self_update.sys.stdin, "isatty", return_value=False), \
                patch.object(self_update.prompts, "confirm") as confirm:
            result = await self_update.run_self_update_async(check_only=False, assume_yes=False)
        self.assertEqual(result, 0)
        confirm.assert_not_called()
        self.launch.assert_not_called()


class FeedTests(unittest.TestCase):
    def test_only_unavailable_feeds_allow_partial_results(self):
        with tempfile.TemporaryDirectory() as temp:
            build = Path(temp) / "build.json"
            build.write_text(json.dumps({"version": "4.0", "target": "linux/amd64.zip"}))
            self.enterContext(patch.object(self_update, "BUILD_FILE", build))
            self.enterContext(patch.object(self_update, "user_cache_dir", return_value=temp))
            self.enterContext(patch("src.cli.settings.SettingsStore"))
            updater = self.enterContext(patch.object(self_update, "Updater"))
            newer = Mock(custom=dict(version="5.0", channel="stable", release_timestamp=123), length=1)
            current = Mock(custom=dict(version="4.0", channel="stable"))
            missing = DownloadHTTPError("not found", 404)
            for stable, beta, code, partial in (
                (newer, TimeoutError(), 0, True), (current, TimeoutError(), 1, False),
                (current, missing, 0, False), (missing, missing, 1, False),
                (newer, DownloadLengthMismatchError("bad length"), 1, False),
            ):
                with self.subTest(stable=stable, beta=beta), redirect_stderr(io.StringIO()) as errors, \
                        redirect_stdout(io.StringIO()), patch.object(self_update, "_installation_path") as install:
                    updater.return_value.get_targetinfo.side_effect = [stable, beta]
                    self.assertEqual(self_update.run_self_update(check_only=True, assume_yes=True, channel="beta"), code)
                    self.assertEqual("One release feed" in errors.getvalue(), partial)
                    install.assert_not_called()
