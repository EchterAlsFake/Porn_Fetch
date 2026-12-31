"""GUI provider lifetimes and shared metadata, without provider traffic."""
import asyncio
import logging
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, PropertyMock, patch

from src.backend import clients
from src.backend.config import app_settings
from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.shared.download_options import video_output_path
from src.shared.errors import SNILeak
from src.shared.media_preparation import prepare_video
from src.shared.provider_routing import PROVIDER_MODULES


class ClientLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        clients.refresh_clients(new_identity=True)
        self.addAsyncCleanup(clients.close_all_clients)

    async def test_zero_workers_in_capped_profile_cannot_break_client_refresh(self):
        from PySide6.QtCore import QSettings

        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / "legacy.ini"), QSettings.IniFormat)
            settings.setValue("Performance/speed_limit", 1.0)
            for name in ("download_workers", "videos_concurrency", "pages_concurrency"):
                settings.setValue(f"Performance/{name}", 0)
            try:
                with patch.object(app_settings, "_settings", settings):
                    clients.refresh_clients()
                    self.assertEqual(clients.config.max_bandwidth_mb, 1.0)
                    self.assertEqual(clients.config.max_workers_download, 1)
                    self.assertEqual(clients.config.videos_concurrency, 1)
                    self.assertEqual(clients.config.pages_concurrency, 1)
            finally:
                clients.refresh_clients()

    async def test_only_requested_providers_are_created_and_refreshed(self):
        from src.tests.support.backend import make_account_backend

        await clients.close_all_clients()
        with tempfile.TemporaryDirectory() as directory:
            backend = make_account_backend(directory)
            clients.refresh_clients()
            self.assertEqual(set(backend.accountStates), set(ACCOUNT_PROVIDERS))
            self.assertFalse(any(backend.accountLoginStatus.values()))
            self.assertEqual(list(clients._registry.cores()), [clients.core])
            public = clients.client_for("pornhub")
            self.assertIsNone(clients.existing_account_client("pornhub"))
            old = public.core.session
            with patch.object(type(app_settings), "locale", new_callable=PropertyMock, return_value="de-DE"):
                clients.refresh_clients()
                self.assertIs(clients.client_for("pornhub"), public)
                self.assertIsNot(old, public.core.session)
                for client in (public, clients.account_client("pornhub"), clients.client_for("redtube")):
                    self.assertEqual(client.core.session.cookies.get("lang"), "de")
                    self.assertTrue(client.core.session.headers["Accept-Language"].startswith("de-DE"))
            clients.refresh_clients()

    async def test_cache_size_edit_keeps_connections_and_replaces_caches(self):
        cores = [clients.core, clients.client_for("xvideos").core, clients.account_client("xvideos").core]
        before = [(item.session, item.cache) for item in cores]
        size = app_settings.response_cache_size + 1
        with patch.object(type(app_settings), "response_cache_size", new_callable=PropertyMock, return_value=size):
            clients.refresh_clients()
            for item, (session, cache) in zip(cores, before):
                self.assertIs(item.session, session)
                self.assertIsNot(item.cache, cache)
                self.assertEqual(item.configuration.response_cache_size_bytes, size * 1024 * 1024)
        clients.refresh_clients()

    async def test_failed_lazy_constructor_closes_partial_session_and_can_retry(self):
        partial = []

        def fail(core):
            core.initialize_session()
            partial.append(core)
            raise RuntimeError("construction failed")

        with patch("src.backend.client_registry.provider_client_class", return_value=fail):
            with self.assertRaisesRegex(RuntimeError, "construction failed"):
                clients.client_for("beeg")
        await clients.close_retired_sessions()
        self.assertIsNone(partial[0].session)
        self.assertIsNotNone(clients.client_for("beeg").core.session)

    async def test_shutdown_reports_failure_and_still_closes_other_clients(self):
        first = clients.client_for("xvideos").core
        second = clients.client_for("eporner").core
        await first.close()
        with (patch.object(first, "close", AsyncMock(side_effect=RuntimeError("private"))),
              self.assertLogs("src.backend.client_registry", "ERROR") as logs):
            await clients.close_all_clients()
        self.assertIsNone(second.session)
        self.assertNotIn("private", str(logs.output))

    async def test_private_session_retires_anonymous_provider_state(self):
        old = clients.client_for("redgifs")
        old._api._token = old._api._session = "synthetic"
        clients.refresh_clients()
        self.assertIs(clients.client_for("redgifs"), old)
        clients.refresh_clients(new_identity=True)
        fresh = clients.client_for("redgifs")
        self.assertIsNone(fresh._api._token)
        self.assertIsNone(fresh._api._session)
        self.assertIs(old.core._cooldowns, fresh.core._cooldowns)
        with self.assertRaises(SNILeak):
            await old.core.request("https://127.0.0.1:9/stale")
        self.assertIsNone(old.core.session)

    async def test_private_session_first_request_cannot_restore_previous_cookie(self):
        core = clients.client_for("pornhub").core
        core.latest_key = "synthetic"
        core.latest_key_time = asyncio.get_running_loop().time()
        core._raw_heads["synthetic"] = object()
        fallback = SimpleNamespace(close=AsyncMock())
        core._dns_fallback_core = fallback
        core._dns_fallback_session = core.session
        clients.refresh_clients(new_identity=True)
        fresh = clients.client_for("pornhub").core
        response = SimpleNamespace(status_code=200, headers={"content-type": "application/json"}, content=b"{}")
        with patch.object(fresh.session, "request", AsyncMock(return_value=response)) as transport:
            await fresh.request("https://www.pornhub.com/fixture")
        transport.assert_awaited_once()
        self.assertNotIn("KEY", fresh.session.cookies)
        self.assertFalse(fresh._raw_heads)
        self.assertIsNone(fresh._dns_fallback_core)
        await clients.close_retired_sessions()
        fallback.close.assert_awaited_once()

    async def test_failed_identity_refresh_blocks_stale_route_and_closes_sessions(self):
        core = clients.client_for("pornhub").core
        old = core.session
        old.cookies.set("site_token", "private")
        with patch.object(old, "close", AsyncMock(wraps=old.close)) as close:
            with patch.object(core, "initialize_session", side_effect=RuntimeError("fixture")):
                with self.assertRaisesRegex(RuntimeError, "fixture"):
                    clients.refresh_clients(new_identity=True)
            with self.assertRaises(SNILeak):
                await old.get("https://127.0.0.1:9/stale")
            await clients.close_all_clients()
            close.assert_awaited_once()
        clients.refresh_clients()
        self.assertNotIn("site_token", clients.client_for("pornhub").core.session.cookies)

    async def test_debug_file_is_closed_on_opt_out_without_replacing_session(self):
        logger = logging.getLogger("base_api.base")
        core = clients.core
        session, cache = core.session, core.cache
        with (tempfile.TemporaryDirectory() as directory,
              patch.dict(os.environ, PORN_FETCH_LOG_DIR=directory),
              patch.object(type(app_settings), "debug_mode", new_callable=PropertyMock, return_value=True) as debug):
            clients.refresh_clients()
            path = Path(directory) / "BaseCore.log"
            handlers = [h for h in logger.handlers if isinstance(h, logging.FileHandler) and Path(h.baseFilename) == path]
            self.assertEqual(len(handlers), 1)
            debug.return_value = False
            clients.refresh_clients()
            self.assertNotIn(handlers[0], logger.handlers)
            self.assertIsNone(handlers[0].stream)
            self.assertIs(core.session, session)
            self.assertIs(core.cache, cache)

    async def test_public_and_account_clients_are_distinct_for_all_providers(self):
        public = {key: clients.client_for(key) for key in PROVIDER_MODULES}
        for key, client in public.items():
            self.assertFalse(client.core.account_only, key)
            self.assertIs(client, clients.client_for(key))
        for key in ACCOUNT_PROVIDERS:
            account = clients.account_client(key)
            self.assertTrue(account.core.account_only, key)
            self.assertIsNot(account.core.session, public[key].core.session, key)
            self.assertIsNot(account.core.configuration, public[key].core.configuration, key)


class SharedMediaTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_title_distinct_ids_and_matching_cli_paths(self):
        class Fixture(SimpleNamespace):
            __module__ = "youporn_api.fixture"

        for identifier in ("1234", "5678"):
            video = Fixture(loader_methods={}, title="Example", url=f"https://www.youporn.com/watch/{identifier}/sample/",
                            video_id=identifier, author_link=None, uploader_name="Studio", length="00:14", categories=[],
                            thumbnail="", publish_date=None, is_hls=False)
            for row in (await clients.load_video_attributes(video), await prepare_video(video, "youporn")):
                self.assertEqual(video_output_path(row, 1, "$video_id", Path.cwd()).name, identifier)

    async def test_url_id_fallback_and_playback_normalization_match_for_both_frontends(self):
        class Fixture(SimpleNamespace):
            __module__ = "xvideos_api.fixture"

        for url, expected in (("https://www.xvideos.com/video.abc/title?tracking=test", "abc"),
                              ("https://www.xvideos.com/other/title?tracking=test", None)):
            video = Fixture(url=url, title="Example", author_name="Studio", loader_methods={"playback": "load"},
                            load_sources=AsyncMock(), m3u8_base_url="https://cdn.invalid/master.m3u8",
                            core=SimpleNamespace(list_available_qualities=AsyncMock(return_value=["720p", 240, 720, "auto"])))
            gui = await clients.load_video_attributes(video)
            video.load_sources.assert_awaited_once_with("playback")
            cli = await prepare_video(video, "xvideos")
            self.assertEqual(gui.video_id, cli.video_id)
            if expected:
                self.assertEqual(gui.video_id, expected)
            else:
                self.assertRegex(gui.video_id, r"^url-[a-f0-9]{24}$")
                video.url = url.split("?")[0]
                self.assertEqual((await clients.load_video_attributes(video)).video_id, gui.video_id)
            self.assertEqual(gui.qualities, [240, 720])
            self.assertEqual(cli.qualities, gui.qualities)

    async def test_strict_language_keeps_localized_eporner_id_without_api_load(self):
        class Fixture(SimpleNamespace):
            __module__ = "eporner_api.fixture"

        video = Fixture(url="https://www.eporner.com/porno-video/aBc123/name/", title="Example",
                        loader_methods={"html": "load", "api": "load"}, load_sources=AsyncMock(),
                        uploader="Studio", video_qualities=lambda: ["480p"])
        with patch.object(type(app_settings), "strict_enforcement", new_callable=PropertyMock, return_value=True):
            row = await clients.load_video_attributes(video)
        video.load_sources.assert_awaited_once_with("html")
        self.assertEqual(row.video_id, "aBc123")
        self.assertIsNone(row.publish_date)
        self.assertEqual(row.qualities, [480])
