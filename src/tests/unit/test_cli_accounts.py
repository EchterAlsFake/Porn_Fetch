"""Offline account browsing with real CLI routing and synthetic provider responses."""
import asyncio
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from base_api import ItemFetchError, PageFetchError, ScrapeResult, ScrapeStage
from base_api.modules.errors import HTTPStatusError, RateLimitError, RequestRetriesExhausted
from rich.console import Console

from src.cli.accounts import AccountService
from src.cli.flows.accounts import handle_account_auth
from src.cli.providers import ClientPool
from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.shared.provider_accounts import AccountSessionError, SessionExpired

PRIVATE = "https://example.invalid/account?fixture=private-value"


def client():
    core = SimpleNamespace(account_only=True, close=AsyncMock(), session=SimpleNamespace(cookies={"fixture": 1}))
    return SimpleNamespace(core=core, logged=True, account=Mock())


def page_failure(status):
    error = PageFetchError(PRIVATE, HTTPStatusError("fixture", status, PRIVATE), 1, 1)
    return ScrapeResult(ScrapeStage.PAGE, PRIVATE, 1, None, 1, error=error)


def item_failure(error):
    return ScrapeResult(ScrapeStage.ITEM, PRIVATE, 0, 1, 1, error=ItemFetchError(PRIVATE, error, 1, 0, 1))


def row(title):
    return SimpleNamespace(title=title, url="https://www.pornhub.com/view_video.php?viewkey=test")


class CliAccountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pool = ClientPool(object())
        self.addAsyncCleanup(self.pool.close)
        self.service = AccountService(self.pool)
        self.live = client()
        self.pool.replace_account_client("pornhub", self.live)
        self.read = []
        self.closed = False
        self.ctx = SimpleNamespace(account_service=self.service, settings=SimpleNamespace(result_limit=20),
                                   console=Console(file=io.StringIO(), width=120), report=AsyncMock())

    async def stream(self, *entries):
        try:
            for entry in entries:
                self.read.append(entry)
                if isinstance(entry, Exception):
                    raise entry
                yield entry
        finally:
            self.closed = True

    async def wizard(self, *choices):
        prompts = [SimpleNamespace(ask_async=AsyncMock(return_value=value)) for value in (*choices, "back")]
        with patch("src.cli.prompts.select", side_effect=prompts):
            await handle_account_auth(self.ctx)
        output = self.ctx.console.file.getvalue()
        self.assertNotIn("private-value", output)
        return output

    async def history(self, *entries):
        self.live.account.get_history.return_value = self.stream(*entries)
        return await self.wizard("collections", "PornHub", "history")

    async def test_local_collection_prompts_respect_browser_and_server_fallbacks(self):
        for name, source, browser, answer, expected in (
            ("XNXX", "liked", None, "  ", None),
            ("XNXX", "history", None, "", {}),
            ("XNXX", "liked", "chrome", "", {}),
            ("XNXX", "liked", None, " fixture ", {"video_ids": "fixture"}),
            ("YouJizz", "history", None, "", None),
            ("YouJizz", "history", "chrome", "", {}),
            ("YouJizz", "history", None, " fixture ", {"history_ids": "fixture"}),
        ):
            account_client = client()
            account_client.account.browser = browser
            self.pool.replace_account_client(name.lower(), account_client)
            prompt = SimpleNamespace(ask_async=AsyncMock(return_value=answer))
            with (self.subTest(name=name, source=source, browser=browser, answer=answer),
                  patch("src.cli.prompts.password", return_value=prompt),
                  patch("src.cli.flows.accounts._show_collection", new_callable=AsyncMock) as show):
                await self.wizard("collections", name, source)
                if expected is None:
                    show.assert_not_awaited()
                else:
                    show.assert_awaited_once_with(self.ctx, ACCOUNT_PROVIDERS[name.lower()], source, "", expected)

    async def test_unavailable_item_preserves_rows_and_closes_at_the_limit(self):
        self.ctx.settings.result_limit = 3
        output = await self.history(row("First"), item_failure(HTTPStatusError(PRIVATE, 403, PRIVATE)),
                                    row("Last"), row("Extra"))
        self.assertIn("First", output)
        self.assertIn("Last", output)
        self.assertIn("Skipped 1", output)
        self.assertEqual(len(self.read), 3)
        self.assertTrue(self.closed)
        self.assertTrue(self.service.logged_in("PornHub"))

    async def test_partial_expired_page_forgets_only_affected_account(self):
        self.pool.replace_account_client("beeg", client())
        output = await self.history(row("First"), page_failure(401), row("Extra"))
        self.assertIn("First", output)
        self.assertIn("Sign in again", output)
        self.assertIn("partial results", output)
        self.assertNotIn("Extra", output)
        self.assertFalse(self.service.logged_in("PornHub"))
        self.assertTrue(self.service.logged_in("Beeg"))
        self.assertFalse(self.live.core.session.cookies)
        self.live.core.close.assert_awaited_once()
        self.assertTrue(self.closed)

    async def test_private_item_does_not_expire_the_session_or_hide_the_next_row(self):
        self.ctx.console = Console(file=io.StringIO(), width=44)
        output = await self.history(item_failure(HTTPStatusError(PRIVATE, 401, PRIVATE)), row("[red]Literal[/red]"))
        self.assertIn("Skipped 1", output)
        self.assertIn("[red]Literal[/red]", output)
        self.assertNotIn("Index:", output)
        self.assertTrue(self.service.logged_in("PornHub"))

    async def test_wrapped_rate_limit_stops_without_signing_out(self):
        limit = RequestRetriesExhausted(PRIVATE, 2, RateLimitError("slow", PRIVATE))
        output = await self.history(item_failure(limit), row("Extra"))
        self.assertIn("limiting requests", output)
        self.assertNotIn("No items", output)
        self.assertEqual(len(self.read), 1)
        self.assertTrue(self.service.logged_in("PornHub"))

    async def test_network_failure_keeps_rows_and_hides_provider_details(self):
        output = await self.history(row("First"), OSError(PRIVATE))
        self.assertIn("First", output)
        self.assertIn("Check your connection", output)
        self.assertTrue(self.service.logged_in("PornHub"))
        self.ctx.report.assert_awaited_once()
        self.assertEqual(self.ctx.report.await_args.kwargs, {"provider": "PornHub"})

    async def test_login_errors_are_safe_for_all_input_methods(self):
        prompt = SimpleNamespace(ask_async=AsyncMock(return_value="fixture=value"))
        with (patch("src.cli.prompts.password", return_value=prompt),
              patch("src.cli.prompts.text", return_value=prompt),
              patch.object(self.service, "login", side_effect=RuntimeError(PRIVATE)) as login):
            output = await self.wizard("credentials", "PornHub", "credentials", "XVideos",
                                       "credentials", "Beeg", "cookies", "PornHub")
        self.assertEqual(login.await_count, 4)
        self.assertEqual(output.count("sign-in failed"), 4)
        self.assertTrue(self.service.logged_in("PornHub"))

    async def test_named_lists_validate_capabilities_and_handle_expiry(self):
        account = client()
        self.pool.replace_account_client("beeg", account)
        for source in ("history", "playlists", "liked"):
            with self.assertRaises(AccountSessionError):
                await self.service.lists("Beeg", source)
        self.assertEqual(account.account.method_calls, [])
        account.account.get_collections.return_value = self.stream(SessionExpired(PRIVATE))
        output = await self.wizard("collections", "Beeg", "collections")
        self.assertIn("Sign in again", output)
        self.assertFalse(self.service.logged_in("Beeg"))
        account.core.close.assert_awaited_once()

    async def test_named_lists_skip_broken_rows_but_do_not_report_all_failures_as_empty(self):
        account = client()
        self.pool.replace_account_client("beeg", account)
        failure = item_failure(ValueError(PRIVATE))
        account.account.get_collections.side_effect = [self.stream(failure, "List"), self.stream(failure)]
        self.assertEqual(await self.service.lists("Beeg", " Collections "), ["List"])
        with self.assertRaises(AccountSessionError):
            await self.service.lists("Beeg", "collections")
        self.assertTrue(self.service.logged_in("Beeg"))

    async def test_late_expiry_cannot_remove_a_replacement(self):
        self.live.account.get_history.return_value = self.stream(page_failure(401))
        history, _ = self.service.collection("pornhub", "history")
        replacement = client()
        with (patch.object(self.pool, "new_account_client", return_value=replacement),
              patch("src.cli.accounts.login_account", return_value=True)):
            self.assertTrue(await self.service.login("PornHub"))
        with self.assertRaises(PageFetchError):
            await anext(history)
        self.assertIs(self.pool.existing_account_client("pornhub"), replacement)
        self.assertTrue(self.service.logged_in("PornHub"))
        self.live.core.close.assert_awaited_once()
        replacement.core.close.assert_not_awaited()

    async def test_cleanup_failure_does_not_change_success_or_mask_cancellation(self):
        previous, candidate = client(), client()
        self.pool.replace_account_client("beeg", previous)
        previous.account.clear_session.side_effect = RuntimeError(PRIVATE)
        previous.core.close.side_effect = RuntimeError(PRIVATE)
        cancelled = client()
        cancelled.core.close.side_effect = RuntimeError(PRIVATE)
        with (patch.object(self.pool, "new_account_client", side_effect=[candidate, cancelled]),
              patch("src.cli.accounts.login_account", side_effect=[True, asyncio.CancelledError()]),
              self.assertLogs("src.shared.account_clients", "WARNING") as logs):
            self.assertTrue(await self.service.login("Beeg"))
            with self.assertRaises(asyncio.CancelledError):
                await self.service.login("Beeg")
        self.assertNotIn("private-value", str(logs.output))
        self.assertIs(self.pool.existing_account_client("beeg"), candidate)
        previous.core.close.assert_awaited_once()
        cancelled.core.close.assert_awaited_once()

    async def test_pool_shutdown_wins_over_pending_login(self):
        candidate = client()

        async def late_login(*args, **kwargs):
            await self.pool.close()
            return True

        with (patch.object(self.pool, "new_account_client", return_value=candidate),
              patch("src.cli.accounts.login_account", side_effect=late_login),
              self.assertRaisesRegex(RuntimeError, "closed")):
            await self.service.login("PornHub")
        candidate.core.close.assert_awaited_once()
        self.assertFalse(self.service.logged_in("PornHub"))
