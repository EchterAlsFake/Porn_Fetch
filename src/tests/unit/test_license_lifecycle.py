"""Cross-frontend licensing regressions using temporary storage and synthetic replies."""
import asyncio
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

from curl_cffi.requests import AsyncSession

from src.licensing import LicenseClient, LicenseError, LicenseService
from src.licensing.client import MAX_LICENSE_BYTES, LicenseTooLarge
from src.licensing.config import LICENSE_ORIGIN, account_endpoint, load_production_config
from src.licensing.state import LicenseStateError
from src.licensing.transport import guest_transport
from src.tests.license_fixtures import ACCOUNT, LICENSE, MACHINE, NOW, POLICY, PRODUCT, PUBLIC, permit, signed_key
from src.tests.unit.test_license_client import FakeBaseCore, FakeResponse


class LicenseLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core = FakeBaseCore()
        self.client = LicenseClient(
            self.root, core=self.core, account_id=ACCOUNT, product_id=PRODUCT, policy_id=POLICY,
            public_key=PUBLIC, clock=lambda: self.core.now, monotonic=lambda: self.core.now,
        )
        self.service = LicenseService(self.client)
        self.addAsyncCleanup(self.service.close)

    async def test_manual_refresh_failure_retries_before_daily_renewal(self):
        active = await self.service.import_license(signed_key())
        self.core.online = False
        offline = await self.service.check(force=True)
        self.assertEqual(offline.state, "offline_grace")
        self.assertEqual(offline.next_check_at, NOW + 60)
        self.assertEqual(offline.expires_at, active.expires_at)
        self.core.online = True
        self.core.now += 60
        self.assertEqual((await self.service.check()).state, "valid")

    async def test_short_signed_permit_bounds_refresh_and_cannot_reopen_after_expiry(self):
        self.core.certificate_transform = lambda _: permit(self.core.fingerprint, ttl=600)
        active = await self.service.import_license(signed_key())
        self.assertEqual(active.next_check_at, NOW + 600)
        self.core.now += 600
        self.assertEqual(self.service.status.state, "expired_grace")
        self.core.now -= 1
        self.assertFalse(self.service.status.allowed)

    async def test_checkout_must_match_the_machine_returned_by_lookup(self):
        await self.service.import_license(signed_key())
        self.core.machines[self.core.fingerprint] = PRODUCT
        # The fixture issuer still returns a valid signed checkout for the old machine.
        status = await self.service.check(force=True)
        self.assertEqual(status.state, "invalid_signature")
        self.assertFalse(status.allowed)

    async def test_unconfirmed_absence_retains_pending_release_until_retry(self):
        await self.service.import_license(signed_key())
        for body in (None, {}, {"errors": [{"code": "NOT_FOUND", "status": "403"}]},
                     {"errors": [{"title": "Not Found", "status": "404", "code": "LICENSE_NOT_FOUND"}]}):
            with self.subTest(body=body):
                self.core.override = FakeResponse(404, body)
                pending = await self.service.deactivate()
                self.assertEqual(pending.state, "deactivation_pending")
                self.assertFalse(pending.allowed)
                self.assertTrue(self.core.machines)
        self.core.override = None
        self.assertEqual((await self.service.check(force=True)).state, "deactivated")
        self.assertFalse(self.core.machines)

    async def test_accepted_delete_is_not_a_confirmed_release(self):
        await self.service.import_license(signed_key())
        request = self.core.request

        async def unconfirmed_delete(url, **kwargs):
            if kwargs["method"] == "DELETE":
                return FakeResponse(202, {})
            return await request(url, **kwargs)

        with patch.object(self.core, "request", unconfirmed_delete):
            self.assertEqual((await self.service.deactivate()).state, "deactivation_pending")
        self.assertTrue(self.core.machines)
        self.assertEqual((await self.service.check(force=True)).state, "deactivated")

    async def test_matching_fingerprint_on_unrelated_license_is_never_deleted(self):
        await self.service.import_license(signed_key())
        self.core.override = FakeResponse(200, {"data": {
            "id": MACHINE, "type": "machines", "attributes": {"fingerprint": self.core.fingerprint},
            "relationships": {"license": {"data": {"type": "licenses", "id": PRODUCT}}},
        }})
        self.assertEqual((await self.service.deactivate()).state, "deactivation_failed")
        self.assertFalse(any(r["method"] == "DELETE" for r in self.core.requests))

    async def test_release_cannot_validate_another_frontends_replacement(self):
        await self.service.import_license(signed_key())
        self.core.requests.clear()
        check = self.client._check

        async def switch_before_check(**kwargs):
            async with self.client._state() as state:
                state.pop("pending_deactivation")
                state["active"] = PRODUCT
                state["licenses"][PRODUCT] = dict(key=signed_key(PRODUCT), first_import=NOW, activated=False)
            return await check(**kwargs)

        with patch.object(self.client, "_check", switch_before_check):
            self.assertEqual((await self.service.deactivate()).state, "deactivation_failed")
        self.assertFalse(self.core.requests)

    async def test_simultaneous_release_completed_by_other_frontend_stays_deactivated(self):
        await self.service.import_license(signed_key())
        self.core.requests.clear()
        check = self.client._check

        async def finish_before_check(**kwargs):
            self.assertEqual((await check(force=True, guest=False)).state, "deactivated")
            return await check(**kwargs)

        with patch.object(self.client, "_check", finish_before_check):
            self.assertEqual((await self.service.deactivate()).state, "deactivated")
        self.assertEqual([r["method"] for r in self.core.requests], ["GET", "DELETE"])

    async def test_cancelled_release_disables_cached_access_and_retries(self):
        await self.service.import_license(signed_key())
        started = asyncio.Event()
        request = self.core.request

        async def pause_delete(url, **kwargs):
            if kwargs["method"] == "DELETE":
                started.set()
                await asyncio.Future()
            return await request(url, **kwargs)

        with patch.object(self.core, "request", pause_delete):
            task = asyncio.create_task(self.service.deactivate())
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(self.service.status.allowed)
        self.assertEqual((await self.service.check()).state, "deactivated")

    async def test_bad_cache_is_preserved_and_clears_previous_access_on_import(self):
        await self.service.import_license(signed_key())
        async with self.client._state() as state:
            state["licenses"][LICENSE]["failure"] = []
        before = self.client.path.read_bytes()
        with self.assertRaises(LicenseStateError):
            await self.service.import_license(signed_key())
        self.assertEqual(self.service.status.state, "local_state_invalid")
        self.assertEqual(self.client.path.read_bytes(), before)

    async def test_oversized_paste_and_file_leave_current_license_alone(self):
        active = await self.service.import_license(signed_key())
        blob = " " * MAX_LICENSE_BYTES + signed_key()
        path = self.root / "large.license"
        path.write_text(blob)
        with self.assertRaises(LicenseTooLarge):
            await self.service.import_license(blob)
        with self.assertRaises(LicenseTooLarge):
            await self.service.import_file(path)
        self.assertEqual(self.service.status, active)

    async def test_cancel_while_sqlite_is_busy_joins_worker_and_releases_locks(self):
        await self.service.import_license(signed_key())
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        threads = []
        connect = sqlite3.connect

        def observe_connect(*args, **kwargs):
            threads.append(threading.get_ident())
            loop.call_soon_threadsafe(started.set)
            return connect(*args, **kwargs)

        with closing(connect(self.client.path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            with patch("src.licensing.state.sqlite3.connect", observe_connect):
                task = asyncio.create_task(self.service.check())
                await asyncio.wait_for(started.wait(), 2)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertNotIn(threading.get_ident(), threads)
        self.assertTrue((await asyncio.wait_for(self.service.check(), 2)).allowed)

    async def test_concurrent_close_joins_one_shutdown(self):
        await self.service.import_license(signed_key())
        with patch.object(self.client, "close", new_callable=AsyncMock) as close:
            await asyncio.gather(self.service.close(), self.service.close())
            close.assert_awaited_once()
        self.assertFalse(self.service.status.allowed)
        with self.assertRaises(LicenseError):
            await self.service.check()


class LicensingConfigurationTests(unittest.IsolatedAsyncioTestCase):
    def test_file_and_resource_use_the_same_public_configuration(self):
        config = load_production_config()
        self.assertEqual(config, load_production_config(json.dumps(config).encode()))
        for change in ({"base_url": "https://other.invalid"}, {"policy_id": "bad"},
                       {"public_key": "00"}, {"unexpected": "field"}):
            with self.subTest(change=change), self.assertRaises(LicenseError):
                load_production_config(json.dumps(config | change).encode())
        for origin in ("http://example.org", "https://user@example.org", LICENSE_ORIGIN + "/other",
                       LICENSE_ORIGIN + "?query", LICENSE_ORIGIN + "#fragment"):
            with self.subTest(origin=origin), self.assertRaises(LicenseError):
                account_endpoint(origin, ACCOUNT)

    async def test_guest_route_accepts_only_verification_steps(self):
        base = account_endpoint(LICENSE_ORIGIN, ACCOUNT)
        args = dict(headers={}, json_data={}, timeout=(5, 20), allow_redirects=False, retry_non_idempotent=False)
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            async with guest_transport() as core:
                for method, path in (("DELETE", f"machines/{MACHINE}"), ("GET", "licenses"),
                                     ("POST", "machines/other"), ("GET", f"machines/{MACHINE}?x")):
                    with self.subTest(method=method, path=path), self.assertRaises(LicenseError):
                        await core.request(base + path, method=method, **args)
                send.assert_not_awaited()
                for method, path in (("POST", "licenses/actions/validate-key"), ("POST", "machines"),
                                     ("GET", f"machines/{MACHINE}"), ("POST", f"machines/{MACHINE}/actions/check-out")):
                    await core.request(base + path, method=method, **args)
                self.assertEqual(send.await_count, 4)
