"""One-time guest checks use synthetic signed credentials and no external network."""
import asyncio
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

from curl_cffi import CurlOpt
from curl_cffi.requests import AsyncSession

from src.licensing.client import WEEK, LicenseClient, LicenseError, LicenseStatus
from src.licensing.crypto import EMERGENCY_URL
from src.licensing.service import LicenseService
from src.licensing.transport import guest_transport
from src.tests.license_fixtures import ACCOUNT, LICENSE, NOW, POLICY, PRODUCT, PUBLIC, signed_key
from src.tests.unit.test_emergency_licensing import SIGNER, EmergencyCore
from src.tests.unit.test_license_client import FakeResponse


class GuestLicenseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.normal = EmergencyCore()
        self.normal.tor_enabled = True
        self.guest = EmergencyCore()
        self.guest.online = True
        self.client = LicenseClient(
            directory.name, core=self.normal, public_key=PUBLIC, account_id=ACCOUNT,
            product_id=PRODUCT, policy_id=POLICY, emergency_public_key=SIGNER.public_key().public_bytes_raw().hex(),
            clock=lambda: self.normal.now, monotonic=lambda: self.normal.now,
        )
        self.addAsyncCleanup(self.client.close)
        self.service = LicenseService(self.client, self.normal)
        self.service.status = await self.client.import_license(signed_key())
        self.assertTrue(self.service.status.can_check_as_guest)
        self.closed = False

        @asynccontextmanager
        async def open_guest():
            try:
                yield self.guest
            finally:
                self.closed = True

        self.open = self.enterContext(patch("src.licensing.transport.guest_transport", side_effect=open_guest))

    async def test_only_opt_in_after_an_outage_renews_and_later_checks_use_normal_route(self):
        self.assertIsNone(await self.service.check_as_guest(consent=False))
        self.open.assert_not_called()
        status = await self.service.check_as_guest(consent=True)
        self.assertEqual(status.state, "valid")
        self.assertEqual(status.expires_at, NOW + WEEK)
        self.assertTrue(self.closed)
        self.assertIs(self.client.core, self.normal)
        self.assertEqual(len(self.guest.machines), 1)
        self.assertIsNone(await self.service.check_as_guest(consent=True))
        self.assertEqual((await self.service.check(force=True)).state, "offline_grace")
        self.open.assert_called_once()
        self.assertEqual(self.normal.emergency_calls, 0)

    async def test_expired_access_needs_fresh_signed_proof(self):
        self.normal.now = self.guest.now = NOW + WEEK
        self.service.status = await self.client.check(force=True)
        self.assertFalse(self.service.status.allowed)
        before = self.service.status
        self.guest.certificate_transform = lambda _: "invalid"
        self.assertIsNone(await self.service.check_as_guest(consent=True))
        self.assertEqual(self.service.status, before)
        self.assertEqual(self.guest.emergency_calls, 0)
        self.guest.online = self.guest.emergency_enabled = False
        self.assertIsNone(await self.service.check_as_guest(consent=True))
        self.assertFalse((await self.client.check()).allowed)
        self.guest.emergency_enabled = True
        status = await self.service.check_as_guest(consent=True)
        self.assertEqual(status.state, "emergency_access")
        self.assertEqual(status.expires_at, self.normal.now + WEEK)
        self.assertFalse(status.can_check_as_guest)
        self.normal.now = status.expires_at
        self.assertFalse(self.service.status.allowed)

    async def test_server_outage_cannot_turn_into_unsigned_initial_grace(self):
        self.normal.online = True
        self.normal.override = FakeResponse(503)
        prior = await self.service.check(force=True)
        self.assertFalse(prior.allowed)
        self.guest.online = self.guest.emergency_enabled = False
        self.assertIsNone(await self.service.check_as_guest(consent=True))
        self.assertEqual(await self.service.check(), prior)

    async def test_guest_denial_blocks_access_and_skips_backup(self):
        self.guest.code = "SUSPENDED"
        result = await self.service.check_as_guest(consent=True)
        self.assertTrue(result.server_rejected)
        self.assertFalse(result.allowed)
        self.assertEqual(self.guest.emergency_calls, 0)
        self.assertFalse((await self.service.check(force=True)).allowed)
        self.assertIsNone(await self.service.check_as_guest(consent=True))
        self.open.assert_called_once()

    async def test_no_request_if_license_was_blocked_while_confirming(self):
        async with self.client._state() as state:
            state["licenses"][LICENSE]["blocked"] = "deactivated"
        self.assertIsNone(await self.service.check_as_guest(consent=True))
        self.assertFalse(self.guest.requests)

    async def test_guest_consent_cannot_retry_another_frontends_pending_release(self):
        self.assertTrue(self.service.status.can_check_as_guest)
        pending = await self.client.deactivate()
        self.assertEqual(pending.state, "deactivation_pending")
        self.assertIsNone(await self.service.check_as_guest(consent=True))
        self.assertFalse(self.guest.requests)

    async def test_cancel_closes_guest_without_exposing_normal_requests(self):
        started = asyncio.Event()

        async def wait(*args, **kwargs):
            started.set()
            await asyncio.Future()

        self.guest.request = wait
        task = asyncio.create_task(self.service.check_as_guest(consent=True))
        await asyncio.wait_for(started.wait(), 2)
        self.assertIs(self.client.core, self.normal)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.closed)
        self.assertEqual((await self.client.check()).state, "initial_offline_grace")

    def test_guest_unavailable_for_non_outage_states(self):
        for state in ("unlicensed", "valid", "revoked", "deactivated", "invalid_signature", "clock_invalid",
                      "malformed_response", "initial_grace_expired", "expired_grace"):
            self.assertFalse(LicenseStatus(state, False).can_check_as_guest)


class GuestTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_direct_https_session_never_uses_environment_proxy_or_custom_dns(self):
        args = dict(method="POST", headers={}, json_data={}, timeout=(5, 20), allow_redirects=False,
                    retry_non_idempotent=False)
        with (patch.dict(os.environ, {"HTTPS_PROXY": "https://proxy.invalid", "CURL_CA_BUNDLE": "/invalid"}),
              patch.object(AsyncSession, "request", new_callable=AsyncMock) as send):
            async with guest_transport() as core:
                session = core._session
                self.assertFalse(session.trust_env)
                self.assertTrue(session.discard_cookies)
                self.assertIsNone(session.interface)
                self.assertIsNone(session.doh_url)
                self.assertIsNone(session.dns)
                self.assertEqual(session.curl_options[CurlOpt.PROXY], b"")
                self.assertNotEqual(session.curl_options[CurlOpt.CAINFO], b"/invalid")
                for url in ("http://licenses.pornfetch.to/v1/accounts/x", "https://licenses.pornfetch.to.evil.invalid/",
                            "https://api.pornfetch.to/"):
                    with self.assertRaises(LicenseError):
                        await core.request(url, **args)
                with self.assertRaises(LicenseError):
                    await core.request(EMERGENCY_URL, **(args | {"allow_redirects": True}))
                send.assert_not_awaited()
                await core.request(EMERGENCY_URL, **args)
                self.assertTrue(send.await_args.kwargs["verify"])
                self.assertEqual(send.await_args.kwargs["proxy"], "")
                self.assertFalse(send.await_args.kwargs["allow_redirects"])
            self.assertTrue(session._closed)
