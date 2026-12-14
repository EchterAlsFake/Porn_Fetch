"""Exercise the embedded client's actual socket protocol without contacting a relay."""

import os
import socket
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from src.shared.tor_runtime import IOSTorRuntime, TorBinaryMissing, TorLaunchError, TorUnavailable

OK = b"250 OK\r\n"
OFF = b"SETCONF DisableNetwork=1 SocksPort=0\r\n"
ON = b"SETCONF DisableNetwork=0 SocksPort=127.0.0.1:auto ClientUseIPv4=1 ClientUseIPv6=1\r\n"
INFO = b"GETINFO status/bootstrap-phase net/listeners/socks status/circuit-established\r\n"


def status(endpoint='"127.0.0.1:9181"', progress=100, circuit=1):
    return (f"250-status/bootstrap-phase=NOTICE BOOTSTRAP PROGRESS={progress} TAG=test\r\n"
            f"250-net/listeners/socks={endpoint}\r\n"
            f"250-status/circuit-established={circuit}\r\n250 OK\r\n").encode()


class EmbeddedTorTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "tor client"
        self.tor = IOSTorRuntime(directory=folder, bootstrap_timeout=2)
        self.client, self.server = socket.socketpair()
        self.addCleanup(self.client.close)
        self.addCleanup(self.server.close)
        self.server.settimeout(2)
        self.reader = self.enterContext(self.server.makefile("rb"))
        self.native = Mock()
        self.native.start.side_effect = lambda _: self.client.detach()
        self.enterContext(patch.dict(sys.modules, {"_ios_tor": self.native}))
        self.route = self.enterContext(patch("src.shared.media_routing.has_ip_route", return_value=True))
        self.launch = self.enterContext(patch("src.shared.tor_runtime.subprocess.Popen"))
        self.addCleanup(self.launch.assert_not_called)
        self.addCleanup(self.close_control)

    def close_control(self):
        if self.tor._channel is not None:
            self.tor._channel.close()

    def commands(self, *expected):
        for command in expected:
            self.assertEqual(self.reader.readline(), command)

    @unittest.skipIf(os.name == "nt", "Windows socket handles need a different native interface")
    def test_one_worker_across_stop_and_restart(self):
        self.server.sendall(OK + status() + status() + OK + OK + OK + status('"127.0.0.1:9182"') + OK)
        self.assertEqual(self.tor.ensure_ready(), "socks5h://127.0.0.1:9181")
        self.assertEqual(self.tor.ensure_ready(), self.tor.proxy)
        self.tor.stop()
        self.assertIsNone(self.tor.proxy)
        self.commands(ON, INFO, INFO, OFF)
        self.route.side_effect = [False, True]
        self.assertEqual(self.tor.ensure_ready(), "socks5h://127.0.0.1:9182")
        self.tor.stop()
        self.commands(OFF, ON.replace(b"IPv4=1", b"IPv4=0"), INFO, OFF)
        self.native.start.assert_called_once_with(str(self.tor.directory))
        self.assertEqual(self.tor.directory.stat().st_mode & 0o777, 0o700)

    def test_missing_framework_and_second_launch_fail_closed(self):
        with patch.dict(sys.modules, {"_ios_tor": None}), self.assertRaises(TorBinaryMissing):
            self.tor.ensure_ready()
        self.assertEqual(self.tor.state, "missing")
        self.native.start.side_effect = RuntimeError("already started")
        with self.assertRaises(TorLaunchError):
            self.tor.ensure_ready()
        self.assertIsNone(self.tor.proxy)

    def test_unready_circuit_or_wrong_endpoint_is_never_returned(self):
        for reply in (status(circuit=0), status(progress=99), status('"0.0.0.0:9181"'),
                      status('"127.0.0.1:9181" "[::1]:9181"'), status('"127.0.0.1:65536"')):
            with self.subTest(reply=reply):
                first = self.tor._channel is None
                self.server.sendall((b"" if first else OK) + OK + reply + OK)
                with patch("src.shared.tor_runtime.time.monotonic", side_effect=[0, 0, 3]), \
                        patch.object(self.tor._stopped, "wait"), self.assertRaises(TorUnavailable):
                    self.tor.ensure_ready()
                if not first:
                    self.commands(OFF)
                self.commands(ON, INFO, OFF)
                self.assertIsNone(self.tor.proxy)
                self.assertEqual(self.tor.state, "error")

    def test_missing_control_channel_invalidates_cached_listener(self):
        self.server.sendall(OK + status())
        self.assertEqual(self.tor.ensure_ready(), "socks5h://127.0.0.1:9181")
        self.tor._channel.close()
        self.tor._channel = None
        with self.assertRaises(TorUnavailable):
            self.tor.ensure_ready()
        self.assertIsNone(self.tor.proxy)
        self.assertEqual(self.tor.state, "error")
        self.native.start.assert_called_once()

    def test_invalid_reply_closes_owning_control_socket(self):
        self.server.sendall(OK + b"552 unknown key\r\n")
        with self.assertRaises(TorUnavailable):
            self.tor.ensure_ready()
        self.commands(ON, INFO, b"")
        self.assertIsNone(self.tor._channel)
        self.assertIsNone(self.tor.proxy)

    def test_network_change_during_bootstrap_discards_late_success(self):
        retired = threading.Event()
        previous = self.tor._stopped
        self.tor.progress = lambda state, percent: retired.set() if state == "stopped" else None
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.tor.ensure_ready)
            self.commands(ON)
            self.server.sendall(OK)
            self.commands(INFO)
            self.tor.network_changed()
            self.assertTrue(previous.is_set())
            self.server.sendall(status() + OK)
            with self.assertRaises(TorUnavailable):
                future.result(timeout=3)
            self.commands(OFF)
        self.assertTrue(retired.is_set())
        self.assertIsNone(self.tor.proxy)
