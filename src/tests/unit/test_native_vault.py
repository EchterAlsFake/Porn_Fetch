"""Simulate the device interfaces with synthetic bytes and no account data."""
import ctypes
import io
import os
import socket
import struct
import unittest
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from src.shared.session_vault import encode, mobile, windows


class NativeVaultTests(unittest.TestCase):
    def test_android_checks_the_operation_specific_reply(self):
        sock = MagicMock()
        sock.getsockopt.return_value = struct.pack("3i", 10, 123, 123)
        with (patch.dict(os.environ, ANDROID_PRIVATE="/fixture"),
              patch.object(mobile.Path, "read_text", return_value="endpoint"),
              patch.object(socket, "SO_PEERCRED", 17, create=True),
              patch.object(socket, "AF_UNIX", 1, create=True),
              patch.object(os, "getuid", return_value=123, create=True),
              patch.object(socket, "socket", return_value=nullcontext(sock))):
            for op, data, reply in (("enroll", bytes(32), bytes(60)), ("unlock", bytes(60), bytes(32)),
                                    ("forget", b"", b"\1"), ("available", b"", b"\1")):
                sock.makefile.return_value = io.BytesIO(struct.pack("!I", len(reply)) + reply)
                self.assertEqual(mobile.android_key(op, "fixture", data), reply)
                for bad in (b"", struct.pack("!I", 1) + b"\2", struct.pack("!I", 32) + bytes(31)):
                    sock.makefile.return_value = io.BytesIO(bad)
                    with self.assertRaises(ValueError):
                        mobile.android_key(op, "fixture", data)

    def test_invalid_key_lengths_never_prompt(self):
        with (patch.object(mobile.ctypes, "CDLL") as native, patch.object(windows, "handles") as handles):
            with self.assertRaises(ValueError):
                mobile.ios_key("enroll", "fixture", bytes(31))
            with self.assertRaises(ValueError):
                mobile.android_key("unlock", "fixture", bytes(59))
            with self.assertRaises(ValueError):
                windows.protect("12345678", {"wrapped": encode(bytes(513))})
            native.assert_not_called()
            handles.assert_not_called()

    def test_windows_output_and_pin_buffers_are_erased(self):
        buffers = []

        def native(name, types, *args):
            if name == "SetProperty":
                buffers.append(args[2])
            if name == "Decrypt":
                buffers.append(args[4])
                args[4][:32] = b"x" * 32
                args[6]._obj.value = 32

        with (patch.object(windows, "handles", return_value=nullcontext(ctypes.c_void_p(1))),
              patch.object(windows, "call", side_effect=native)):
            secret, _ = windows.protect("12345678", {"wrapped": encode(bytes(256))})
        self.assertEqual(secret, b"x" * 32)
        self.assertEqual(len(buffers), 2)
        for buffer in buffers:
            self.assertEqual(ctypes.string_at(buffer, ctypes.sizeof(buffer)), bytes(ctypes.sizeof(buffer)))

    def test_windows_deletion_uses_default_flags_and_releases_handle_once(self):
        for rollback in (False, True):
            key = ctypes.c_void_p(1)
            deleted = []

            def native(name, types, *args):
                if name == "Encrypt":
                    raise OSError("enrollment failed")
                if name == "DeleteKey":
                    deleted.append((args[0].value, args[1]))

            with (self.subTest(rollback=rollback),
                  patch.object(windows, "handles", return_value=nullcontext(key)),
                  patch.object(windows, "call", side_effect=native)):
                if rollback:
                    with self.assertRaisesRegex(OSError, "enrollment failed"):
                        windows.protect("12345678", None)
                else:
                    windows.forget({"name": "a" * 32})
                self.assertEqual(deleted, [(1, 0)])
                self.assertIsNone(key.value)

    def test_windows_frees_provider_even_when_key_cleanup_fails(self):
        released = []

        def native(name, types, *args):
            if name == "OpenStorageProvider":
                args[0]._obj.value = 1
            elif name == "OpenKey":
                args[1]._obj.value = 2
            elif name == "FreeObject":
                released.append(args[0].value)
                if args[0].value == 2:
                    raise OSError("key cleanup failure")

        with patch.object(windows, "call", side_effect=native), self.assertRaises(OSError):
            with windows.handles({"name": "a" * 32}):
                pass
        self.assertEqual(released, [2, 1])
