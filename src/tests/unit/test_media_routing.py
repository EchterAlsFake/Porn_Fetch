"""Privacy boundaries at the curl session, including raw streaming calls."""
import asyncio
import os
import socket
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from base_api.modules.errors import RateLimitError
from curl_cffi import CurlError
from curl_cffi.const import CurlOpt
from curl_cffi.requests import AsyncSession

from src.cli.settings import CliSettings
from src.shared.errors import SNILeak
from src.shared.media_limits import HostCooldowns
from src.shared.media_redirects import download_origin
from src.shared.media_routing import FAIL_CLOSED_PROXY
from src.shared.route_guard import RouteGuard
from src.shared.service_transport import ServiceFetcher, ServicePolicy, TorServiceFailure
from src.shared.tor_runtime import TorRuntime, TorUnavailable
from src.shared.tor_transport import MediaCore
from src.shared.transfer_activity import Activity, observe

ORIGIN = "https://provider.invalid/page"
TOR = "socks5h://127.0.0.1:9050"


class MediaPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_revocation_after_headers_closes_unclaimed_stream(self):
        config = CliSettings().to_runtime_config()
        config.route_guard = guard = RouteGuard()
        response = SimpleNamespace(quit_now=asyncio.Event(), aclose=AsyncMock())

        async def send(*args, **kwargs):
            guard.revoke()
            return response

        counts = Activity()
        with patch.object(AsyncSession, "request", send), observe(counts):
            async with MediaCore(config) as core:
                with self.assertRaises(SNILeak):
                    await core.session.get(ORIGIN, stream=True)
        self.assertTrue(response.quit_now.is_set())
        response.aclose.assert_awaited_once()
        self.assertEqual(counts, Activity(started=1, finished=1))

    async def test_stream_close_failure_does_not_hide_rate_limit(self):
        response = SimpleNamespace(status_code=429, headers={"Retry-After": "600"},
                                   quit_now=asyncio.Event(), aclose=AsyncMock(side_effect=OSError("closed")))
        with patch.object(AsyncSession, "request", AsyncMock(return_value=response)) as send:
            async with MediaCore(CliSettings().to_runtime_config()) as core:
                for url in (ORIGIN, "https://provider.invalid./other"):
                    with self.assertRaises(RateLimitError):
                        await core.session.get(url, stream=True)
        self.assertTrue(response.quit_now.is_set())
        response.aclose.assert_awaited_once()
        send.assert_awaited_once()

    def test_overlapping_cooldowns_keep_longer_delay_and_expire_rotating_hosts(self):
        limits = HostCooldowns()
        with patch("src.shared.media_limits.time") as clock:
            clock.monotonic.return_value = 10
            for delay in ("600", "120"):
                response = SimpleNamespace(status_code=429, headers={"Retry-After": delay})
                with self.assertRaises(RateLimitError) as error:
                    limits.observe(ORIGIN, response, 10, MagicMock())
                self.assertEqual(error.exception.retry_after, 600)
            clock.monotonic.return_value = 611
            with self.assertRaises(RateLimitError):
                limits.observe("https://cdn.invalid/file", response, 10, MagicMock())
            self.assertEqual(set(limits._deadlines), {"cdn.invalid"})
            limits.check(ORIGIN)

    async def test_unavailable_proxy_cannot_fall_back_to_a_reachable_origin(self):
        reached = []

        async def origin(reader, writer):
            reached.append(True)
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(origin, "127.0.0.1", 0)
        url = f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}/"
        async with server:
            # macOS times out on a bound but unconnected TCP socket. Hold a
            # connection open so its client port stays reserved and refuses
            # new connections without racing another listener for a free port.
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                client = self.enterContext(socket.create_connection(listener.getsockname(), timeout=2))
                self.enterContext(listener.accept()[0])
            with patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"}):
                address = f"127.0.0.1:{client.getsockname()[1]}"
                manager = MagicMock()
                manager.ensure_ready.return_value = "socks5h://" + address
                for mode in ("tor_all", "https", "socks5"):
                    settings = CliSettings(trust_environment=True, request_attempts=1)
                    if mode == "tor_all":
                        settings.service_transport = mode
                    else:
                        settings.proxy = mode + "://" + address
                    with self.subTest(mode=mode):
                        async with MediaCore(settings.to_runtime_config(), manager=manager) as core:
                            with self.assertRaises(CurlError) as error:
                                await core.session.get(url, timeout=2, stream=True)
                            self.assertEqual(error.exception.code, 7)
                            self.assertFalse(reached)

    async def test_cli_requires_verified_ech_on_every_retry(self):
        settings = CliSettings(dns_over_https=False, require_ech=True, verify_ssl=False, trust_environment=True, http_version="v3")
        cfg = settings.to_runtime_config()
        self.assertTrue(cfg.verify_ssl)
        self.assertFalse(cfg.trust_env)
        self.assertFalse(settings.dns_over_https)
        self.assertEqual(cfg.dns_over_https, settings.doh_endpoint)
        async with MediaCore(cfg) as core, core.clone_for_retry(cfg) as renewed:
            for client in (core, renewed):
                options = client.session.curl_options
                self.assertEqual(options[CurlOpt.ECH], b"hard")
                self.assertNotIn(CurlOpt.DOH_URL, options)
                self.assertEqual(client.configuration.dns_over_https, settings.doh_endpoint)
                self.assertEqual(options[CurlOpt.PROTOCOLS_STR], b"https")
                self.assertEqual(options[CurlOpt.REDIR_PROTOCOLS_STR], b"https")
                self.assertEqual(options[CurlOpt.NOPROXY], b"")
                self.assertEqual(client.configuration.http_version, "v2")

    async def test_required_ech_refuses_cleartext_in_curl(self):
        cfg = CliSettings(require_ech=True, request_attempts=1).to_runtime_config()
        with self.assertRaises(SNILeak):
            async with MediaCore(cfg) as core:
                await core.session.get("http://127.0.0.1:1/", verify=False, timeout=1)

    async def test_required_ech_rechecks_each_redirect_including_streams(self):
        cfg = CliSettings(require_ech=True).to_runtime_config()
        edge = "https://cdn.invalid/file"
        redirect = SimpleNamespace(is_redirect=True, url=ORIGIN, redirect_url=edge,
                                   quit_now=threading.Event(), aclose=AsyncMock())
        with patch.object(AsyncSession, "request", autospec=True) as send:
            send.side_effect = [redirect, CurlError("No ECH record", 35)]
            async with MediaCore(cfg) as core:
                with self.assertRaises(SNILeak):
                    await core.session.get(ORIGIN, stream=True, allow_redirects=True)
            self.assertTrue(redirect.quit_now.is_set())
            redirect.aclose.assert_awaited_once()
            self.assertEqual(send.await_count, 2)
            for call, url in zip(send.await_args_list, (ORIGIN, edge), strict=True):
                client, method, dest = call.args
                self.assertEqual((method, dest), ("GET", url))
                self.assertFalse(call.kwargs["allow_redirects"])
                self.assertEqual(client.curl_options[CurlOpt.FOLLOWLOCATION], 0)
                self.assertEqual(client.curl_options[CurlOpt.ECH], b"hard")

    async def test_redirects_respect_caller_limits_and_block_unsafe_replays(self):
        cfg = CliSettings(require_ech=True).to_runtime_config()
        redirect = SimpleNamespace(is_redirect=True, url=ORIGIN, redirect_url=ORIGIN)
        with patch.object(AsyncSession, "request", new_callable=AsyncMock, return_value=redirect) as send:
            async with MediaCore(cfg) as core:
                self.assertIs(await core.session.get(ORIGIN, allow_redirects=False), redirect)
                with self.assertRaises(SNILeak):
                    await core.session.get(ORIGIN, max_redirects=1)
                with self.assertRaises(SNILeak):
                    await core.session.post(ORIGIN, data={"example": "test"})
                for url in ("http://cdn.invalid/", "https://user@cdn.invalid/", "file:///test",
                            "https://cdn.invalid:bad/", "https://[broken/"):
                    redirect.redirect_url = url
                    with self.assertRaises(SNILeak):
                        await core.session.get(ORIGIN)
                self.assertEqual(send.await_count, 9)

    async def test_cross_origin_ranges_and_segments_do_not_inherit_credentials(self):
        edge = "https://cdn.invalid/file"
        redirect = SimpleNamespace(is_redirect=True, url=ORIGIN, redirect_url=edge)
        for required in (False, True):
            cfg = CliSettings(require_ech=required).to_runtime_config()
            with patch.object(AsyncSession, "request", autospec=True) as send:
                send.side_effect = [redirect, *(SimpleNamespace(url=edge) for _ in range(3))]
                async with MediaCore(cfg) as core:
                    core.session.headers.update({"Authorization": "test"})
                    core.session.cookies.set("example", "private")
                    with download_origin(core, ORIGIN):
                        await core.session.head(ORIGIN, params={"key": "private"})
                        # The raw downloader reuses the HEAD response URL for each range.
                        await core.session.get(edge, headers={"Range": "bytes=0-5", "Accept-Encoding": "identity"})
                        await core.session.get(edge, cookies={"token": "private"}, headers={"X-Secret": "private"})
                    first, probe, chunk, segment = send.await_args_list
                    self.assertIs(first.args[0], core.session)
                    for call in (probe, chunk, segment):
                        self.assertIsNot(call.args[0], core.session)
                        self.assertFalse(call.args[0].cookies)
                        self.assertNotIn("authorization", call.args[0].headers)
                        self.assertNotIn("cookies", call.kwargs)
                        self.assertNotIn("params", call.kwargs)
                        self.assertNotIn("x-secret", call.kwargs["headers"])
                    self.assertEqual(chunk.kwargs["headers"], {"range": "bytes=0-5", "accept-encoding": "identity"})
                self.assertTrue(chunk.args[0]._closed)

    async def test_required_ech_prevents_custom_proxy_or_plain_resolver(self):
        with self.assertRaisesRegex(ValueError, "doh_endpoint"):
            CliSettings(require_ech=True, doh_endpoint="http://resolver.invalid").to_runtime_config()
        # Exercise the request-time guard too, even if a runtime is modified after validation.
        for proxy in ("https://proxy.invalid:443", ""):
            cfg = CliSettings(require_ech=True, proxy=proxy).to_runtime_config()
            if not proxy:
                cfg.dns_over_https = "http://resolver.invalid"
            with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
                with self.assertRaises(SNILeak):
                    async with MediaCore(cfg) as core:
                        await core.session.get(ORIGIN)
                send.assert_not_awaited()

    async def test_pending_migration_and_stale_settings_stop_before_curl(self):
        for settings in (dict(proxy="https://new.invalid:8080"), dict(network_choice_pending=True),
                         dict(require_ech=True), dict(proxy=FAIL_CLOSED_PROXY)):
            cfg = CliSettings().to_runtime_config()
            if settings.get("proxy") == FAIL_CLOSED_PROXY:
                cfg.proxy = FAIL_CLOSED_PROXY
            with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
                async with MediaCore(cfg, settings=SimpleNamespace(**settings)) as core:
                    with self.assertRaises(SNILeak):
                        await core.session.get(ORIGIN, stream=True)
                send.assert_not_awaited()

    async def test_pending_refresh_blocks_stale_dns_interface_and_environment_on_new_requests(self):
        for key, changed in (("dns_over_https", True), ("trust_environment", False), ("interface", "lo")):
            saved = CliSettings(dns_over_https=False, trust_environment=True)
            config = saved.to_runtime_config()
            with self.subTest(key=key), patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
                async with MediaCore(config, settings=saved) as client:
                    setattr(saved, key, changed)
                    async with client.clone_for_retry(config) as retry:
                        for core in (client, retry):
                            with self.assertRaises(SNILeak):
                                await core.session.get(ORIGIN)
                send.assert_not_awaited()

    async def test_remote_proxy_keeps_destination_dns_remote_and_cannot_be_bypassed(self):
        for scheme in ("https", "http", "socks5h", "socks4a"):
            proxy = scheme + "://127.0.0.1:4555"
            cfg = CliSettings(proxy=proxy, dns_over_https=True, trust_environment=True,
                              encrypted_client_hello=True, http_version="v3").to_runtime_config()
            with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
                async with MediaCore(cfg) as core:
                    await core.session.get(ORIGIN, proxy="", proxies={"https": ""}, http_version="v3")
                    self.assertFalse(core.session.trust_env)
                    self.assertNotIn(CurlOpt.DOH_URL, core.session.curl_options)
                    self.assertEqual(core.session.curl_options[CurlOpt.ECH], b"false")
                    self.assertEqual(core.session.curl_options[CurlOpt.NOPROXY], b"")
                assert send.await_args is not None
                self.assertNotIn("proxies", send.await_args.kwargs)
                self.assertEqual(send.await_args.kwargs["proxy"], proxy)
                self.assertEqual(send.await_args.kwargs["http_version"], "v2")

    @patch("src.shared.network_policy.uses_cares", return_value=True)
    async def test_single_stack_socks_proxy_retains_doh(self, _):
        cfg = CliSettings(proxy="socks5://127.0.0.1:41111", dns_over_https=True).to_runtime_config()
        for routes, family in (([False], 1), ([True, False], 2)):
            with self.subTest(family=family), patch("src.shared.media_routing.has_ip_route", side_effect=routes), \
                    patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
                async with MediaCore(cfg) as core:
                    await core.session.get(ORIGIN)
                    self.assertEqual(core.session.curl_options[CurlOpt.IPRESOLVE], family)
                    self.assertNotIn(CurlOpt.DOH_URL, core.session.curl_options)
                    assert send.await_args is not None
                    self.assertRegex(send.await_args.kwargs["dns"], r"^127\.0\.0\.1:\d+$")
                    self.assertEqual(core.session.curl_options[CurlOpt.ECH], b"true")
                    self.assertEqual(send.await_args.kwargs["proxy"], cfg.proxy)

    @patch("src.shared.network_policy.uses_cares", return_value=True)
    async def test_fallback_does_not_weaken_required_ech(self, _):
        cfg = CliSettings(require_ech=True).to_runtime_config()
        cfg.fallback_dns = "https://dns.quad9.net/dns-query"
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            send.side_effect = [CurlError("DNS unavailable", 6), SimpleNamespace(url=ORIGIN)]
            async with MediaCore(cfg) as core:
                await core.session.get(ORIGIN)
                options = core._dns_fallback_core.session.curl_options
                self.assertNotIn(CurlOpt.DOH_URL, options)
                self.assertEqual(core._dns_fallback_core.configuration.dns_over_https, cfg.fallback_dns)
                self.assertNotEqual(send.await_args_list[0].kwargs["dns"], send.await_args_list[1].kwargs["dns"])
                self.assertEqual(options[CurlOpt.ECH], b"hard")
                self.assertEqual(send.await_count, 2)

    @patch("src.shared.network_policy.uses_cares", return_value=False)
    async def test_threaded_resolver_uses_applied_privacy_without_a_fallback(self, _):
        cfg = CliSettings().to_runtime_config()
        with patch.dict(os.environ, {}, clear=True), patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            send.side_effect = CurlError("DNS unavailable", 6)
            async with MediaCore(cfg) as core:
                with self.assertRaises(CurlError):
                    await core.session.get(ORIGIN)
                self.assertEqual(core.session.curl_options[CurlOpt.RESOLVE],
                                 [b"doh.applied-privacy.net:443:146.255.56.98,[2a02:1b8:10:234::2]"])
                assert send.await_args is not None
                self.assertEqual(send.await_args.kwargs["doh_url"], "https://doh.applied-privacy.net/query")
                self.assertEqual(send.await_count, 1)
                self.assertIsNone(core._dns_fallback_core)

    @patch("src.shared.network_policy.uses_cares", return_value=False)
    async def test_threaded_resolver_pins_primary_and_fallback_for_native_doh(self, _):
        cfg = CliSettings(require_ech=True, doh_endpoint="https://resolver.invalid/dns-query#192.0.2.1").to_runtime_config()
        cfg.fallback_dns = "https://dns.quad9.net/dns-query"
        with patch.dict(os.environ, {}, clear=True), patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            send.side_effect = [CurlError("DNS unavailable", 6), SimpleNamespace(url=ORIGIN)]
            async with MediaCore(cfg) as core:
                await core.session.get(ORIGIN)
                self.assertEqual(core.session.curl_options[CurlOpt.RESOLVE], [b"resolver.invalid:443:192.0.2.1"])
                self.assertEqual(send.await_args_list[0].kwargs["doh_url"], "https://resolver.invalid/dns-query")
                self.assertEqual(send.await_args_list[1].kwargs["doh_url"], cfg.fallback_dns)
                options = core._dns_fallback_core.session.curl_options
                self.assertIn(b"dns.quad9.net:443:9.9.9.9", options[CurlOpt.RESOLVE][0])
                self.assertEqual(options[CurlOpt.ECH], b"hard")

    @patch("src.shared.network_policy.uses_cares", return_value=False)
    async def test_threaded_resolver_conflicts_stop_before_curl(self, _):
        for preferences, env in (
            ({"interface": "phone0"}, {}),
            ({"proxy": "socks5://127.0.0.1:8080"}, {}),
            ({}, {"HTTPS_PROXY": "http://127.0.0.1:9"}),
            ({"trust_environment": True}, {"all_proxy": "https://unresolved.invalid:443"}),
        ):
            cfg = CliSettings(**preferences).to_runtime_config()
            with (self.subTest(preferences=preferences, env=env), patch.dict(os.environ, env, clear=True),
                  patch.object(AsyncSession, "request", new_callable=AsyncMock) as send):
                async with MediaCore(cfg) as core:
                    with self.assertRaises(SNILeak):
                        await core.session.get(ORIGIN)
                send.assert_not_awaited()

    async def test_tor_overrides_media_preferences_and_isolates_sessions(self):
        cfg = CliSettings(service_transport="tor_all", require_ech=True, trust_environment=True,
                          proxy="https://proxy.invalid", proxy_auth="user:pass", verify_ssl=False).to_runtime_config()
        self.assertIsNone(cfg.dns_over_https)
        self.assertFalse(cfg.require_ech)
        manager = MagicMock()
        manager.ensure_ready.return_value = TOR
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            async with MediaCore(cfg, manager=manager) as core, core.clone_for_retry(cfg) as retry, \
                    MediaCore(cfg, manager=manager) as other:
                for client in (core, retry, other):
                    await client.session.get(ORIGIN, proxy="", verify=False, proxy_auth=("wrong", "pass"))
                    assert send.await_args is not None
                    self.assertTrue(send.await_args.kwargs["verify"])
                    self.assertEqual(send.await_args.kwargs["proxy"], TOR)
                    self.assertEqual(client.session.curl_options[CurlOpt.ECH], b"false")
                first, second, third = [call.kwargs["proxy_auth"] for call in send.await_args_list]
                self.assertEqual(first, second)
                self.assertNotEqual(first, third)
                self.assertNotIn("pass", first)
                cfg.service_transport = "direct"
                with self.assertRaises(TorUnavailable):
                    await core.session.get(ORIGIN)
                self.assertEqual(send.await_count, 3)

    async def test_invalid_or_empty_runtime_proxy_never_reaches_network(self):
        manager = MagicMock()
        cfg = CliSettings(service_transport="tor_all").to_runtime_config()
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            async with MediaCore(cfg, manager=manager) as core:
                for invalid in ("", None, "socks5://127.0.0.1:8080", TOR + "/path",
                                "socks5h://192.0.2.1:9050", "socks5h://127.0.0.1:65536"):
                    manager.ensure_ready.return_value = invalid
                    with self.assertRaises(TorUnavailable):
                        await core.session.get(ORIGIN)
                    with self.assertRaises(TorServiceFailure):
                        ServicePolicy(cfg, manager=manager).route("https://api.pornfetch.to/")
            send.assert_not_awaited()


