"""Android platform discovery and PocketBase native interface checks."""
import asyncio
import ctypes
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.database.android import AndroidPocketBaseService, native_library
from src.database.client import PocketBaseClient
from src.database.errors import PocketBaseError
from src.database.installer import install_pocketbase
from src.database.tracker import PocketBaseTracker
from src.shared.android_platform import platform_info
from src.shared.tor_runtime import TorUnavailable, bundled_binary


class AndroidLibraryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"ANDROID_PRIVATE": str(self.root), "ANDROID_ARGUMENT": "app"}))
        os.environ.pop("PORNFETCH_ANDROID_NATIVE_LIB_DIR", None)
        os.environ.pop("PORNFETCH_TOR_BINARY", None)
        self.info = self.root / "pornfetch-platform.json"
        self.lib = self.root / "libraries"
        self.lib.mkdir()
        self.binary = self.lib / "libpornfetch_pocketbase.so"
        self.binary.touch()
        self.metadata = {"package": "to.pornfetch.app", "abi": "arm64-v8a", "nativeLibraryDir": str(self.lib)}
        self.info.write_text(json.dumps(self.metadata))

    def test_platform_metadata_is_shared_with_updates_and_tor(self):
        os.environ["PORNFETCH_TOR_BINARY"] = str(self.root / "host-tor")
        with patch("src.shared.android_platform.os.access", return_value=False):
            self.assertEqual(native_library(), self.binary)
            self.assertEqual(bundled_binary(), self.lib / "libTor.so")
            self.assertEqual(platform_info(), self.metadata)
            self.info.unlink()
            os.environ["PORNFETCH_ANDROID_NATIVE_LIB_DIR"] = str(self.lib)
            self.assertEqual(native_library(), self.binary)

    def test_untrusted_or_invalid_locations_are_rejected(self):
        for data in ([], dict(self.metadata, abi=[]), dict(self.metadata, package="other"),
                     dict(self.metadata, nativeLibraryDir="relative"), dict(self.metadata, nativeLibraryDir=None)):
            self.info.write_text(json.dumps(data))
            with self.subTest(data=data), patch("src.shared.android_platform.os.access", return_value=False):
                with self.assertRaises(PocketBaseError):
                    native_library()
                with self.assertRaises(TorUnavailable):
                    bundled_binary()
        os.environ["PORNFETCH_ANDROID_NATIVE_LIB_DIR"] = str(self.lib)
        with patch("src.shared.android_platform.os.access", return_value=True), self.assertRaises(PocketBaseError):
            native_library()

    def test_device_never_installs_a_desktop_executable(self):
        with patch("shutil.which") as search, patch("curl_cffi.requests.Session") as connect:
            with self.assertRaisesRegex(PocketBaseError, "embedded"):
                install_pocketbase(target_dir=self.root)
        search.assert_not_called()
        connect.assert_not_called()

    def test_device_ignores_host_library_override_and_does_not_launch_history(self):
        tracker = PocketBaseTracker(self.root, enabled=True)
        self.assertFalse(tracker.enabled)
        self.assertIsNone(tracker._service)
        service = AndroidPocketBaseService(self.root, library_path=self.binary)
        with patch("src.shared.android_platform.os.access", return_value=True), \
                patch("src.database.android.ctypes.CDLL") as load, self.assertRaises(PocketBaseError):
            service._load()
        load.assert_not_called()


class AndroidRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "host.so"
        self.library.touch()
        self.service = AndroidPocketBaseService(self.root, library_path=self.library)
        self.enterContext(patch.dict("src.database.android._libraries", clear=True))

    async def test_aliased_library_paths_are_loaded_once(self):
        other = AndroidPocketBaseService(self.root, library_path=self.root / "sub/../host.so")
        (self.root / "sub").mkdir()
        with patch("src.database.android.ctypes.CDLL") as load:
            await asyncio.gather(asyncio.to_thread(self.service._load), asyncio.to_thread(other._load))
        load.assert_called_once()
        self.assertIs(self.service._native, other._native)

    async def test_incomplete_native_interface_is_not_cached(self):
        with patch("src.database.android.ctypes.CDLL", side_effect=[object(), MagicMock()]) as load:
            with self.assertRaisesRegex(PocketBaseError, "load"):
                self.service._load()
            self.service._load()
        self.assertEqual(load.call_count, 2)

    async def test_native_buffers_are_released_even_on_invalid_results(self):
        native = self.service._native = MagicMock()
        for data in (b"\xff", b"[]", b"null", b'{"error":"private path"}'):
            pointer = ctypes.create_string_buffer(data)
            native.PFStart.return_value = pointer
            native.PFFree.reset_mock()
            with self.subTest(data=data), self.assertRaises(PocketBaseError) as raised:
                self.service._call("PFStart")
            self.assertNotIn("private", str(raised.exception))
            native.PFFree.assert_called_once_with(pointer)
        native.PFStart.return_value = None
        native.PFFree.reset_mock()
        with self.assertRaises(PocketBaseError):
            self.service._call("PFStart")
        native.PFFree.assert_not_called()

    async def test_invalid_start_endpoint_stops_native_runtime_before_login(self):
        for value in (None, 42, "http://example.test:123", "http://127.0.0.1", "http://127.0.0.1:80000"):
            with self.subTest(endpoint=value), patch.object(PocketBaseClient, "authenticate") as login, \
                    patch.object(self.service, "_call", side_effect=[{"endpoint": value}, {}]) as call:
                with self.assertRaises(PocketBaseError):
                    await self.service.start()
                self.assertEqual([entry.args[0] for entry in call.call_args_list], ["PFStart", "PFStop"])
                self.assertFalse(self.service.is_running)
                login.assert_not_called()
