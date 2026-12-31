"""Offline regression checks for provider ownership and CLI error handling."""
from __future__ import annotations

import asyncio
import io
import unittest
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from base_api import ErrorMode
from rich.console import Console

from src.cli.flows.single_download import handle_download_single
from src.cli.providers import ClientPool, ProviderCleanupError
from src.cli.selftest import online, runner
from src.cli.settings import CliSettings
from src.shared.creator_scans import discover
from src.shared.provider_clients import locale_headers_and_cookies
from src.shared.provider_routing import (
    PROVIDER_MODULES,
    ContentKind,
    classify_container,
    container_stream,
    listing_config,
    route_url,
)
from src.shared.public_media import RestrictedMediaError


class ProviderSetupTests(unittest.TestCase):
    def test_failed_setup_outside_event_loop_is_closed_at_shutdown(self):
        core = SimpleNamespace(close=AsyncMock())
        pool = ClientPool(object(), core_factory=lambda config: core,
                          client_factories={"eporner": Mock(side_effect=TypeError("fixture"))})
        with self.assertRaises(TypeError):
            pool.client("eporner")
        asyncio.run(pool.close())
        core.close.assert_awaited_once()

    def test_malformed_locale_cannot_create_extra_cookie_fields(self):
        self.assertEqual(locale_headers_and_cookies("pl; login=fixture"), locale_headers_and_cookies("en-US"))


class ProviderLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_clients_restore_only_generated_locale_preferences(self):
        config = CliSettings(locale="pl-PL").to_runtime_config()
        config.cookies = {"login_fixture": "private", "lang": "stale"}
        async with ClientPool(config) as pool:
            for provider in PROVIDER_MODULES:
                with self.subTest(provider=provider):
                    client = pool.client(provider)
                    self.assertIs(client, pool.client(provider))
                    self.assertIs(client.core, pool.cores[provider])
                    self.assertFalse(client.core.account_only)
                    session = client.core.session
                    self.assertEqual(session.headers["Accept-Language"], config.locale)
                    self.assertNotIn("login_fixture", session.cookies)
                    for key, value in {"lang": "pl", "language": "pl", "locale": "pl-PL"}.items():
                        self.assertEqual(session.cookies.get(key), value)
            account = pool.account_client("pornhub").core
            self.assertTrue(account.account_only)
            self.assertEqual(account.session.cookies.get("login_fixture"), "private")
            self.assertEqual(account.session.cookies.get("lang"), "pl")
            self.assertEqual(config.cookies, {"login_fixture": "private", "lang": "stale"})

    async def test_constructor_type_error_is_never_retried_and_failed_core_is_closed(self):
        first, second = SimpleNamespace(close=AsyncMock()), SimpleNamespace(close=AsyncMock())
        factory = Mock(side_effect=[TypeError("inside constructor"), SimpleNamespace(core=second)])
        async with ClientPool(object(), core_factory=Mock(side_effect=[first, second]),
                              client_factories={"pornhub": factory}) as pool:
            with self.assertRaisesRegex(TypeError, "inside constructor"):
                pool.client("pornhub")
            factory.assert_called_once_with(core=first)
            self.assertFalse(pool.cores)
            self.assertFalse(pool.clients)
            self.assertIs(pool.client("pornhub").core, second)
        first.close.assert_awaited_once()
        second.close.assert_awaited_once()

    async def test_close_waits_for_failed_login_constructor_cleanup(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def close():
            started.set()
            await release.wait()

        core = SimpleNamespace(close=close)
        pool = ClientPool(object(), core_factory=lambda config: core,
                          client_factories={"pornhub": Mock(side_effect=RuntimeError("failed"))})
        with self.assertRaises(RuntimeError):
            pool.new_account_client("pornhub")
        await asyncio.wait_for(started.wait(), 2)
        task = asyncio.create_task(pool.close())
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        release.set()
        await asyncio.wait_for(task, 2)

    async def test_concurrent_close_and_repeated_cancellation_join_one_cleanup(self):
        started, release, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def close():
            started.set()
            await release.wait()
            finished.set()

        core = SimpleNamespace(close=AsyncMock(side_effect=close))
        pool = ClientPool(object(), core_factory=lambda cfg: core,
                          client_factories={"pornhub": SimpleNamespace, "eporner": SimpleNamespace})
        pool.client("pornhub")
        pool.client("eporner")
        first = asyncio.create_task(pool.close())
        await asyncio.wait_for(started.wait(), 2)
        second = asyncio.create_task(pool.close())
        for _ in range(2):
            first.cancel()
            await asyncio.sleep(0)
            self.assertFalse(first.done())
            self.assertFalse(second.done())
        with self.assertRaisesRegex(RuntimeError, "closed"):
            pool.client("pornhub")
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await second
        await pool.close()
        self.assertTrue(finished.is_set())
        core.close.assert_awaited_once()

    async def test_failure_is_sanitized_and_other_closes_still_run(self):
        first = SimpleNamespace(close=AsyncMock(side_effect=RuntimeError("secret fixture")))
        second = SimpleNamespace(close=Mock(return_value=None))
        pool = ClientPool(object(), core_factory=Mock(side_effect=[first, second]),
                          client_factories={"pornhub": SimpleNamespace, "eporner": SimpleNamespace})
        pool.client("pornhub")
        pool.client("eporner")
        with self.assertLogs("src.cli.providers", "ERROR") as logs, self.assertRaises(RuntimeError) as caught:
            await pool.close()
        self.assertNotIn("secret", str(logs.output) + str(caught.exception))
        first.close.assert_awaited_once()
        second.close.assert_called_once()

    async def test_diagnostics_report_cleanup_failure_as_unsuccessful(self):
        pool = SimpleNamespace(close=AsyncMock(side_effect=ProviderCleanupError()))
        output = io.StringIO()
        with patch.multiple(runner, ClientPool=Mock(return_value=pool),
                            terminal_console=Mock(return_value=Console(file=output, width=120)),
                            SettingsStore=Mock(), run_offline_tests=AsyncMock(return_value=[])):
            self.assertEqual(await runner.run_cli_self_test(filter_pattern="no-such-fixture"), 1)
        pool.close.assert_awaited_once()
        self.assertIn("1 failed", output.getvalue())

    async def test_cleanup_failure_preserves_cancellation_of_context_body(self):
        core = SimpleNamespace(close=AsyncMock(side_effect=OSError("private")))
        with self.assertLogs("src.cli.providers", "ERROR"), self.assertRaises(asyncio.CancelledError):
            async with ClientPool(object(), core_factory=lambda cfg: core,
                                  client_factories={"pornhub": SimpleNamespace}) as pool:
                pool.client("pornhub")
                raise asyncio.CancelledError


class ProviderListingTests(unittest.IsolatedAsyncioTestCase):
    async def test_combined_streams_do_not_open_uploads_after_early_exit(self):
        route = replace(route_url("https://pornhub.com/model/example"), profile_mode="both")
        for creator in (False, True):
            closed = asyncio.Event()

            async def videos(**kwargs) -> AsyncGenerator[SimpleNamespace, None]:
                try:
                    yield SimpleNamespace(url="https://pornhub.com/view_video.php?viewkey=test", video_id="test")
                finally:
                    closed.set()

            target = SimpleNamespace(get_videos=videos, get_uploads=Mock())
            stream = discover(target, route) if creator else container_stream(
                target, pages=1, provider=route.provider, profile_mode="both",
            )
            async with aclosing(stream):
                await anext(stream)
            self.assertTrue(closed.is_set())
            target.get_uploads.assert_not_called()

    async def test_diagnostics_close_stream_before_returning_first_result(self):
        closed = asyncio.Event()

        async def stream(*args, **kwargs):
            try:
                yield object()
            finally:
                closed.set()

        pool = Mock(media_stream=stream)
        await online.test_stream("Profile", "Fixture", "https://pornhub.com/model/example", pool)
        self.assertTrue(closed.is_set())

    def test_listing_error_policy_and_classification(self):
        from porn_api import Channel, Collection, Pornstar

        for raw, mode in ((False, ErrorMode.RAISE), (True, ErrorMode.YIELD)):
            config = listing_config(yield_errors=raw)
            self.assertEqual(config.item_error_mode, mode)
            self.assertEqual(config.page_error_mode, mode)
            self.assertEqual(config.load_specific_sources, ())
        route = route_url("https://porn.com/example")
        for cls, kind in ((Channel, ContentKind.PROFILE), (Pornstar, ContentKind.PROFILE),
                          (Collection, ContentKind.COLLECTION)):
            resolved = classify_container(route, Mock(spec=cls))
            self.assertEqual(resolved.kind, kind)
            self.assertIsNone(resolved.profile_mode)

    async def test_gallery_uses_trimmed_url_and_rejects_restricted_results(self):
        url = "https://xfreehd.com/album/12/name"
        album = SimpleNamespace(is_private=True)
        client = SimpleNamespace(get_album=AsyncMock(return_value=album))
        async with ClientPool(object(), core_factory=lambda cfg: SimpleNamespace(close=AsyncMock()),
                              client_factories={"xfreehd": Mock(return_value=client)}) as pool:
            with self.assertRaises(RestrictedMediaError):
                await pool.resolve(f" {url} ")
        client.get_album.assert_awaited_once_with(url, load_html=True)


class SingleDownloadPrivacyTests(unittest.IsolatedAsyncioTestCase):
    async def test_metadata_and_download_errors_never_display_secrets(self):
        for stage in ("credentials", "metadata", "download"):
            output = io.StringIO()
            url = "https://www.xfreehd.com/album/12/example?token=private-token"
            if stage == "credentials":
                url = url.replace("https://", "https://user:private-password@")
            error = ConnectionError("private-message " + url)
            album = SimpleNamespace(title="Fixture")
            client = SimpleNamespace(get_album=AsyncMock(return_value=album))
            if stage == "metadata":
                client.get_album.side_effect = error
            async with ClientPool(object(), core_factory=lambda cfg: SimpleNamespace(close=AsyncMock()),
                                  client_factories={"xfreehd": Mock(return_value=client)}) as pool:
                ctx = Mock(pool=pool, console=Console(file=output, width=160),
                           settings=CliSettings(), report=AsyncMock(return_value="fixture-id"))
                with (self.subTest(stage=stage),
                      patch("src.cli.prompts.text", return_value=Mock(ask_async=AsyncMock(return_value=url))),
                      patch("src.cli.flows.single_download.download_gallery", side_effect=error) as download):
                    await handle_download_single(ctx)
                    if stage == "credentials":
                        client.get_album.assert_not_called()
                        self.assertIn("without embedded credentials", output.getvalue())
                    self.assertEqual(download.call_count, int(stage == "download"))
                    self.assertIn("fixture-id", output.getvalue())
                    self.assertNotIn("private-", output.getvalue())
                    self.assertNotIn("xfreehd.com", output.getvalue())
                    self.assertNotIn("video_url", ctx.report.await_args.kwargs)
