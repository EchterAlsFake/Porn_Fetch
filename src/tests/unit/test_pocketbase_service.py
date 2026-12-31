"""Lifecycle and cancellation checks with controlled PocketBase workers."""
import asyncio
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.database.android import AndroidPocketBaseService
from src.database.client import PocketBaseClient
from src.database.errors import PocketBaseError
from src.database.service import PocketBaseService


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.service = PocketBaseService(self.root, binary_path=__file__)
        self.process = MagicMock()
        self.process.poll.return_value = None
        self.addAsyncCleanup(self.service.stop)

    def test_explicit_missing_binary_does_not_run_another_installation(self):
        with patch("src.database.installer.check_system_path", return_value=self.root / "other") as fallback:
            with self.assertRaises(PocketBaseError):
                self.service.find_binary(self.root / "missing")
            fallback.assert_not_called()

    def test_discovery_prefers_shared_location_and_keeps_older_installs(self):
        executable = "pocketbase.exe" if sys.platform == "win32" else "pocketbase"
        shared = self.root / "shared"
        legacy = self.root / "older"
        for directory in (shared / "bin", legacy):
            directory.mkdir(parents=True)
            (directory / executable).touch(mode=0o700)
        service = PocketBaseService(self.root)
        with patch.dict(os.environ, {"PORN_FETCH_POCKETBASE_BINARY": ""}), \
                patch("src.database.service.get_original_executable_path", return_value=None), \
                patch("src.database.service.__file__", str(self.root / "src/database/service.py")), \
                patch("src.database.installer.shared_data_dir", return_value=shared), \
                patch("src.database.installer.legacy_bin_dir", return_value=legacy):
            self.assertEqual(service.find_binary(), (shared / "bin" / executable).resolve())
            (shared / "bin" / executable).unlink()
            self.assertEqual(service.find_binary(), (legacy / executable).resolve())

    async def test_unexpected_listener_never_receives_password(self):
        with patch.object(self.service, "find_binary", return_value=Path(__file__)), \
                patch.object(self.service, "_spawn_server", return_value=self.process), \
                patch.object(PocketBaseClient, "request", return_value={"instance": "another"}) as request, \
                patch.object(PocketBaseClient, "authenticate") as login:
            with self.assertRaisesRegex(PocketBaseError, "Unexpected server"):
                await self.service.start()
        request.assert_awaited_once()
        self.assertFalse(request.await_args_list[0].kwargs["authenticated"])
        login.assert_not_awaited()
        self.process.terminate.assert_called_once()
        self.process.wait.assert_called_once()
        self.assertIsNone(self.service.process)

    async def test_readiness_wait_has_a_deadline_even_if_a_request_stalls(self):
        self.service.process = self.process
        client = PocketBaseClient("http://127.0.0.1")

        async def stall(*args, **kwargs):
            await asyncio.Event().wait()

        with patch("src.database.service._STARTUP_TIMEOUT", .04), \
                patch.object(client, "request", side_effect=stall):
            with self.assertRaisesRegex(PocketBaseError, "timed out"):
                await asyncio.wait_for(self.service._wait_until_healthy(client, "instance"), 2)

    async def test_repeated_cancellation_during_spawn_reaps_the_child(self):
        entered, release = threading.Event(), threading.Event()

        def launch(*args):
            entered.set()
            release.wait(3)
            return self.process

        with patch.object(self.service, "find_binary", return_value=Path(__file__)), \
                patch.object(self.service, "_spawn_server", side_effect=launch):
            task = asyncio.create_task(self.service.start())
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertIsNone(self.service.process)
        self.process.terminate.assert_called_once()
        self.process.wait.assert_called_once()

    async def test_cancelled_stop_waits_for_kill_and_reap(self):
        entered, release = threading.Event(), threading.Event()
        self.service.process = self.process

        def wait(timeout):
            if not entered.is_set():
                entered.set()
                release.wait(3)
                raise subprocess.TimeoutExpired("pocketbase", timeout)

        self.process.wait.side_effect = wait
        task = asyncio.create_task(self.service.stop())
        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
        task.cancel()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.process.kill.assert_called_once()
        self.assertEqual(self.process.wait.call_count, 2)
        self.assertIsNone(self.service.process)

    async def test_native_startup_cancellation_stops_only_the_owned_runtime(self):
        service = AndroidPocketBaseService(self.root)
        entered, release = threading.Event(), threading.Event()
        calls = []

        def native(name, *args):
            calls.append(name)
            if name == "PFStart":
                entered.set()
                release.wait(3)
                return {"endpoint": "http://127.0.0.1:8000"}
            return {}

        with patch.object(service, "_call", side_effect=native):
            task = asyncio.create_task(service.start())
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await service.stop()
        self.assertEqual(calls, ["PFStart", "PFStop"])
        self.assertFalse(service.is_running)
