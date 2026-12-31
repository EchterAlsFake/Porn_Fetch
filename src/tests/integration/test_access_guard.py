"""Offline diagnostic request pacing and access-control checks, independent of Qt."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from curl_cffi.requests import AsyncSession, Response
from curl_cffi.requests.headers import Headers

from src.cli.settings import CliSettings
from src.shared.service_transport import ServiceCore
from src.shared.tor_transport import MediaCore
from src.tests.support.access_guard import (
    AccountAccessGuard,
    AccountAccessStopped,
    access_control_kind,
    extend_timeout_for_wait,
)

URL = "https://example.test/metadata"


def response(status, content=b"", retry_after=None):
    value = Response()
    value.status_code = status
    value.headers = Headers({"content-type": "text/html"})
    if retry_after is not None:
        value.headers["Retry-After"] = str(retry_after)
    value.content = content
    return value


class AccountAccessControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_nested_cdn_request_checks_denial_and_preserves_routing_on_exit(self):
        edge = "https://cdn.example.test/media"
        redirect = SimpleNamespace(is_redirect=True, url=URL, redirect_url=edge, status_code=302, headers={}, text="")
        denied = response(403)
        guard = AccountAccessGuard()
        # Open the session before installing the wrapper. The redirect creates a second core.
        with patch.object(AsyncSession, "request", AsyncMock(side_effect=[redirect, denied, denied])) as send:
            async with MediaCore(CliSettings().to_runtime_config()) as core:
                routed = core.session.request
                with guard.monitor(), self.assertRaises(AccountAccessStopped):
                    await asyncio.wait_for(core.session.get(URL), 2)
                self.assertEqual(guard.blocked["host"], "cdn.example.test")
                self.assertIs(core.session.request, routed)
                self.assertIs(await core.session.get(URL), denied)
                self.assertEqual(send.await_count, 3)

    async def test_guard_does_not_affect_an_unrelated_task_using_the_same_session(self):
        denied = response(403)
        guard = AccountAccessGuard()
        ready = asyncio.Event()
        with patch.object(AsyncSession, "request", AsyncMock(return_value=denied)) as send:
            async with MediaCore(CliSettings().to_runtime_config()) as core:
                async def unguarded():
                    await ready.wait()
                    return await core.session.get(URL)

                other = asyncio.create_task(unguarded())
                with guard.monitor():
                    with self.assertRaises(AccountAccessStopped):
                        await asyncio.create_task(core.session.get(URL))
                    ready.set()
                    self.assertIs(await other, denied)
                self.assertEqual(send.await_count, 2)

    async def test_service_requests_share_the_workflow_guard(self):
        guard = AccountAccessGuard()
        with patch.object(AsyncSession, "request", AsyncMock(return_value=response(451))) as send:
            async with ServiceCore(CliSettings()) as core:
                with guard.monitor(), self.assertRaises(AccountAccessStopped):
                    await core.request(URL)
                self.assertEqual(guard.blocked["kind"], "regional-access-control")
                send.assert_awaited_once()

    async def test_private_denial_probe_is_scoped_to_its_task(self):
        guard = AccountAccessGuard()
        send = guard.wrap_request(AsyncMock(return_value=response(403)))
        other = asyncio.create_task(send("GET", URL))
        with guard.private_denial_probe():
            self.assertEqual((await send("GET", URL)).status_code, 403)
            with self.assertRaises(AccountAccessStopped):
                await other

    def test_access_controls_stop_before_retry_or_challenge_handling(self):
        self.assertEqual(access_control_kind(429), "rate-limit")
        self.assertEqual(access_control_kind(403), "access-denied")
        self.assertEqual(access_control_kind(451), "regional-access-control")
        self.assertEqual(access_control_kind(200, '<body onload="go()">'), "javascript-challenge")
        self.assertEqual(access_control_kind(200, '<title>CAPTCHA verification</title>'), "interactive-challenge")
        self.assertIsNone(access_control_kind(200, '"recaptchaKey":"page configuration"'))
        self.assertIsNone(access_control_kind(403, expected_private_denial=True))
        self.assertEqual(access_control_kind(429, expected_private_denial=True), "rate-limit")

    async def test_session_guard_makes_no_further_request_after_rate_limit(self):
        limited = response(429)
        limited.aclose = AsyncMock()
        transport = AsyncMock(return_value=limited)
        guard = AccountAccessGuard(max_rate_retries=0)
        send = guard.wrap_request(transport)
        for _ in range(2):
            with self.assertRaises(AccountAccessStopped):
                await send("GET", URL, stream=True)
        transport.assert_awaited_once()
        limited.aclose.assert_awaited_once()
        self.assertEqual(guard.blocked["http_status"], 429)

    async def test_429_beyond_workflow_timeout_stops_without_sleep_or_early_retry(self):
        transport = AsyncMock(return_value=response(429, retry_after=56015))
        guard = AccountAccessGuard(max_rate_wait=335)
        guard._sleep = AsyncMock()
        for _ in range(2):
            with self.assertRaises(AccountAccessStopped):
                await guard.wrap_request(transport)("GET", URL)
        guard._sleep.assert_not_awaited()
        transport.assert_awaited_once()
        self.assertEqual(guard.rate_limit_events[0]["retry_after_seconds"], 56015)
        self.assertFalse(guard.rate_limit_events[0]["retry"])

    def fake_clock(self, guard):
        waits = []

        async def sleep(delay):
            waits.append(delay)

        guard._clock = lambda: sum(waits)
        guard._sleep = sleep
        return waits

    async def test_429_recovery_honors_retry_after_and_paces_other_cores(self):
        guard = AccountAccessGuard(max_rate_wait=60)
        waits = self.fake_clock(guard)
        first = AsyncMock(side_effect=[response(429, retry_after=60), response(200)])
        second = AsyncMock(return_value=response(200))
        await guard.wrap_request(first)("POST", "https://www.xvideos.com/videos-i-like/0")
        await guard.wrap_request(second)("GET", URL)
        self.assertEqual(first.await_count, 2)
        second.assert_awaited_once()
        self.assertEqual(waits, [60, 5])
        self.assertEqual(guard.request_delay, 5)
        self.assertIsNone(guard.blocked)

    async def test_repeated_429_has_a_30_second_floor_and_bounded_retries(self):
        guard = AccountAccessGuard(max_rate_retries=1)
        waits = self.fake_clock(guard)
        transport = AsyncMock(return_value=response(429, retry_after=1))
        with self.assertRaises(AccountAccessStopped):
            await guard.wrap_request(transport)("GET", URL)
        self.assertEqual(waits, [30])
        self.assertEqual(transport.await_count, 2)
        self.assertEqual([event["retry"] for event in guard.rate_limit_events], [True, False])

    def test_password_submissions_are_not_replayed_after_429(self):
        self.assertFalse(AccountAccessGuard.may_retry("POST", "https://example.test/account"))
        self.assertFalse(AccountAccessGuard.may_retry("POST", "https://example.test/front/authenticate"))

    async def test_intentional_wait_extends_the_network_timeout_budget(self):
        async with asyncio.timeout(.01) as timeout:
            deadline = timeout.when()
            extend_timeout_for_wait(timeout, 30)
            await asyncio.sleep(.02)
            self.assertEqual(timeout.when(), deadline + 30)
            self.assertFalse(timeout.expired())

    async def test_captcha_on_a_429_stops_without_rate_limit_retries(self):
        transport = AsyncMock(return_value=response(429, b"<title>CAPTCHA verification</title>"))
        guard = AccountAccessGuard()
        with self.assertRaises(AccountAccessStopped):
            await guard.wrap_request(transport)("GET", URL)
        transport.assert_awaited_once()
        self.assertEqual(guard.rate_limit_events, [])
