"""Safe diagnoses for incomplete and server-rejected account sessions."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from base_api import CachePolicy
from curl_cffi.requests import Cookies

from src.shared.account_clients import clear_account_session, close_account_client
from src.shared.provider_accounts import AccountSessionError, connect_xvideos_cookies


class AccountSessionTests(unittest.IsolatedAsyncioTestCase):
    def test_provider_cleanup_failure_cannot_skip_other_credentials(self):
        broken = Mock()
        broken.clear.side_effect = RuntimeError("private-fixture")
        session = SimpleNamespace(cookies={"fixture": 1}, headers={"aUthorization": "private", "Lang": "en"})
        fallback = SimpleNamespace(session=SimpleNamespace(cookies={"fixture": 1}, headers={"Cookie": "private"}))
        core = SimpleNamespace(session=session, account_only=True, configuration=SimpleNamespace(cookies={"test": 1}),
                               _dns_fallback_core=fallback, reset_identity=Mock())
        client = SimpleNamespace(core=core, account=SimpleNamespace(cookies=broken), credentials={"password": "test"})
        with self.assertLogs("src.shared.account_clients", level="WARNING") as logs:
            clear_account_session("xvideos", client)
        self.assertNotIn("private-fixture", str(logs.output))
        self.assertIsNone(client.account)
        self.assertFalse(client.credentials)
        self.assertIsNone(core.configuration.cookies)
        self.assertFalse(session.cookies)
        self.assertEqual(session.headers, {"Lang": "en"})
        self.assertFalse(fallback.session.cookies)
        self.assertFalse(fallback.session.headers)
        core.reset_identity.assert_called_once()

    async def test_cancelled_close_waits_for_retired_client(self):
        started, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def close():
            started.set()
            await release.wait()
            closed.set()

        client = SimpleNamespace(logged=True, core=SimpleNamespace(close=close))
        operation = close_account_client("pornhub", client)
        self.assertFalse(client.logged)
        task = asyncio.create_task(operation)
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(closed.is_set())

    def client(self):
        return SimpleNamespace(account=object(), get_account=Mock(),
                               core=SimpleNamespace(session=SimpleNamespace(cookies=Cookies()),
                                                    fetch_text=AsyncMock(return_value='{"is_logged": false}')))

    async def test_missing_auth_cookie_has_an_actionable_message_without_token_values(self):
        client = self.client()
        with self.assertRaises(AccountSessionError) as failure:
            await connect_xvideos_cookies(client, {"session_token": "private-value"})
        self.assertIn("session_token_auth", str(failure.exception))
        self.assertNotIn("private-value", str(failure.exception))
        self.assertIsNone(client.account)
        client.get_account.assert_not_called()
        client.core.fetch_text.assert_not_awaited()

    async def test_cookie_presence_does_not_replace_uncached_server_authentication(self):
        client = self.client()
        with self.assertRaises(AccountSessionError):
            await connect_xvideos_cookies(client, {"session_token": "private-value", "session_token_auth": "private-auth"})
        self.assertIsNone(client.account)
        client.core.fetch_text.assert_awaited_once_with("https://www.xvideos.com/", cache_policy=CachePolicy.BYPASS)
