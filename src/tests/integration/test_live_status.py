"""Offline checks for desktop activity counters, routing and privacy."""
import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PORN_FETCH_TEST_ENV", "1")

from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QSignalSpy

from src.backend.live_status import LiveStatus, media_route
from src.shared.network_policy import FAIL_CLOSED_PROXY
from src.shared.route_guard import RouteGuard
from src.shared.transfer_activity import Activity, measured_request, observe
from src.tests.support.backend import make_account_backend

_app = QGuiApplication.instance() or QGuiApplication([])


class LiveStatusTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.backend = make_account_backend(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = SimpleNamespace(service_transport="direct", proxy=None)
        self.status = LiveStatus(self.backend, self.config)
        self.backend.live_status = self.status

    async def test_requests_are_scoped_and_do_not_leak_account_data(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def request():
            started.set()
            await release.wait()
            return SimpleNamespace(download_size=100)

        async def login():
            await measured_request(request)
            self.backend._account_states["pornhub"] = {"phase": "connected", "identity": "private"}

        counts = Activity()
        with observe(counts):
            task = asyncio.create_task(login())
        self.status.watch_login(task, "pornhub", "authenticating", counts)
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

    async def test_overlapping_operations_count_all_requests_and_delay_failure_until_idle(self):
        release = asyncio.Event()
        failed = asyncio.Event()

        async def verify(key, event):
            await measured_request(AsyncMock(return_value=SimpleNamespace(download_size=1)))
            await event.wait()
            self.backend._account_states[key] = {"phase": "connected" if key == "pornhub" else "expired"}

        self.backend._begin_account_operation("pornhub", "checking", lambda *_: verify("pornhub", release))
        first = self.backend._login_task
        self.backend._begin_account_operation("beeg", "checking", lambda *_: verify("beeg", failed))
        second = self.backend._login_task
        await asyncio.sleep(0)
        self.status.refresh()
        self.assertEqual(self.status.snapshot["started"], 2)
        self.assertEqual(self.status.snapshot["finished"], 2)
        self.assertNotIn("beeg", str(self.status.snapshot))
        failed.set()
        await second
        self.assertFalse(self.status._clear.isActive())
        self.assertEqual(self.status.snapshot["phase"], "checking")
        self.assertEqual(self.status.snapshot["started"], 1)
        self.assertEqual(self.status._clear.interval(), 6000)
        self.status._clear.setInterval(10)
        release.set()
        await first
        self.assertEqual(self.status.snapshot["connected"], 1)
        self.assertEqual(self.status.snapshot["phase"], "failed")
        self.assertFalse(self.status._timer.isActive())
        self.assertTrue(self.status._clear.isActive())
        self.assertTrue(QSignalSpy(self.status.changed).wait(500))
        self.assertEqual(self.status.snapshot["phase"], "")

    async def test_retry_clears_its_own_failure_and_cancellation_does_not_create_one(self):
        self.backend._account_states["beeg"] = {"phase": "connected", "error": "rejected"}
        first = asyncio.create_task(asyncio.sleep(0))
        self.status.watch_login(first, "beeg", "authenticating", Activity())
        await first
        self.assertEqual(self.status.snapshot["phase"], "failed")
        self.assertTrue(self.status._clear.isActive())
        self.backend._account_states["beeg"] = {"phase": "connected"}
        retry = asyncio.create_task(asyncio.sleep(0))
        self.status.watch_login(retry, "beeg", "authenticating", Activity())
        self.assertFalse(self.status._clear.isActive())
        await retry
        self.assertEqual(self.status.snapshot["phase"], "")
        self.assertFalse(self.status._clear.isActive())
        cancelled = asyncio.create_task(asyncio.sleep(5))
        self.status.watch_login(cancelled, "beeg", "checking", Activity())
        cancelled.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await cancelled
        self.assertEqual(self.status.snapshot["phase"], "")
        self.assertFalse(self.status._timer.isActive())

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
            self.assertFalse(self.status._timer.isActive())

    def test_activity_ticks_neither_recheck_routes_nor_emit_unchanged_snapshots(self):
        changes = QSignalSpy(self.status.changed)
        with patch("src.backend.live_status.media_route", wraps=media_route) as route:
            with self.status.download():
                self.status.refresh()
                self.backend.accountStateChanged.emit()
            route.assert_not_called()
            self.assertEqual(changes.count(), 0)
            self.config.interface = "0.0.0.0"
            self.status.refresh_route()
            route.assert_called_once_with(self.config)
            self.assertEqual(changes.count(), 1)
            self.assertEqual(self.status.snapshot["media"], "unavailable")

    async def test_failed_client_refresh_revokes_displayed_route_until_recovery(self):
        from src.backend import clients

        clients.refresh_clients(new_identity=True)
        self.addAsyncCleanup(clients.close_all_clients)
        status = LiveStatus(self.backend, clients.config)
        clients.app_settings.mediaRouteChanged.connect(status.refresh_route)
        self.addCleanup(clients.app_settings.mediaRouteChanged.disconnect, status.refresh_route)
        before = status.snapshot["media"]
        self.assertNotEqual(before, "unavailable")
        with patch.object(clients.core, "initialize_session", side_effect=RuntimeError("fixture")):
            with self.assertRaisesRegex(RuntimeError, "fixture"):
                clients.refresh_clients(new_identity=True)
        self.assertEqual(status.snapshot["media"], "unavailable")
        clients.refresh_clients()
        self.assertEqual(status.snapshot["media"], before)

    async def test_keeping_same_route_after_network_choice_updates_idle_status(self):
        from src.backend import clients

        self.addAsyncCleanup(clients.close_all_clients)
        with patch.object(clients.app_settings, "_network_choice_pending", True):
            clients.refresh_clients(new_identity=True)
            status = LiveStatus(self.backend, clients.config)
            self.assertEqual(status.snapshot["media"], "unavailable")
        clients.app_settings.mediaRouteChanged.connect(status.refresh_route)
        self.addCleanup(clients.app_settings.mediaRouteChanged.disconnect, status.refresh_route)
        clients.refresh_clients()
        self.assertNotEqual(status.snapshot["media"], "unavailable")
        self.assertFalse(status._timer.isActive())

    def test_applied_media_route_and_conflicting_preferences(self):
        self.assertEqual(media_route(self.config), "default")
        self.config.require_protected_connection = True
        self.assertEqual(media_route(self.config), "unavailable")
        self.config.require_protected_connection = False
        self.config.service_transport = "tor"
        self.config.proxy = "https://example.invalid"
        self.assertEqual(media_route(self.config), "proxy")
        self.config.require_ech = True
        self.assertEqual(media_route(self.config), "unavailable")
        self.config.proxy = None
        self.assertEqual(media_route(self.config), "unavailable")
        self.config.dns_over_https = "http://example.invalid"
        self.assertEqual(media_route(self.config), "unavailable")
        self.config.dns_over_https = "https://1.1.1.1/dns-query"
        self.assertEqual(media_route(self.config), "ech_required")
        self.config.service_transport = "tor_all"
        self.config.proxy = FAIL_CLOSED_PROXY
        self.assertEqual(media_route(self.config), "tor")
        self.config.network_choice_pending = True
        self.assertEqual(media_route(self.config), "unavailable")
        self.config.network_choice_pending = False
        self.config.route_guard = RouteGuard()
        self.config.route_guard.revoke()
        self.assertEqual(media_route(self.config), "unavailable")
