"""Offline account regressions. All cookie jars and client responses are synthetic."""
from __future__ import annotations

import asyncio
import sys
import unittest
from http.cookiejar import Cookie
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from curl_cffi.requests import Cookies

from src.cli.accounts import AccountService
from src.cli.providers import ClientPool
from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.shared.browser_cookies import read_browser_cookies
from src.shared.errors import CookiesNotFound
from src.shared.provider_accounts import SessionExpired, login_account


def cookie(name, host=".xvideos.com", *, expires=None):
    return Cookie(0, name, "fixture", None, False, host, True, host.startswith("."),
                  "/", True, True, expires, expires is None, None, None, {})


class BrowserCookieTests(unittest.TestCase):
    def test_domain_boundaries_expiry_and_provider_specific_scope(self):
        for provider, query, accepted, rejected in (
            ("xvideos", "xvideos.com", ".www.xvideos.com", "xvideos.com.invalid"),
            ("pornhub", "pornhub.com", ".pornhub.com", "otherpornhub.com"),
            ("redgifs", "redgifs.com", "auth2.redgifs.com", "auth2.redgifs.com.invalid"),
            ("beeg", "beeg.com", ".beeg.com", "other.beeg.com"),
            ("beeg", "beeg.com", "auth.beeg.com", "notauth.beeg.com"),
        ):
            loader = Mock(return_value=[cookie("current", accepted), cookie("foreign", rejected),
                                        cookie("expired", accepted, expires=1), cookie("unscoped", "")])
            with self.subTest(provider=provider), patch.dict(sys.modules, {"browser_cookie3": SimpleNamespace(chrome=loader)}):
                jar = read_browser_cookies(provider, browser_name="Chrome")
                self.assertEqual([item.name for item in jar], ["current"])
                loader.assert_called_once_with(domain_name=query)

    def test_loader_error_discards_partial_data_and_redacts_details(self):
        def partial_profile(**kwargs):
            yield cookie("first")
            raise OSError("private path")

        with (patch.dict(sys.modules, {"browser_cookie3": SimpleNamespace(firefox=partial_profile)}),
              self.assertLogs("src.shared.browser_cookies", "DEBUG") as logs):
            self.assertFalse(read_browser_cookies("xvideos", browser_name="firefox"))
        self.assertNotIn("private path", str(logs.output))
        self.assertNotIn("xvideos.com", str(logs.output))
        with self.assertRaises(ValueError):
            read_browser_cookies("xvideos", browser_name="unknown")


class AccountLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_xvideos_never_combines_incomplete_sessions(self):
        browsers = SimpleNamespace(chrome=Mock(return_value=[cookie("session_token")]),
                                   firefox=Mock(return_value=[cookie("session_token_auth")]))
        with (patch.dict(sys.modules, {"browser_cookie3": browsers}),
              patch("src.shared.provider_accounts.connect_xvideos_cookies") as connect):
            with self.assertRaises(CookiesNotFound):
                await login_account(object(), "xvideos", browser=True)
            connect.assert_not_awaited()

    async def test_native_xvideos_account_keeps_only_scoped_tokens(self):
        from base_api.modules.config import RuntimeConfig

        from src.backend.account_session_vault import restore, snapshot

        names = ("session_token", "session_token_auth")
        browsers = SimpleNamespace(firefox=Mock(return_value=[cookie(name, "www.xvideos.com") for name in names]))
        async with ClientPool(RuntimeConfig()) as pool:
            service = AccountService(pool)
            with (patch.dict(sys.modules, {"browser_cookie3": browsers}),
                  patch("src.shared.provider_accounts.verify_account_session", return_value="")):
                self.assertTrue(await service.login("XVideos", browser=True, browser_name="firefox"))
            client = pool.account_client("xvideos")
            self.assertEqual([(c.name, c.domain) for c in client.core.session.cookies.jar],
                             [(name, "www.xvideos.com") for name in names])
            rows = snapshot(client, "xvideos")
            with patch("src.shared.provider_accounts.verify_account_session", return_value=""):
                self.assertTrue(await service.login("XVideos", tokens=dict.fromkeys(names, "fixture")))
            client = pool.account_client("xvideos")
            self.assertEqual([(c.name, c.domain) for c in client.core.session.cookies.jar],
                             [(name, ".xvideos.com") for name in names])
            with patch("src.backend.account_session_vault.verify_account_session", return_value=""):
                await restore(client, "xvideos", rows)
            self.assertEqual([(c.name, c.domain) for c in client.core.session.cookies.jar],
                             [(name, "www.xvideos.com") for name in names])

    async def test_expired_session_is_replaced_and_reading_stops_at_success(self):
        browsers = SimpleNamespace(chrome=Mock(return_value=[cookie("first", ".xhamster.com")]),
                                   firefox=Mock(return_value=[cookie("second", ".xhamster.com")]),
                                   edge=Mock())
        session = SimpleNamespace(cookies=Cookies())
        seen = []

        async def sign_in(username, password, cookies):
            self.assertEqual((username, password), ("", ""))
            session.cookies.update(cookies)
            seen.append(list(session.cookies))
            return object()

        core = SimpleNamespace(session=session, initialize_session=Mock())
        client = SimpleNamespace(core=core, login=sign_in)
        with (patch.dict(sys.modules, {"browser_cookie3": browsers}),
              patch("src.shared.provider_accounts.verify_account_session", side_effect=[SessionExpired(), ""])):
            self.assertTrue(await login_account(client, "xhamster", username="unused", password="unused", browser=True))
        self.assertEqual(seen, [["first"], ["second"]])
        core.initialize_session.assert_not_called()
        browsers.edge.assert_not_called()

    async def test_explicit_browser_and_transport_errors_do_not_fall_through(self):
        browsers = SimpleNamespace(chrome=Mock(return_value=[cookie("one", ".pornhub.com")]),
                                   firefox=Mock(return_value=[cookie("two", ".pornhub.com")]))
        with (patch.dict(sys.modules, {"browser_cookie3": browsers}),
              patch("src.shared.provider_accounts.connect_pornhub_cookies", side_effect=OSError)):
            with self.assertRaises(OSError):
                await login_account(object(), "pornhub", browser=True, browser_name="Firefox")
            browsers.chrome.assert_not_called()
            with self.assertRaises(OSError):
                await login_account(object(), "pornhub", browser=True)
            browsers.firefox.assert_called_once()
            browsers.chrome.assert_called_once()

    async def test_chromium_local_lists_remember_only_the_verified_browser(self):
        browsers = SimpleNamespace(chrome=Mock(return_value=[cookie("one", ".xnxx.com")]),
                                   brave=Mock(return_value=[cookie("two", ".xnxx.com")]))
        with (patch.dict(sys.modules, {"browser_cookie3": browsers}),
              patch("src.shared.provider_accounts.connect_account_cookies", side_effect=[SessionExpired(), True]) as connect):
            self.assertTrue(await login_account(object(), "xnxx", browser=True))
        self.assertEqual([call.kwargs["browser_name"] for call in connect.await_args_list], ["chrome", "brave"])

    async def test_password_is_temporary_including_cancellation(self):
        client = SimpleNamespace(credentials={})
        for result in (True, False, OSError(), asyncio.CancelledError()):
            async def submit():
                self.assertEqual(client.credentials, {"email": "user@example.test", "password": "fixture"})
                if isinstance(result, BaseException):
                    raise result
                return result

            client.login = submit
            attempt = login_account(client, "pornhub", username=" user@example.test ", password="fixture")
            if isinstance(result, BaseException):
                with self.assertRaises(type(result)):
                    await attempt
            else:
                self.assertIs(await attempt, result)
            self.assertFalse(any(client.credentials.values()))

    async def test_cli_status_and_failed_relogin_leave_existing_session_alone(self):
        factory = Mock(side_effect=lambda core: SimpleNamespace(core=core, account=object(), logged=True))
        cores = [Mock(close=AsyncMock()) for _ in range(3)]
        pool = ClientPool(object(), core_factory=Mock(side_effect=cores), client_factories={"pornhub": factory})
        self.addAsyncCleanup(pool.close)
        service = AccountService(pool)
        for key in ACCOUNT_PROVIDERS:
            self.assertFalse(service.logged_in(key))
        self.assertIsNone(service.history_browser())
        factory.assert_not_called()
        original = pool.account_client("pornhub")
        with patch("src.cli.accounts.login_account", side_effect=[False, True]):
            self.assertFalse(await service.login("PornHub"))
            self.assertIs(pool.existing_account_client("pornhub"), original)
            cores[0].close.assert_not_awaited()
            cores[1].close.assert_awaited_once()
            self.assertTrue(await service.login("PornHub"))
            cores[0].close.assert_awaited_once()
            self.assertTrue(service.logged_in("PornHub"))
            cores[2].close.assert_not_awaited()


class AccountCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_methods_stream_all_pages_unless_explicitly_limited(self):
        async def rows():
            yield "first"
            yield "last"

        for provider, source, method in (
            ("pornhub", "history", "get_history"),
            ("xhamster", "liked", "get_liked_videos"),
            ("xvideos", "history", "get_recommended_videos"),
            ("redgifs", "liked_gifs", "get_favorites"),
            ("redtube", "history", "get_history"),
            ("youporn", "favorites", "get_favorites"),
        ):
            if provider not in ACCOUNT_PROVIDERS:
                continue
            with self.subTest(provider=provider):
                client = SimpleNamespace(logged=True, account=Mock())
                pool = Mock()
                pool.existing_account_client.return_value = client
                service = AccountService(pool)
                native = getattr(client.account, method)
                for pages, expected in ((None, "all"), (2, 2)):
                    native.return_value = rows()
                    stream, _ = service.collection(provider, source, pages=pages)
                    self.assertEqual([entry async for entry in stream], ["first", "last"])
                    self.assertEqual(native.call_args.kwargs["pages"], expected)
                    config = native.call_args.kwargs["iterator_config"]
                    self.assertEqual(config._page_request_method, "POST" if provider == "xvideos" else "GET")
                    self.assertEqual(config.load_specific_sources, ())

    def test_local_ids_and_playlist_validation(self):
        client = SimpleNamespace(account=Mock())
        pool = Mock()
        pool.existing_account_client.return_value = client
        service = AccountService(pool)
        service.collection("youjizz", "history", history_ids="fixture")
        self.assertEqual(client.account.get_history.call_args.kwargs["history_ids"], "fixture")
        service.collection("xnxx", "liked", video_ids="fixture")
        self.assertEqual(client.account.get_liked_videos.call_args.kwargs["video_ids"], "fixture")
        with self.assertRaises(ValueError):
            service.collection("xhamster", "playlist", "https://example.test/my/playlists/fixture")
        client.account.get_account_playlist.assert_not_called()

    async def test_account_verification_requires_consistent_site_evidence(self):
        from src.shared.provider_accounts import SessionUnconfirmed, verify_account_session

        client = SimpleNamespace(core=SimpleNamespace(fetch_text=AsyncMock()))
        for provider, html in (
            ("xvideos", '{"is_logged":true,"is_logged":false}'),
            ("xhamster", '<a href="https://other.invalid/logout">Sign out</a>'),
            ("pornhub", '<a href="/logout"></a><div class="profileData">'
                        '<a class="username" href="/users/name%2Fvideos"></a></div>'),
        ):
            client.core.fetch_text.return_value = html
            with self.subTest(provider=provider), self.assertRaises(SessionUnconfirmed):
                await verify_account_session(client, provider)

    def test_account_input_is_unambiguous(self):
        from src.shared.provider_accounts import parse_cookie_header, valid_xhamster_playlist_url

        self.assertTrue(valid_xhamster_playlist_url("https://xhamster.com/my/playlists/123"))
        for url in ("https://[bad", "https://@xhamster.com/my/playlists/123",
                    "https://xhamster.com:999/my/playlists/123", "https://xhamster.com/my/playlists/%2e%2e"):
            self.assertFalse(valid_xhamster_playlist_url(url))
        self.assertEqual(parse_cookie_header("Cookie: a=1; b=x=="), {"a": "1", "b": "x=="})
        for header in ("a=one; a=two", "a=one\x00", "Cookie:\r\na=one"):
            with self.assertRaises(ValueError):
                parse_cookie_header(header)

    def test_account_fetch_requires_only_selected_method(self):
        from src.shared.provider_accounts import account_videos

        account = SimpleNamespace(get_history=Mock(return_value="history"))
        self.assertEqual(account_videos("xnxx", account, "history")[0], "history")

    def test_unloaded_account_name_falls_back_to_listed_title(self):
        from src.shared.provider_accounts import account_list_name

        class Collection:
            title = "Fixture"

            def is_field_loaded(self, name):
                return name == "title"

            @property
            def name(self):
                raise AssertionError("Unexpected account detail request")

        self.assertEqual(account_list_name(Collection()), "Fixture")
