"""Offline checks for desktop activity counters, routing and privacy."""
import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication

from src.backend.live_status import LiveStatus, media_route
from src.shared.transfer_activity import Activity, measured_request, observe

_app = QGuiApplication.instance() or QGuiApplication([])


class BackendStub(QObject):
    accountStateChanged = Signal()


class LiveStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.backend = BackendStub()
        self.backend._account_states = {}
        self.config = SimpleNamespace(service_transport="direct", proxy=None)
        self.status = LiveStatus(self.backend, self.config, None)

    async def test_requests_are_scoped_and_do_not_leak_account_data(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def request():
            started.set()
            await release.wait()
            return SimpleNamespace(download_size=100)

        async def login():
            await measured_request(request)
            self.backend._account_states["example"] = {"phase": "connected", "identity": "private"}

        counts = Activity()
        with observe(counts):
            task = asyncio.create_task(login())
        self.status.watch_login(task, "example", "authenticating", counts)
        await started.wait()
        self.status.refresh()
        self.assertEqual(self.status.snapshot["started"], 1)
        self.assertEqual(self.status.snapshot["finished"], 0)
        await measured_request(AsyncMock(return_value=SimpleNamespace(download_size=382)))
        release.set()
        await task
        self.assertEqual(counts, Activity(started=1, finished=1, received=100))
        self.assertEqual(self.status.snapshot["connected"], 1)
        self.assertNotIn("private", str(self.status.snapshot))
        self.backend._account_states.clear()
        self.backend.accountStateChanged.emit()
        self.assertFalse(self.status.snapshot["connected"])
        self.assertFalse(self.status.snapshot["phase"])

    async def test_concurrent_download_speed_is_total_bytes_per_elapsed_second(self):
        with patch("src.backend.live_status.time") as clock:
            clock.monotonic.return_value = 10
            with self.status.download():
                await measured_request(AsyncMock(return_value=SimpleNamespace(download_size=1024)))
                with self.status.download():
                    await measured_request(AsyncMock(return_value=SimpleNamespace(download_size=3072)))
                    clock.monotonic.return_value = 12
                    self.status.refresh()
                    self.assertEqual(self.status.snapshot["speed"], 2048)
                self.assertEqual(self.status.snapshot["speed"], 2048)
            self.assertEqual(self.status.snapshot["speed"], 0)

    def test_applied_media_route_and_local_proxy_failure(self):
        proxy = "http://example.invalid"
        sni = SimpleNamespace(active_url=None, is_running=False, settings=SimpleNamespace(proxy=""))
        self.assertEqual(media_route(self.config, sni), "default")
        self.config.service_transport = "tor"
        self.config.proxy = proxy
        self.assertEqual(media_route(self.config, sni), "proxy")
        sni.active_url = proxy
        self.assertEqual(media_route(self.config, sni), "unavailable")
        sni.is_running = True
        self.assertEqual(media_route(self.config, sni), "sni")
        sni.settings.proxy = "http://upstream.invalid"
        self.assertEqual(media_route(self.config, sni), "combined")
        self.config.service_transport = "tor_all"
        self.assertEqual(media_route(self.config, sni), "tor")