class TorLifecycleTests(unittest.TestCase):
    def test_network_change_never_reuses_old_listener_or_reaps_its_replacement(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            binary = root / "tor"
            binary.touch()
            tor = TorRuntime(binary=binary, directory=root)
            first, second = MagicMock(), MagicMock()
            first.poll.return_value = second.poll.return_value = None
            replies = [f'PROGRESS=100 net/listeners/socks="127.0.0.1:{port}"' for port in (9050, 9051)]
            with patch("src.shared.tor_runtime.subprocess.Popen", side_effect=[first, second]), \
                    patch("src.shared.media_routing.has_ip_route", return_value=True), \
                    patch.object(tor, "_control", side_effect=replies):
                try:
                    self.assertEqual(tor.ensure_ready(), "socks5h://127.0.0.1:9050")
                    with patch("src.shared.tor_runtime.threading.Thread") as worker:
                        tor.network_changed()
                        worker.return_value.start.assert_called_once()
                    # The new request gets the lock before the deferred cleanup.
                    self.assertEqual(tor.ensure_ready(), "socks5h://127.0.0.1:9051")
                    first.terminate.assert_called_once()
                    delayed = worker.call_args.kwargs
                    delayed["target"](*delayed["args"])
                    self.assertEqual(tor.ensure_ready(), "socks5h://127.0.0.1:9051")
                    second.terminate.assert_not_called()
                finally:
                    tor.stop()
            second.terminate.assert_called_once()

    def test_partial_update_retry_cannot_change_from_tor_to_direct(self):
        settings = SimpleNamespace(service_transport="tor_all")
        manager = MagicMock()
        manager.ensure_ready.return_value = TOR
        fetcher = ServiceFetcher(policy=ServicePolicy(settings, manager=manager))
        with patch("src.shared.service_transport.requests.Session") as factory, \
                patch("src.shared.service_transport.time.sleep") as sleep:
            stream = factory.return_value.__enter__.return_value.stream
            stream.side_effect = ConnectionError("disconnected")
            sleep.side_effect = lambda _: setattr(settings, "service_transport", "direct")
            with self.assertRaises(TorUnavailable):
                list(fetcher._fetch("https://api.pornfetch.to/update"))
            stream.assert_called_once()

    def test_cancel_bootstrap_reaps_child_and_preserves_other_control_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            binary = root / "tor"
            binary.touch()
            existing = root / "control-port"
            existing.write_text("unrelated")
            tor = TorRuntime(binary=binary, directory=root, bootstrap_timeout=10)
            checking = threading.Event()
            child = MagicMock()
            child.poll.return_value = None
            def waiting(_):
                checking.set()
                raise FileNotFoundError
            with patch("src.shared.tor_runtime.subprocess.Popen", return_value=child) as launch, \
                    patch("src.shared.media_routing.has_ip_route", side_effect=[False, True]), \
                    patch.object(tor, "_control", side_effect=waiting):
                with ThreadPoolExecutor(max_workers=1) as executor:
                    startup = executor.submit(tor.ensure_ready)
                    self.assertTrue(checking.wait(timeout=2))
                    tor.stop()
                    with self.assertRaises(TorUnavailable):
                        startup.result(timeout=2)
                child.terminate.assert_called_once()
                self.assertEqual(existing.read_text(), "unrelated")
                self.assertEqual(tor.state, "stopped")
                options = launch.call_args.args[0]
                self.assertEqual(options[options.index("--SafeSocks") + 1], "1")
                self.assertEqual(options[options.index("--ClientUseIPv4") + 1], "0")
                self.assertEqual(options[options.index("--ClientUseIPv6") + 1], "1")
                self.assertFalse(Path(options[options.index("--ControlPortWriteToFile")+1]).parent.exists())
