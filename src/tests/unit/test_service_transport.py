"""No Tor-enabled service request may escape through a direct connection."""
import asyncio
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from curl_cffi import CurlError
from curl_cffi.requests import AsyncSession

from src.licensing.transport import LicensingCore
from src.shared.errors import SNILeak
from src.shared.service_transport import (
    ONION_ORIGIN,
    ServiceCore,
    ServiceFetcher,
    ServicePolicy,
    TorServiceFailure,
    _write_chunk,
    service_mode,
)
from src.shared.tor_runtime import TorBinaryMissing, TorRuntime, TorUnavailable


class RoutingTests(unittest.TestCase):
    def test_service_routes(self):
        self.assertEqual(service_mode(SimpleNamespace(service_transport="tor")), "tor")
        manager = MagicMock()
        manager.ensure_ready.return_value = "socks5h://127.0.0.1:12345"
        policy = ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager)
        url, proxy = policy.route("https://licenses.pornfetch.to/v1/accounts/demo/machines")
        self.assertEqual(url, ONION_ORIGIN + "/licensing/v1/accounts/demo/machines")
        self.assertEqual(proxy, manager.ensure_ready.return_value)
        self.assertEqual(policy.route("https://api.pornfetch.to/repo/cli/metadata/root.json")[0],
                         ONION_ORIGIN + "/repo/cli/metadata/root.json")
        with self.assertRaises(TorUnavailable):
            policy.route("https://github.com/example/update")
        with self.assertRaises(ValueError):
            ServicePolicy().route("http://licenses.pornfetch.to/v1/")

    def test_failed_bootstrap_never_starts_a_download(self):
        manager = MagicMock()
        manager.ensure_ready.side_effect = TorUnavailable("offline")
        policy = ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager)
        with patch("src.shared.service_transport.requests.Session") as session, \
             patch("src.shared.service_transport.failure_listener") as notice:
            with self.assertRaises(TorUnavailable):
                list(ServiceFetcher(policy=policy)._fetch("https://pornfetch.to/repo/android/metadata/root.json"))
            session.assert_not_called()
            self.assertIn("Tor could not start or connect", notice.call_args.args[0])

    def test_missing_binary_keeps_actionable_reason_in_service_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            manager = TorRuntime(binary=Path(temporary) / "missing-tor")
            policy = ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager)
            with patch("src.shared.service_transport.failure_listener") as notice, \
                 patch("src.shared.service_transport.requests.Session") as session:
                with self.assertRaises(TorServiceFailure) as raised:
                    list(ServiceFetcher(policy=policy)._fetch("https://api.pornfetch.to/update"))
            self.assertIsInstance(raised.exception.__cause__, TorBinaryMissing)
            self.assertIn("Tor executable could not be found", str(raised.exception))
            self.assertIn("PORNFETCH_TOR_BINARY", str(raised.exception))
            self.assertIn("No direct connection was attempted", str(raised.exception))
            self.assertEqual(notice.call_args.args[0], str(raised.exception))
            self.assertEqual(policy.last_failure, str(raised.exception))
            session.assert_not_called()

    def test_denied_tor_launch_is_actionable_and_never_uses_direct_transport(self):
        from src.shared.route_guard import ProtectedTransfer, interrupted

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "Tor Prüfung"
            root.mkdir()
            binary = root / "tor.exe"
            binary.touch()
            manager = TorRuntime(binary=binary, directory=root)
            policy = ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager)
            with (patch("src.shared.tor_runtime.subprocess.Popen", side_effect=PermissionError("private path")),
                  patch("src.shared.service_transport.requests.Session") as session):
                with self.assertRaises(TorServiceFailure) as raised:
                    list(ServiceFetcher(policy=policy)._fetch("https://api.pornfetch.to/update"))
                session.assert_not_called()
                self.assertIn("could not launch", str(raised.exception))
                self.assertNotIn("private path", str(raised.exception))
                transfer = ProtectedTransfer(None)
                with transfer.attempt():
                    with self.assertRaises(TorUnavailable) as failure:
                        manager.ensure_ready()
                    interrupted(failure.exception)
                    self.assertFalse(transfer.offline)
            self.assertEqual(manager.state, "error")
            self.assertIsNone(manager.process)
            self.assertIsNone(manager.proxy)
            self.assertFalse(list(root.glob("control-*")))

    def test_sync_update_stream_failure_notifies_before_tuf_wraps_it(self):
        manager = MagicMock()
        manager.ensure_ready.return_value = "socks5h://127.0.0.1:12345"
        policy = ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager)

        def chunks(**_kwargs):
            yield b"partial update"
            raise ConnectionError("dropped")

        @contextmanager
        def stream(*_args, **_kwargs):
            self.assertEqual(_kwargs["timeout"], (90, 30))
            start = int(_kwargs.get("headers", {}).get("Range", "bytes=0-")[6:-1])
            yield SimpleNamespace(status_code=206 if start else 200, iter_content=chunks,
                                  headers={"Content-Range": f"bytes {start}-99/100"})

        with patch("src.shared.service_transport.requests.Session") as session, \
             patch("src.shared.service_transport.time.sleep"), \
             patch("src.shared.service_transport.failure_listener") as notice:
            session.return_value.__enter__.return_value.stream = stream
            with self.assertRaises(TorServiceFailure):
                list(ServiceFetcher(policy=policy)._fetch("https://pornfetch.to/repo/android/targets/update.apk"))
            notice.assert_called_once()
            self.assertIn("could not be reached through Tor", notice.call_args.args[0])

    def test_update_stream_resumes_without_repeating_bytes_and_keeps_tuf_verification(self):
        from tuf.api.metadata import TargetFile

        calls = []
        chunks_seen = []

        def interrupted(**_kwargs):
            yield b"first"
            raise ConnectionError("stream reset")

        @contextmanager
        def stream(*args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                yield SimpleNamespace(status_code=200, iter_content=interrupted)
            else:
                yield SimpleNamespace(status_code=206, headers={"Content-Range": "bytes 5-8/9"},
                                      iter_content=lambda **_: iter([b"last"]))

        fetcher = ServiceFetcher()
        fetcher.on_chunk = chunks_seen.append
        with patch("src.shared.service_transport.requests.Session") as session, \
             patch("src.shared.service_transport.time.sleep"):
            session.return_value.__enter__.return_value.stream = stream
            data = b"".join(fetcher._fetch("https://api.pornfetch.to/repo/cli/targets/update.zip"))
        self.assertEqual(data, b"firstlast")
        TargetFile.from_data("update.zip", b"firstlast").verify_length_and_hashes(data)
        self.assertEqual(calls[1]["headers"]["Range"], "bytes=5-")
        self.assertTrue(all(call["timeout"] == (15, 30) for call in calls))
        self.assertEqual([options["http_version"] for options in calls], ["v1", "v1"])
        self.assertEqual(sum(chunks_seen), len(data))
        self.assertTrue(all(options["proxy"] == "" for options in calls))

    def test_tor_control_requires_a_complete_status_reply(self):
        with tempfile.TemporaryDirectory() as temporary, patch("socket.create_connection") as connect:
            root = Path(temporary)
            (root / "control-port").write_text("PORT=127.0.0.1:12345")
            (root / "control_auth_cookie").write_bytes(bytes(32))
            recv = connect.return_value.__enter__.return_value.recv
            partial = (b'250 OK\r\n250-status/bootstrap-phase=NOTICE BOOTSTRAP PROGRESS=100\r\n'
                       b'250-net/listeners/socks="127.0.0.1:40001"\r\n')
            recv.side_effect = [partial, b""]
            with self.assertRaises(TorUnavailable):
                TorRuntime()._control(root)
            recv.side_effect = [partial, b"250 OK\r\n", b""]
            self.assertIn("PROGRESS=100", TorRuntime()._control(root))

    def test_missing_runtime_and_owned_process_cleanup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = TorRuntime(binary=root / "missing", directory=root / "data")
            with patch("src.shared.tor_runtime.subprocess.Popen") as launch:
                with self.assertRaises(TorBinaryMissing):
                    runtime.ensure_ready()
                self.assertEqual(runtime.state, "missing")
                launch.assert_not_called()
            binary = root / "tor"
            binary.touch()
            process = MagicMock()
            process.poll.return_value = None
            runtime = TorRuntime(binary=binary, directory=root / "data")
            with patch("src.shared.tor_runtime.subprocess.Popen", return_value=process), \
                 patch.object(runtime, "_control", return_value='250 OK\n250-status/bootstrap-phase=NOTICE BOOTSTRAP PROGRESS=100\n250-net/listeners/socks="127.0.0.1:40001"\n250 OK'):
                self.assertEqual(runtime.ensure_ready(), "socks5h://127.0.0.1:40001")
                runtime.stop()
                process.terminate.assert_called_once()


class LicenseRoutingTests(unittest.IsolatedAsyncioTestCase):
    url = "https://licenses.pornfetch.to/v1/accounts/demo/machines"
    primary = "https://127.0.0.1:8001/dns-query"
    backup = "https://127.0.0.1:8002/dns-query"

    def setUp(self):
        self.settings = SimpleNamespace(service_transport="direct", dns_over_https=True,
                                        dns_server=self.primary, fallback_dns=self.backup)

    @patch.dict("os.environ", {}, clear=True)
    @patch("src.shared.network_policy.uses_cares", return_value=False)
    async def test_only_resolver_changes_and_denial_is_returned(self, _):
        denied = SimpleNamespace(status_code=403)
        with patch.object(AsyncSession, "request", side_effect=[CurlError("DNS", 6), denied]) as send:
            async with LicensingCore(self.settings) as client:
                response = await client.request(self.url, method="POST", headers={"Authorization": "License demo"},
                                                json_data={"demo": True}, timeout=(5, 20))
            self.assertIs(response, denied)
            first, second = [call.kwargs.copy() for call in send.await_args_list]
            self.assertEqual(first.pop("doh_url"), self.primary)
            self.assertEqual(second.pop("doh_url"), self.backup)
            self.assertEqual(first, second)
            self.assertTrue(second["verify"])
            self.assertFalse(second["allow_redirects"])

    @patch("src.shared.network_policy.uses_cares", return_value=True)
    async def test_only_local_doh_resolution_errors_can_retry(self, _):
        for code, changes in (
            (7, {}), (28, {}), (60, {}), (6, {"fallback_dns": ""}), (6, {"fallback_dns": self.primary}),
            (6, {"dns_over_https": False}), (6, {"proxy": "socks5h://proxy.invalid:9050"}),
        ):
            settings = SimpleNamespace(**(vars(self.settings) | changes))
            with (self.subTest(code=code, changes=changes),
                  patch.object(AsyncSession, "request", side_effect=CurlError("failed", code)) as send):
                async with LicensingCore(settings) as client:
                    with self.assertRaises(CurlError):
                        await client.request(self.url, method="POST")
                send.assert_awaited_once()

    async def test_tor_dns_failure_never_uses_local_resolvers(self):
        from curl_cffi.requests.exceptions import DNSError

        self.settings.service_transport = "tor"
        manager = MagicMock()
        manager.ensure_ready.return_value = "socks5h://127.0.0.1:9050"
        with (patch.object(AsyncSession, "request", side_effect=DNSError("DNS", 6)) as send,
              patch("src.shared.service_transport.failure_listener")):
            async with LicensingCore(policy=ServicePolicy(self.settings, manager=manager)) as client:
                with self.assertRaises(TorServiceFailure):
                    await client.request(self.url)
            send.assert_awaited_once()
            assert send.await_args is not None
            self.assertEqual(send.await_args.kwargs["proxy"], manager.ensure_ready.return_value)
            self.assertNotIn("dns", send.await_args.kwargs)
            self.assertNotIn("doh_url", send.await_args.kwargs)

    @patch("src.shared.network_policy.uses_cares", return_value=True)
    async def test_disabled_during_lookup_stops_fallback(self, _):
        async def disable(**kwargs):
            self.settings.fallback_dns = ""
            raise CurlError("DNS", 6)

        with patch.object(AsyncSession, "request", side_effect=disable) as send:
            async with LicensingCore(self.settings) as client:
                with self.assertRaises(SNILeak):
                    await client.request(self.url, method="POST")
            send.assert_awaited_once()


class AsyncRoutingTests(unittest.IsolatedAsyncioTestCase):
    def test_short_writes_preserve_all_bytes(self):
        destination = MagicMock()
        destination.write.side_effect = [2, 1, 3]
        _write_chunk(destination, b"update")
        self.assertEqual([bytes(call.args[0]) for call in destination.write.call_args_list],
                         [b"update", b"date", b"ate"])

    async def test_cancel_waits_for_off_thread_verification_before_deleting_file(self):
        started = threading.Event()
        release = threading.Event()
        loop_thread = threading.get_ident()
        payload = b"X" * (1024 * 1024 + 1)

        def verify(source):
            self.assertNotEqual(threading.get_ident(), loop_thread)
            self.assertEqual(source.read(), payload)
            started.set()
            release.wait(3)

        async def chunks(**kwargs):
            yield payload[:-1]
            yield payload[-1:]

        @asynccontextmanager
        async def stream(*args, **kwargs):
            yield SimpleNamespace(status_code=200, aiter_content=chunks)

        core = ServiceCore(policy=ServicePolicy(SimpleNamespace(service_transport="direct")))
        target = SimpleNamespace(length=len(payload), verify_length_and_hashes=verify)
        with (tempfile.TemporaryDirectory() as temp, patch.object(core, "initialize_session"),
              patch.object(core, "session", SimpleNamespace(stream=stream))):
            path = Path(temp) / "archive"
            task = asyncio.create_task(core.download_verified("https://api.pornfetch.to/repo/file", target, path))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                self.assertFalse(path.exists())
                self.assertEqual(len(list(path.parent.glob(".update-*"))), 1)
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertFalse(path.exists())
            self.assertEqual(list(path.parent.iterdir()), [])

    async def test_failed_update_leaves_previous_file_untouched(self):
        @asynccontextmanager
        async def stream(*args, **kwargs):
            yield SimpleNamespace(status_code=404)

        core = ServiceCore()
        with (tempfile.TemporaryDirectory() as temp, patch.object(core, "initialize_session"),
              patch.object(core, "session", SimpleNamespace(stream=stream))):
            path = Path(temp) / "archive"
            path.write_bytes(b"previous")
            with self.assertRaises(ValueError):
                await core.download_verified("https://api.pornfetch.to/repo/file", SimpleNamespace(length=100), path)
            self.assertEqual(path.read_bytes(), b"previous")
            self.assertEqual(list(path.parent.iterdir()), [path])

    @patch.dict("os.environ", {}, clear=True)
    @patch("src.shared.network_policy.uses_cares", return_value=False)
    async def test_service_dns_fallback_is_bounded_and_never_replays_redirects(self, _):
        settings = SimpleNamespace(service_transport="direct", dns_over_https=True,
                                   dns_server="https://127.0.0.1:8001/dns-query",
                                   fallback_dns="https://127.0.0.1:8002/dns-query")
        with patch.object(AsyncSession, "request", side_effect=CurlError("DNS", 6)) as send:
            async with ServiceCore(settings) as client:
                with self.assertRaises(CurlError):
                    await client.request("https://api.pornfetch.to/repo/release.json", allow_redirects=True)
            self.assertEqual([call.kwargs["doh_url"] for call in send.await_args_list],
                             [settings.dns_server, settings.fallback_dns])
            self.assertFalse(any(call.kwargs["allow_redirects"] for call in send.await_args_list))

    async def test_connect_failure_notifies_only_for_service_tor_route(self):
        for mode in ("tor", "direct"):
            with self.subTest(mode=mode):
                manager = MagicMock()
                manager.ensure_ready.return_value = "socks5h://127.0.0.1:12345"
                core = ServiceCore(policy=ServicePolicy(SimpleNamespace(service_transport=mode), manager=manager))
                core.session = SimpleNamespace(request=AsyncMock(side_effect=ConnectionError("unreachable")))
                with patch.object(core, "initialize_session"), \
                     patch("src.shared.service_transport.failure_listener") as notice:
                    with self.assertRaises(ConnectionError):
                        await core.request("https://licenses.pornfetch.to/v1/accounts/demo/machines")
                    self.assertEqual(notice.call_count, 1 if mode == "tor" else 0)
                    self.assertEqual(core.session.request.await_args.kwargs["timeout"],
                                     (90 if mode == "tor" else 30, 120))
                core.session = None
                await core.close()

    async def test_third_party_failure_does_not_raise_service_tor_notification(self):
        manager = MagicMock()
        core = ServiceCore(policy=ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager))
        with patch("src.shared.service_transport.failure_listener") as notice, \
             patch.object(core, "initialize_session") as initialize:
            with self.assertRaises(TorUnavailable):
                await core.request("https://video.example/video")
            initialize.assert_not_called()
            manager.ensure_ready.assert_not_called()
            notice.assert_not_called()
        await core.close()

    async def test_server_error_is_distinct_from_bootstrap_and_license_denial(self):
        manager = MagicMock()
        manager.ensure_ready.return_value = "socks5h://127.0.0.1:12345"
        core = ServiceCore(policy=ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager))
        core.session = SimpleNamespace(request=AsyncMock(return_value=SimpleNamespace(status_code=503)))
        with patch.object(core, "initialize_session"), \
             patch("src.shared.service_transport.failure_listener") as notice:
            response = await core.request("https://licenses.pornfetch.to/v1/accounts/demo/machines")
            self.assertEqual(response.status_code, 503)
            self.assertIn("Tor itself may still be connected", notice.call_args.args[0])
            notice.reset_mock()
            core.session.request.return_value.status_code = 403
            await core.request("https://licenses.pornfetch.to/v1/accounts/demo/machines", timeout=7)
            self.assertEqual(core.session.request.await_args.kwargs["timeout"], 7)
            notice.assert_not_called()
        core.session = None
        await core.close()

    async def test_interrupted_download_notifies_and_removes_partial_file(self):
        manager = MagicMock()
        manager.ensure_ready.return_value = "socks5h://127.0.0.1:12345"
        core = ServiceCore(policy=ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager))

        async def chunks(**_kwargs):
            yield b"partial update"
            raise ConnectionError("dropped")

        @asynccontextmanager
        async def stream(*_args, **_kwargs):
            self.assertEqual(_kwargs["timeout"], (90, 30))
            yield SimpleNamespace(status_code=200, aiter_content=chunks)

        core.session = SimpleNamespace(stream=stream)
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(core, "initialize_session"), \
             patch("src.shared.service_transport.failure_listener") as notice:
            path = Path(temporary) / "update"
            with self.assertRaises(TorServiceFailure):
                await core.download_verified("https://api.pornfetch.to/repo/payload.7z", SimpleNamespace(length=100), path)
            self.assertFalse(path.exists())
            notice.assert_called_once()
        core.session = None
        await core.close()

    async def test_license_offline_reason_keeps_tor_failure_explanation(self):
        from src.licensing.client import LicenseStatus
        from src.licensing.service import LicenseService
        policy = ServicePolicy(SimpleNamespace(service_transport="tor"))
        with patch("src.shared.service_transport.failure_listener"):
            policy.failed("connection")
        core = ServiceCore(policy=policy)
        service = LicenseService(SimpleNamespace(), core)
        service.status = LicenseStatus("offline_grace", True, failure="network_unavailable")
        self.assertIn("Using the last successful validation", service.reason)
        self.assertIn("turn off", service.reason)
        policy._set_mode("direct")
        self.assertNotIn("through Tor", service.reason)
        await core.close()

    async def test_license_requests_keep_errors_and_explicit_proxy(self):
        manager = MagicMock()
        manager.ensure_ready.return_value = "socks5h://127.0.0.1:12345"
        core = ServiceCore(policy=ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager))
        response = SimpleNamespace(status_code=403)
        core.session = SimpleNamespace(request=AsyncMock(return_value=response))
        with patch.object(core, "initialize_session"):
            result = await core.request("https://licenses.pornfetch.to/v1/accounts/demo/machines", method="POST")
        self.assertIs(result, response)
        options = core.session.request.call_args.kwargs
        self.assertEqual(options["proxy"], "socks5h://127.0.0.1:12345")
        self.assertEqual(options["http_version"], "v1")
        self.assertFalse(options["allow_redirects"])
        self.assertTrue(options["verify"])
        core.session = None
        await core.close()

    async def test_failed_bootstrap_never_initializes_http(self):
        manager = MagicMock()
        manager.ensure_ready.side_effect = TorUnavailable("offline")
        core = ServiceCore(policy=ServicePolicy(SimpleNamespace(service_transport="tor"), manager=manager))
        with patch.object(core, "initialize_session") as initialize:
            with self.assertRaises(TorUnavailable):
                await core.request("https://licenses.pornfetch.to/v1/accounts/demo/machines")
            initialize.assert_not_called()
        await core.close()
