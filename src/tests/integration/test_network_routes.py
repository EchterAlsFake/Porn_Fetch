"""Real, local TLS requests through an allowlisted CONNECT proxy. No Internet needed."""
from __future__ import annotations

import asyncio
import datetime
import ipaddress
import os
import socket
import ssl
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, PropertyMock, patch

import certifi
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from curl_cffi import CurlError
from tuf.api.metadata import TargetFile

from src.backend import proxy_tester
from src.cli.settings import CliSettings, SettingsStore
from src.database.installer import _download_response
from src.licensing.transport import LicensingCore
from src.shared import error_reporting, network_check, proxy_probe, tor_transport
from src.shared.encrypted_dns import encrypted_dns, uses_cares
from src.shared.errors import SNILeak
from src.shared.jellyfin import notify_jellyfin
from src.shared.post_quantum import PostQuantumError
from src.shared.route_guard import RouteGuard
from src.shared.service_transport import ServiceCore, ServiceFetcher
from src.shared.tor_transport import MediaCore

BODY = b"sni=plaintext\n"


def local_tls(folder):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "origin.invalid")])
    now = datetime.datetime.now(datetime.UTC)
    names = [x509.DNSName("origin.invalid"), x509.DNSName("provider.invalid"), x509.DNSName("cdn.invalid"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName(names), critical=False).sign(key, hashes.SHA256()))
    ca = folder / "test.pem"
    ca.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private = folder / "key.pem"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(ca, private)
    return context, str(ca)


class NetworkRoutes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        tls, self.ca = local_tls(self.folder)
        stack.enter_context(patch.object(certifi, "where", return_value=self.ca))
        stack.enter_context(patch.dict(os.environ, {"PORNFETCH_JELLYFIN_API_KEY": "test-key"}))
        for key in list(os.environ):
            if key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "curl_ca_bundle", "requests_ca_bundle"}:
                del os.environ[key]
        self.questions = []
        self.targets = []
        self.connections = []
        self.settings = CliSettings(request_attempts=1, timeout=3)
        stack.enter_context(patch.object(tor_transport, "_settings", self.settings))

        async def listen(handler, context):
            server = await asyncio.start_server(handler, "127.0.0.1", 0, ssl=context)
            self.addAsyncCleanup(server.wait_closed)
            self.addCleanup(server.close)
            return server.sockets[0].getsockname()[1]

        self.listen = listen
        self.port = await listen(self.origin, tls)
        self.local = f"https://127.0.0.1:{self.port}"
        self.domain = "https://origin.invalid"
        self.http_proxy = f"http://127.0.0.1:{await listen(self.proxy, None)}"
        self.https_proxy = f"https://127.0.0.1:{await listen(self.proxy, tls)}"

    async def origin(self, reader, writer):
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            path = header.split(b" ", 2)[1]
            body = b""
            for line in header.splitlines():
                if line.lower().startswith(b"content-length:"):
                    body = await reader.readexactly(int(line.split(b":", 1)[1]))
            if path == b"/dns-query":
                self.questions.append(body)
                # The only local test name is origin.invalid. Serve a loopback A
                # record and empty responses to AAAA and HTTPS queries.
                end = body.index(b"\0", 12) + 1
                question = body[12:end + 4]
                is_address = body[end:end + 2] == b"\0\1"
                answer = (b"\xc0\x0c\0\1\0\1\0\0\0\x1e\0\4\x7f\0\0\1" if is_address else b"")
                data = (body[:2] + b"\x81\x80\0\1\0" + bytes([int(is_address)]) + b"\0" * 4 + question + answer)
                mime = b"application/dns-message"
            else:
                self.targets.append(path)
                if path == b"/stream":
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\nbegin")
                    await writer.drain()
                    try:
                        await reader.read()
                    finally:
                        self.streaming.set()
                    return
                if path in {b"/downgrade", b"/relative"}:
                    target = b"http://origin.invalid/leak" if path == b"/downgrade" else b"/secure"
                    writer.write(b"HTTP/1.1 302 Found\r\nLocation: " + target +
                                 b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    await writer.drain()
                    return
                data, mime = BODY, b"text/plain"
                if path == b"/probe":
                    data, mime = bytes(proxy_probe.PROXY_TEST_BYTES), b"application/octet-stream"
                if path == b"/portal":
                    data, mime = b"<html>Sign in</html>".ljust(proxy_probe.PROXY_TEST_BYTES), b"text/html; charset=UTF-8"
                if path == b"/oversized":
                    # Never send the body. The limit must take effect at the headers.
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 3145728\r\nConnection: close\r\n\r\n")
                    await writer.drain()
                    await reader.read()
                    return
                if path == b"/no-length":
                    writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + bytes(proxy_probe.PROXY_TEST_BYTES + 1))
                    await writer.drain()
                    await reader.read()
                    return
                if path in {b"/account/cookies", b"/public/cookies"}:
                    data = next((line.partition(b":")[2].strip() for line in header.splitlines()
                                 if line.lower().startswith(b"cookie:")), b"")
            writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: " + mime + b"\r\nContent-Length: " +
                         str(len(data)).encode() + b"\r\n\r\n" + data)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError):
            pass  # A deliberately mismatched certificate stops before HTTP.
        finally:
            writer.close()

    async def proxy(self, reader, writer):
        try:
            request = await reader.readuntil(b"\r\n\r\n")
            method, authority, _ = request.split(b" ", 2)
            if method != b"CONNECT" or authority not in (b"origin.invalid:443", f"127.0.0.1:{self.port}".encode()):
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            self.connections.append(authority)
            await self.tunnel(reader, writer, b"HTTP/1.1 200 Connection established\r\n\r\n")
        except (asyncio.IncompleteReadError, ConnectionResetError):
            pass  # Rejected proxy certificates stop before CONNECT.
        finally:
            writer.close()

    async def tunnel(self, reader, writer, reply):
        async def copy(source, destination):
            try:
                while data := await source.read(65536):
                    destination.write(data)
                    await destination.drain()
            except ConnectionError:
                pass
            finally:
                destination.close()

        upstream, out = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(reply)
        await writer.drain()
        await asyncio.gather(copy(reader, out), copy(upstream, writer))

    async def exercise_routes(self):
        config = self.settings.to_runtime_config()
        async with MediaCore(config) as client:
            response = await client.session.get(self.domain + "/media")
            self.assertEqual(response.content, BODY)
            self.assertEqual(await client.download_segment(self.domain + "/segment.ts", timeout=3),
                             (self.domain + "/segment.ts", BODY, True))
        async with LicensingCore(self.settings) as client:
            await client.request(self.domain + "/license", method="POST", json_data={"demo": True})
        async with ServiceCore(self.settings) as client:
            await client.request(self.domain + "/metadata")
            target = TargetFile.from_data("update", BODY)
            await client.download_verified(self.domain + "/download", target, self.folder / "update")
            self.assertEqual((self.folder / "update").read_bytes(), BODY)

        def fetch_sync():
            return b"".join(ServiceFetcher(self.settings)._fetch(self.domain + "/tuf"))

        def install_sync():
            with _download_response(self.domain + "/installer") as (response, _):
                return b"".join(response.iter_content())

        self.assertEqual(await asyncio.to_thread(fetch_sync), BODY)
        self.assertEqual(await asyncio.to_thread(install_sync), BODY)
        with patch.object(error_reporting, "ERROR_REPORT_URL", self.domain + "/report"):
            self.assertTrue(await error_reporting._deliver(b"test"))
        with patch.object(network_check, "TRACE", self.domain + "/check"):
            self.assertIn("used a proxy", (await network_check.check_network(config))[0])
        self.settings.jellyfin_url = self.domain
        self.settings.jellyfin_local_root = str(self.folder)
        self.settings.jellyfin_server_root = "/library"
        await notify_jellyfin(self.folder / "test.mp4", self.settings)
        self.assertEqual(self.targets, [b"/media", b"/segment.ts", b"/license", b"/metadata", b"/download",
                                        b"/tuf", b"/installer", b"/report", b"/check", b"/Library/Media/Updated"])
        self.assertEqual(self.connections, [b"origin.invalid:443"] * len(self.targets))

    async def test_explicit_proxy_for_all_external_clients_even_with_bypass_environment(self):
        os.environ.update(HTTPS_PROXY="http://127.0.0.1:9", NO_PROXY="*", CURL_CA_BUNDLE="/invalid.pem")
        self.settings.proxy = self.https_proxy
        self.settings.trust_environment = True
        await self.exercise_routes()
        with patch.object(proxy_probe, "PROXY_TEST_URL", self.domain + "/probe"):
            result = await proxy_tester.test_proxy(self.settings, self.http_proxy, 3)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.targets[-1], b"/probe")
        self.assertEqual(len(self.connections), 11)

    async def test_proxy_probe_requires_a_bounded_binary_sample(self):
        for path in ("/short", "/portal", "/relative", "/oversized", "/no-length"):
            with (self.subTest(path=path), patch.object(proxy_probe, "PROXY_TEST_URL", self.domain + path),
                  self.assertRaises(proxy_probe.ProxyProbeError)):
                await asyncio.wait_for(proxy_tester.test_proxy(self.settings, self.http_proxy, 3), 2)
        self.assertNotIn(b"/secure", self.targets)
        with patch.object(proxy_probe, "PROXY_TEST_URL", self.domain + "/probe"):
            result = await proxy_tester.test_proxy(self.settings, self.https_proxy, 3)
        self.assertEqual(result.downloaded_bytes, 262144)
        self.assertTrue(result.ssl_verified)
        self.assertEqual(result.remote_ip, "127.0.0.1")

    async def test_plain_http_listener_is_a_protocol_failure_without_certificate_warning(self):
        from curl_cffi.requests.exceptions import CertificateVerifyError, SSLError

        async def plain_http(reader, writer):
            try:
                await reader.read(4096)
                writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
            finally:
                writer.close()

        proxy = f"https://127.0.0.1:{await self.listen(plain_http, None)}"
        with (patch.object(proxy_probe, "PROXY_TEST_URL", self.domain + "/probe"),
              self.assertRaises(SSLError) as failed):
            await proxy_tester.test_proxy(self.settings, proxy, 3)
        self.assertNotIsInstance(failed.exception, CertificateVerifyError)
        self.assertIn("protocol", proxy_probe.proxy_error_message(failed.exception))
        self.assertEqual(self.targets, [])

    async def test_media_cookie_scope_and_cache_through_proxy(self):
        self.settings.proxy = self.http_proxy
        account = self.domain + "/account/cookies"
        async with MediaCore(self.settings.to_runtime_config(), account_only=True) as media:
            jar = media.session.cookies
            jar.clear()
            jar.set("session", "first", domain="origin.invalid", path="/account")
            jar.set("session", "other", domain="cdn.invalid", path="/")
            self.assertEqual(await media.fetch_text(account), "session=first")
            self.assertEqual(await media.fetch_text(account), "session=first")
            public = await media.fetch_text(self.domain + "/public/cookies", cookies={"view": "compact"})
            self.assertEqual(public, "view=compact")
            jar.set("session", "second", domain="origin.invalid", path="/account")
            self.assertEqual(await media.fetch_text(account), "session=second")
        self.assertEqual(self.targets, [b"/account/cookies", b"/public/cookies", b"/account/cookies"])
        self.assertTrue(self.connections)

    async def test_trusted_environment_for_all_external_clients(self):
        os.environ.update(HTTPS_PROXY=self.http_proxy, CURL_CA_BUNDLE=self.ca)
        self.settings.trust_environment = True
        await self.exercise_routes()

    async def test_service_reselects_ca_bundle_when_environment_trust_changes(self):
        from curl_cffi.requests.exceptions import CertificateVerifyError

        other = self.folder / "other"
        other.mkdir()
        _, unrelated_ca = local_tls(other)
        os.environ.update(REQUESTS_CA_BUNDLE=self.ca, CURL_CA_BUNDLE=unrelated_ca)
        with patch.object(certifi, "where", return_value=unrelated_ca):
            async with ServiceCore(self.settings) as service:
                self.settings.trust_environment = True
                await service.request(self.local + "/trusted")
                self.settings.trust_environment = False
                with self.assertRaises(CertificateVerifyError):
                    await service.request(self.local + "/blocked")
                self.settings.trust_environment = True
                await service.request(self.local + "/trusted-again")
        self.assertEqual(self.targets, [b"/trusted", b"/trusted-again"])

    async def test_trusted_environment_proxy_resolves_only_the_gateway_via_doh(self):
        os.environ.update(https_proxy=self.http_proxy.replace("127.0.0.1", "gateway.invalid"), CURL_CA_BUNDLE=self.ca)
        self.settings.trust_environment = True
        self.settings.doh_endpoint = self.local + "/dns-query"
        async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
            if not uses_cares():
                with self.assertRaises(SNILeak):
                    await media.session.get(self.domain + "/media")
                with self.assertRaises(SNILeak):
                    await service.request(self.domain + "/service")
                self.assertFalse(self.connections or self.targets or self.questions)
                return
            await media.session.get(self.domain + "/media")
            await service.request(self.domain + "/service")
        self.assertEqual(self.connections, [b"origin.invalid:443"] * 2)
        self.assertTrue(self.questions)
        self.assertTrue(all(b"\x07gateway\x07invalid\0" in query.lower() for query in self.questions))

    async def test_socks5h_sends_hostname_and_socks5_uses_doh_for_local_resolution(self):
        async def socks(reader, writer):
            try:
                version, count = await reader.readexactly(2)
                methods = await reader.readexactly(count)
                if version != 5 or 0 not in methods:
                    return
                writer.write(b"\x05\0")
                await writer.drain()
                header = await reader.readexactly(4)
                if header == b"\x05\x01\0\x03":
                    size = (await reader.readexactly(1))[0]
                elif header == b"\x05\x01\0\x01":
                    size = 4
                else:
                    return
                destination = await reader.readexactly(size)
                port = int.from_bytes(await reader.readexactly(2), "big")
                self.connections.append((destination, port))
                await self.tunnel(reader, writer, b"\x05\0\0\x01\x7f\0\0\x01\x01\xbb")
            finally:
                writer.close()

        async with await asyncio.start_server(socks, "127.0.0.1", 0) as server:
            self.settings.doh_endpoint = self.local + "/dns-query"
            for scheme, destination in (("socks5h", b"origin.invalid"), ("socks5", b"\x7f\0\0\x01")):
                self.settings.proxy = f"{scheme}://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                self.connections.clear()
                self.questions.clear()
                async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
                    if scheme == "socks5" and not uses_cares():
                        with self.assertRaises(SNILeak):
                            await media.session.get(self.domain + "/media")
                        with self.assertRaises(SNILeak):
                            await service.request(self.domain + "/service")
                        self.assertFalse(self.connections or self.questions)
                        continue
                    await media.session.get(self.domain + "/media")
                    await service.request(self.domain + "/service")
                self.assertEqual(self.connections, [(destination, 443)] * 2)
                self.assertEqual(bool(self.questions), scheme == "socks5")

    async def test_cli_installer_uses_saved_route_before_opening_a_pool(self):
        from src.cli.batch import run_batch

        store = SettingsStore(self.folder / "settings.json")
        store.save(self.settings.overridden(proxy=self.https_proxy, error_reporting_decided=True))

        def install(*, force_download, stop):
            with _download_response(self.domain + "/setup") as (response, _):
                self.assertEqual(b"".join(response.iter_content()), BODY)
            return self.folder / "pocketbase", "test"

        def run():
            with (patch("src.cli.batch.SettingsStore", return_value=store),
                  patch("src.database.installer.install_pocketbase", side_effect=install),
                  patch("src.database.installer.verify_pocketbase_binary", return_value="test")):
                return asyncio.run(run_batch(SimpleNamespace(install_pocketbase=True)))

        tor_transport.configure(None)
        self.assertEqual(await asyncio.to_thread(run), 0)
        self.assertEqual(self.connections, [b"origin.invalid:443"])
        self.assertEqual(self.targets, [b"/setup"])

    async def test_cli_batch_pq_override_applies_to_early_installer_without_persisting(self):
        from src.cli.batch import build_parser, run_batch

        store = SettingsStore(self.folder / "settings.json")
        store.save(self.settings.overridden(error_reporting_decided=True))
        args = build_parser().parse_args(["--pq-mode", "strict", "--install-pocketbase"])

        def install(*, force_download, stop):
            self.assertEqual(tor_transport.auxiliary_connection().pq_mode, "strict")
            return self.folder / "pocketbase", "test"

        with (patch("src.cli.batch.SettingsStore", return_value=store),
              patch("src.database.installer.install_pocketbase", side_effect=install),
              patch("src.database.installer.verify_pocketbase_binary", return_value="test")):
            self.assertEqual(await run_batch(args), 0)
        self.assertEqual(store.load().pq_mode, "prefer")

    async def test_changing_routes_while_queued_cannot_reuse_direct_access(self):
        self.settings.jellyfin_url = f"{self.domain}:{self.port}"
        self.settings.doh_endpoint = self.local + "/dns-query"
        self.settings.jellyfin_local_root = str(self.folder)
        self.settings.jellyfin_server_root = "/library"
        queued = asyncio.create_task(notify_jellyfin(self.folder / "test.mp4", self.settings))
        await asyncio.sleep(0)
        self.settings.proxy = self.https_proxy
        with self.assertRaises(ConnectionError):
            await queued
        async with ServiceCore(self.settings) as service:
            await service.request(self.domain + "/before")
            self.settings.proxy = ""
            close = service.close

            async def changing_close():
                await close()
                self.settings.proxy = "http://127.0.0.1:9"

            with patch.object(service, "close", changing_close), self.assertRaises(CurlError):
                await service.request(self.local + "/blocked", timeout=2)
        self.assertEqual(self.targets, [b"/before"])

    async def test_environment_is_opt_in_and_explicit_proxy_failure_never_goes_direct(self):
        os.environ.update(ALL_PROXY=self.http_proxy, REQUESTS_CA_BUNDLE=self.ca)
        for trust, bypass, expected in ((False, "", 0), (True, "", 2), (True, "*", 0)):
            self.connections.clear()
            self.settings.trust_environment = trust
            os.environ["NO_PROXY"] = bypass
            async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
                await media.session.get(self.local + "/media")
                await service.request(self.local + "/service")
            self.assertEqual(len(self.connections), expected)
        self.assertEqual(len(self.targets), 6)
        async with ServiceCore(self.settings) as service:
            await service.request(self.local + "/before")
            self.settings.proxy = "http://127.0.0.1:9"
            with self.assertRaises(CurlError):
                await service.request(self.local + "/blocked", timeout=2)
            with patch.object(error_reporting, "ERROR_REPORT_URL", self.local + "/blocked"):
                self.assertFalse(await error_reporting._deliver(b"test"))
        self.assertNotIn(b"/blocked", self.targets)

    async def key_exchange_server(self, group):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(self.ca, self.folder / "key.pem")
        if group == "rsa":
            # A group restriction alone does not prevent an RSA TLS 1.2 handshake.
            tls.maximum_version = ssl.TLSVersion.TLSv1_2
            tls.set_ciphers("AES128-GCM-SHA256")
        else:
            tls.minimum_version = ssl.TLSVersion.TLSv1_3
            if group == "X25519" and not hasattr(tls, "set_groups"):
                tls.set_ecdh_curve(group)
            else:
                try:
                    tls.set_groups(group)
                except (AttributeError, ValueError, ssl.SSLError):
                    self.skipTest("Test server needs Python with SSLContext.set_groups and OpenSSL 3.5+")
        return f"https://127.0.0.1:{await self.listen(self.origin, tls)}"

    async def test_strict_blocks_classical_origins_before_http_across_clients(self):
        for group in ("X25519", "rsa"):
            with self.subTest(group=group):
                url = await self.key_exchange_server(group)
                self.settings.pq_mode = "prefer"
                async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
                    await media.session.get(url + "/permitted")
                    await service.request(url + "/service")
                    self.settings.pq_mode = "strict"
                    with self.assertRaises((CurlError, PostQuantumError)):
                        await service.request(url + "/blocked")
                async with MediaCore(self.settings.to_runtime_config()) as media:
                    with self.assertRaises(PostQuantumError):
                        await media.session.get(url + "/blocked", verify=False, http_version="v3")
                self.assertEqual(self.targets, [b"/permitted", b"/service"])
                self.targets.clear()

    async def test_strict_cannot_reuse_a_live_classical_service_connection(self):
        requests = []
        closed = asyncio.Event()

        async def keep_alive(reader, writer):
            paths = []
            requests.append(paths)
            try:
                while True:
                    header = await reader.readuntil(b"\r\n\r\n")
                    paths.append(header.split(b" ", 2)[1])
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
                    await writer.drain()
            except (asyncio.IncompleteReadError, ConnectionResetError):
                pass
            finally:
                writer.close()
                closed.set()

        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(self.ca, self.folder / "key.pem")
        tls.maximum_version = ssl.TLSVersion.TLSv1_2
        url = f"https://127.0.0.1:{await self.listen(keep_alive, tls)}"
        async with ServiceCore(self.settings) as service:
            await service.request(url + "/first")
            await service.request(url + "/second")
            self.assertEqual(requests, [[b"/first", b"/second"]])
            self.assertFalse(closed.is_set())
            self.settings.pq_mode = "strict"
            with self.assertRaises((CurlError, PostQuantumError)):
                await service.request(url + "/blocked")
            await asyncio.wait_for(closed.wait(), 2)
        self.assertEqual(requests, [[b"/first", b"/second"]])

    @unittest.skipUnless(uses_cares(), "Local DoH bridge requires c-ares")
    async def test_strict_rejects_classical_resolver_then_requires_hybrid_on_fallback_and_target(self):
        hybrid = await self.key_exchange_server("X25519MLKEM768")
        target = hybrid.replace("127.0.0.1", "origin.invalid")
        self.settings.pq_mode = "strict"
        self.settings.dns_over_https = False
        self.settings.doh_endpoint = await self.key_exchange_server("rsa") + "/dns-query"
        config = self.settings.to_runtime_config()
        config.fallback_dns = await self.key_exchange_server("X25519") + "/dns-query"
        async with MediaCore(config) as media:
            with self.assertRaises(PostQuantumError):
                await media.session.get(target + "/blocked")
        self.assertFalse(self.questions or self.targets)
        config.fallback_dns = hybrid + "/dns-query"
        async with MediaCore(config) as media:
            await media.session.get(target + "/fallback")
        self.assertTrue(self.questions)
        self.questions.clear()
        self.settings.doh_endpoint = config.fallback_dns
        async with ServiceCore(self.settings) as service:
            await service.request(target + "/update")
        self.assertTrue(self.questions)
        self.assertEqual(self.targets, [b"/fallback", b"/update"])
        self.assertFalse(self.settings.dns_over_https)

    async def test_no_requests_on_unsupported_dns_proxy_or_stale_session(self):
        self.settings.doh_endpoint = self.local + "/dns-query"
        async with MediaCore(self.settings.to_runtime_config(), settings=self.settings) as old:
            self.settings.pq_mode = "strict"
            with self.assertRaises(PostQuantumError):
                await old.session.get(self.local + "/stale")
        with patch("src.shared.network_policy.uses_cares", return_value=False), \
                patch("src.shared.encrypted_dns.native_doh_guard", return_value=False):
            async with MediaCore(self.settings.to_runtime_config()) as media:
                with self.assertRaises(PostQuantumError):
                    await media.session.get(f"{self.domain}:{self.port}/unsupported")
        for proxy in (self.https_proxy, self.http_proxy, ""):
            self.settings.proxy = proxy
            os.environ["HTTPS_PROXY"] = self.https_proxy
            self.settings.trust_environment = True
            async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
                with self.assertRaises(PostQuantumError):
                    await media.session.get(self.local + "/proxy")
                with self.assertRaises(PostQuantumError):
                    await service.request(self.local + "/proxy")
        self.assertFalse(self.questions or self.connections or self.targets)

    async def test_dns_record_types_share_tls_but_never_cookies_or_a_revoked_route(self):
        sessions = []
        cookies = []
        closed = asyncio.Event()
        connections = set()

        async def doh(reader, writer):
            connections.add(writer)
            requests = []
            sessions.append(requests)
            try:
                while True:
                    header = await reader.readuntil(b"\r\n\r\n")
                    if b"\r\ncookie:" in header.lower():
                        cookies.append(header)
                    size = next(int(line.split(b":", 1)[1]) for line in header.splitlines()
                                if line.lower().startswith(b"content-length:"))
                    query = await reader.readexactly(size)
                    requests.append(query[:2])
                    reply = query[:2] + b"\x81\x80" + query[4:]
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/dns-message\r\n"
                                 b"Set-Cookie: tracking=1; Path=/\r\nContent-Length: "
                                 + str(len(reply)).encode() + b"\r\n\r\n" + reply)
                    await writer.drain()
            except (asyncio.IncompleteReadError, ConnectionResetError):
                pass
            finally:
                writer.close()
                connections.remove(writer)
                if len(sessions) == 2 and not connections:
                    closed.set()

        tls, _ = local_tls(self.folder)
        url = f"https://127.0.0.1:{await self.listen(doh, tls)}/dns-query"

        def lookup(address, types):
            host, port = address.split(":")
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                client.settimeout(3)
                for kind in types:
                    query = bytes([0, kind]) + b"\x01\0\0\x01" + bytes(6) + b"\x06origin\x07invalid\0"
                    client.sendto(query + bytes([0, kind, 0, 1]), (host, int(port)))
                return {client.recv(512)[:4] for _ in types}

        guard = RouteGuard()
        with encrypted_dns(url, None, "origin.invalid", guard=guard) as first:
            types = (1, 28, 65)
            replies = await asyncio.to_thread(lookup, first, types)
            self.assertEqual(replies, {bytes([0, k, 129, 128]) for k in types})
            guard.revoke()
            self.assertEqual(await asyncio.to_thread(lookup, first, (1,)), {b"\0\x01\x81\x82"})
            with encrypted_dns(url, None, "origin.invalid", guard=RouteGuard()) as fresh:
                self.assertEqual(await asyncio.to_thread(lookup, fresh, (1,)), {b"\0\x01\x81\x80"})
        await asyncio.wait_for(closed.wait(), 3)
        self.assertEqual([len(s) for s in sessions], [3, 1])
        self.assertFalse(cookies)

    async def test_real_doh_for_providers_services_and_proxy_host(self):
        os.environ["CURL_CA_BUNDLE"] = "/invalid.pem"
        if uses_cares():
            os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"
        self.settings.doh_endpoint = self.local + "/dns-query"
        origin = f"{self.domain}:{self.port}"
        async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
            await media.session.get(origin + "/media")
            await service.request(origin + "/service")
        self.assertGreaterEqual(len(self.questions), 2)
        self.questions.clear()
        self.settings.proxy = self.https_proxy.replace("127.0.0.1", "origin.invalid")
        async with MediaCore(self.settings.to_runtime_config()) as media:
            await media.session.get(self.local + "/proxied")
        self.assertTrue(self.questions)
        self.assertTrue(all(b"\x06origin\x07invalid\0" in query.lower() for query in self.questions))
        self.assertEqual(self.targets, [b"/media", b"/service", b"/proxied"])
        self.assertEqual(len(self.connections), 1)

    @patch("src.shared.network_policy.uses_cares", return_value=False)
    async def test_native_doh_with_a_numeric_resolver_for_media_and_updates(self, _):
        self.settings.doh_endpoint = self.local + "/dns-query"
        origin = f"{self.domain}:{self.port}"
        async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
            await media.session.get(origin + "/media")
            await service.request(origin + "/service")
        self.assertGreaterEqual(len(self.questions), 2)
        self.assertEqual(self.targets, [b"/media", b"/service"])

    async def test_named_resolver_uses_pinned_address_and_verified_tls(self):
        self.settings.doh_endpoint = f"{self.domain}:{self.port}/dns-query#127.0.0.1"
        async with MediaCore(self.settings.to_runtime_config()) as media:
            await media.session.get(f"{self.domain}:{self.port}/media")
        self.assertTrue(self.questions)
        self.assertEqual(self.targets, [b"/media"])
        self.questions.clear()
        self.settings.doh_endpoint = f"https://wrong.invalid:{self.port}/dns-query#127.0.0.1"
        self.settings.verify_ssl = False
        async with MediaCore(self.settings.to_runtime_config()) as media:
            with self.assertRaises(CurlError):
                await media.session.get(f"{self.domain}:{self.port}/blocked")
        self.assertFalse(self.questions)
        self.assertEqual(self.targets, [b"/media"])

    async def test_missing_ech_record_stops_required_mode_before_client_hello(self):
        # The local resolver returns an A record but no HTTPS configuration.
        # Observe the origin's TLS handshake separately from HTTP delivery.
        hellos = []
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(self.ca, self.folder / "key.pem")
        tls.set_servername_callback(lambda _, name, context: hellos.append(name))
        url = f"{self.domain}:{await self.listen(self.origin, tls)}"
        self.settings.doh_endpoint = self.local + "/dns-query"
        self.settings.encrypted_client_hello = True
        async with MediaCore(self.settings.to_runtime_config()) as media:
            await media.session.get(url + "/optional")
        self.assertEqual(hellos, ["origin.invalid"])
        self.questions.clear()
        self.settings.require_ech = True
        async with MediaCore(self.settings.to_runtime_config()) as media:
            with self.assertRaises(SNILeak):
                await media.session.get(url + "/required")
        self.assertTrue(self.questions)
        self.assertEqual(hellos, ["origin.invalid"])
        self.assertEqual(self.targets, [b"/optional"])

    async def test_unavailable_or_invalid_doh_never_retries_with_a_system_resolver(self):
        for endpoint in ("", "http://127.0.0.1/dns", "https://unconfigured.invalid/query"):
            with self.subTest(endpoint=endpoint):
                with self.assertRaisesRegex(ValueError, "doh_endpoint"):
                    self.settings.overridden(doh_endpoint=endpoint)
                # A runtime changed after validation must still fail before DNS fallback.
                config = self.settings.to_runtime_config()
                config.dns_over_https = endpoint
                with self.assertRaises(SNILeak):
                    async with MediaCore(config) as media:
                        await media.session.get(self.local)
        self.settings.doh_endpoint = "https://127.0.0.1:9/dns-query"
        origin = f"{self.domain}:{self.port}"
        config = self.settings.to_runtime_config()
        async with MediaCore(config) as media:
            with self.assertRaises(CurlError):
                await media.session.get(origin + "/blocked")
        config.fallback_dns = self.local + "/dns-query"
        async with MediaCore(config) as media:
            await media.session.get(origin + "/fallback")
        self.assertTrue(self.questions)
        self.assertEqual(self.targets, [b"/fallback"])

    async def test_update_metadata_and_downloads_use_configured_backup_doh(self):
        origin = f"{self.domain}:{self.port}"
        primary = "https://127.0.0.1:9/dns-query"
        settings = SimpleNamespace(service_transport="direct", dns_over_https=True, dns_server=primary,
                                   fallback_dns=self.local + "/dns-query")
        for cares in (True, False) if uses_cares() else (False,):
            with self.subTest(cares=cares), patch("src.shared.network_policy.uses_cares", return_value=cares):
                self.targets.clear()
                self.questions.clear()
                async with ServiceCore(settings) as client:
                    response = await client.request(origin + "/release.json")
                    self.assertEqual(response.content, BODY)
                    await client.download_verified(origin + "/update", TargetFile.from_data("update", BODY),
                                                   self.folder / "update")
                    self.assertEqual((self.folder / "update").read_bytes(), BODY)
                data = await asyncio.to_thread(lambda: b"".join(ServiceFetcher(settings)._fetch(origin + "/tuf")))
                self.assertEqual(data, BODY)
                self.assertEqual(self.targets, [b"/release.json", b"/update", b"/tuf"])
                self.assertTrue(self.questions)
                self.assertEqual(settings.dns_server, primary)

    async def test_license_post_uses_backup_doh_before_sending_once(self):
        primary = "https://127.0.0.1:9/dns-query"
        settings = SimpleNamespace(service_transport="direct", dns_over_https=True, dns_server=primary,
                                   fallback_dns=self.local + "/dns-query")
        for cares in (True, False) if uses_cares() else (False,):
            with self.subTest(cares=cares), patch("src.shared.network_policy.uses_cares", return_value=cares):
                self.questions.clear()
                self.targets.clear()
                async with LicensingCore(settings) as client:
                    response = await client.request(f"{self.domain}:{self.port}/license", method="POST",
                                                    json_data={"demo": True}, timeout=(3, 5))
                self.assertEqual(response.content, BODY)
                self.assertEqual(self.targets, [b"/license"])
                self.assertTrue(self.questions)
                self.assertEqual(settings.dns_server, primary)

    @unittest.skipUnless(uses_cares(), "Local DoH bridge requires c-ares")
    async def test_license_backup_keeps_strict_tls_for_resolver_and_target(self):
        classical = await self.key_exchange_server("X25519")
        hybrid = await self.key_exchange_server("X25519MLKEM768")
        settings = SimpleNamespace(pq_mode="strict", dns_over_https=True, dns_server="https://127.0.0.1:9/dns-query",
                                   fallback_dns=classical + "/dns-query")
        async with LicensingCore(settings) as client:
            with self.assertRaises(CurlError):
                await client.request(hybrid.replace("127.0.0.1", "origin.invalid") + "/blocked")
            self.assertFalse(self.questions or self.targets)
            settings.fallback_dns = hybrid + "/dns-query"
            with self.assertRaises(CurlError):
                await client.request(classical.replace("127.0.0.1", "origin.invalid") + "/blocked")
            self.assertTrue(self.questions)
            self.assertFalse(self.targets)

    async def test_wildcard_source_is_not_a_protected_interface(self):
        self.settings.require_protected_connection = True
        self.settings.doh_endpoint = self.local + "/dns-query"
        for address in ("0.0.0.0", "host!0.0.0.0", "::", "0:0:0:0:0:0:0:0", "::ffff:0.0.0.0"):
            self.settings.interface = address
            with self.subTest(address=address):
                async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
                    with self.assertRaises(SNILeak):
                        await media.session.get(self.local + "/media", timeout=2)
                    with self.assertRaises(SNILeak):
                        await service.request(self.domain + "/service", timeout=2)
        self.assertFalse(self.targets or self.questions)

        self.settings.interface = "127.0.0.1"
        async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
            await media.session.get(self.local + "/media", timeout=2)
            await service.request(self.local + "/service", timeout=2)
        self.assertEqual(self.targets, [b"/media", b"/service"])

    async def test_update_retry_cannot_switch_from_failed_proxy_to_direct(self):
        import socket

        def disable_protection(_delay):
            self.settings.proxy = ""
            self.settings.require_protected_connection = False

        def fetch():
            with patch("src.shared.service_transport.time") as clock:
                clock.sleep.side_effect = disable_protection
                return b"".join(ServiceFetcher(self.settings)._fetch(self.local + "/tuf"))

        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            for sync in (True, False):
                self.settings.proxy = f"http://127.0.0.1:{reserved.getsockname()[1]}"
                self.settings.require_protected_connection = True
                with self.subTest(sync=sync), self.assertRaises(SNILeak):
                    if sync:
                        await asyncio.to_thread(fetch)
                    else:
                        async with ServiceCore(self.settings) as service:
                            with patch("src.shared.service_transport.asyncio", wraps=asyncio) as loop:
                                loop.sleep = AsyncMock(side_effect=disable_protection)
                                await service.download_verified(self.local + "/download", TargetFile.from_data("update", BODY),
                                                                self.folder / "update")
                self.assertFalse(self.settings.require_protected_connection)
        self.assertFalse(self.targets or self.questions)

    async def test_update_certificate_errors_stop_before_retry(self):
        folder = self.folder / "untrusted"
        folder.mkdir()
        tls, _ = local_tls(folder)
        hellos = []
        tls.set_servername_callback(lambda *_: hellos.append(True))
        url = f"https://127.0.0.1:{await self.listen(self.origin, tls)}/download"
        with self.assertRaises(CurlError) as error:
            await asyncio.to_thread(lambda: b"".join(ServiceFetcher(self.settings)._fetch(url)))
        self.assertEqual(error.exception.code, 60)
        async with ServiceCore(self.settings) as service:
            with self.assertRaises(CurlError) as error:
                await service.download_verified(url, TargetFile.from_data("update", BODY), self.folder / "update")
        self.assertEqual(error.exception.code, 60)
        self.assertEqual(len(hellos), 2)
        self.assertFalse(self.targets)

    async def test_interface_binding_prevents_origin_proxy_and_dns_connections(self):
        self.settings.doh_endpoint = self.local + "/dns-query"
        self.settings.interface = "no-such-pf-if"
        for proxy in ("", self.http_proxy):
            self.settings.proxy = proxy
            denied = CurlError if proxy or uses_cares() else SNILeak
            async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
                for url in (self.local, f"{self.domain}:{self.port}"):
                    with self.assertRaises(denied):
                        await media.session.get(url, timeout=1)
                    with self.assertRaises(denied):
                        await service.request(url, timeout=1)
        self.assertFalse(self.connections or self.targets or self.questions)

    async def test_protection_blocks_direct_requests_before_dns_for_all_external_clients(self):
        self.settings.require_protected_connection = True
        self.settings.doh_endpoint = self.local + "/dns-query"
        self.settings.trust_environment = True
        self.settings.jellyfin_url = self.local
        self.settings.jellyfin_local_root = str(self.folder)
        self.settings.jellyfin_server_root = "/library"
        os.environ.update(HTTPS_PROXY=self.http_proxy, NO_PROXY="*")
        config = self.settings.to_runtime_config()
        async with MediaCore(config) as client, ServiceCore(self.settings) as service, LicensingCore(self.settings) as lic:
            for operation in (client.session.get(self.local + "/media"), client.session.get(self.domain + "/name"),
                              service.request(self.local + "/service"), lic.request(self.local + "/license")):
                with self.assertRaises(SNILeak):
                    await operation
        with self.assertRaises(SNILeak):
            list(ServiceFetcher(self.settings)._fetch(self.local + "/update"))
        with self.assertRaises(SNILeak), _download_response(self.local + "/install"):
            self.fail("Installer allowed a direct connection")
        with patch.object(error_reporting, "ERROR_REPORT_URL", self.local + "/blocked"):
            self.assertFalse(await error_reporting._deliver(b"test"))
        self.assertFalse(self.connections or self.targets or self.questions)
        # Explicit loopback integrations never leave the device.
        await notify_jellyfin(self.folder / "test.mp4", self.settings)
        self.assertEqual(self.targets, [b"/Library/Media/Updated"])
        self.targets.clear()
        self.settings.proxy = self.https_proxy
        self.settings.dns_over_https = False
        await self.exercise_routes()

    async def test_unicode_ca_paths_for_proxy_media_services_and_encrypted_dns(self):
        proxy_folder = self.folder / "Prüfung Ä"
        proxy_folder.mkdir()
        tls, private_ca = local_tls(proxy_folder)
        bundle = self.folder / "öffentliche Zertifikate.pem"
        bundle.write_bytes(Path(self.ca).read_bytes())
        with patch.object(certifi, "where", return_value=str(bundle)):
            self.settings.doh_endpoint = self.local + "/dns-query"
            async with MediaCore(self.settings.to_runtime_config()) as media:
                await media.session.get(f"{self.domain}:{self.port}/via-doh")
            self.assertTrue(self.questions)
            self.settings.proxy = f"https://127.0.0.1:{await self.listen(self.proxy, tls)}"
            self.settings.proxy_ca_file = private_ca
            async with MediaCore(self.settings.to_runtime_config()) as media, ServiceCore(self.settings) as service:
                await media.session.get(self.domain + "/media")
                await service.request(self.domain + "/update")
            with patch.object(proxy_probe, "PROXY_TEST_URL", self.domain + "/probe"):
                await proxy_tester.test_proxy(self.settings, self.settings.proxy, 3, ca_file=private_ca)
        self.assertEqual(self.targets, [b"/via-doh", b"/media", b"/update", b"/probe"])
        self.assertEqual(self.connections, [b"origin.invalid:443"] * 3)

    async def test_private_proxy_ca_has_no_authority_over_origin_and_accounts_stay_verified(self):
        proxy_folder = self.folder / "proxy"
        proxy_folder.mkdir()
        tls, private_ca = local_tls(proxy_folder)
        proxy = await asyncio.start_server(self.proxy, "127.0.0.1", 0, ssl=tls)
        self.settings.proxy = f"https://127.0.0.1:{proxy.sockets[0].getsockname()[1]}"
        async with proxy:
            async with MediaCore(self.settings.to_runtime_config()) as client:
                with self.assertRaises(CurlError) as error:
                    await client.session.get(self.domain + "/untrusted")
                self.assertEqual(error.exception.code, 60)
            self.settings.proxy_ca_file = private_ca
            await self.exercise_routes()
            self.targets.clear()
            origin = await asyncio.start_server(self.origin, "127.0.0.1", 0, ssl=tls)
            self.port = origin.sockets[0].getsockname()[1]
            async with origin:
                for verify in (True, False, True):
                    self.settings.verify_ssl = verify
                    config = self.settings.to_runtime_config()
                    async with MediaCore(config) as media, MediaCore(config, account_only=True) as account:
                        if verify:
                            with self.assertRaises(CurlError):
                                await media.session.get(self.domain + "/reject", verify=False)
                        else:
                            response = await media.session.get(self.domain + "/approved")
                            self.assertEqual(response.content, BODY)
                        with self.assertRaises(CurlError):
                            await account.session.get(self.domain + "/account", verify=False)
                    async with ServiceCore(self.settings) as service:
                        with self.assertRaises(CurlError):
                            await service.request(self.domain + "/service")
                self.assertEqual(self.targets, [b"/approved"])

    async def test_cli_exception_requires_a_successful_test_of_the_same_proxy(self):
        from unittest.mock import MagicMock

        from src.cli.flows.settings import confirm_tls_exception

        ctx = SimpleNamespace(settings=self.settings, console=MagicMock())
        self.settings.proxy = self.https_proxy
        with (patch("src.shared.proxy_consent.time") as clock,
              patch("src.cli.flows.settings.questionary.confirm") as confirm):
            clock.monotonic.side_effect = [0, 30]
            confirm.return_value.ask_async = AsyncMock(return_value=True)
            with patch("src.shared.proxy_probe.PROXY_TEST_URL", self.domain + "/relative"):
                self.assertFalse(await confirm_tls_exception(ctx))
            self.assertTrue(self.settings.verify_ssl)
            clock.monotonic.side_effect = [0, 30, 30, 30]
            with patch("src.shared.proxy_probe.PROXY_TEST_URL", self.domain + "/probe"):
                self.assertTrue(await confirm_tls_exception(ctx))
        self.assertEqual(self.targets, [b"/relative", b"/probe"])
        self.assertEqual(self.connections, [b"origin.invalid:443"] * 2)

    async def test_proxy_test_exception_can_connect_to_an_untrusted_https_proxy(self):
        proxy_folder = self.folder / "untrusted"
        proxy_folder.mkdir()
        tls, _ = local_tls(proxy_folder)
        server = await asyncio.start_server(self.proxy, "127.0.0.1", 0, ssl=tls)
        proxy = f"https://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        async with server:
            with patch.object(proxy_probe, "PROXY_TEST_URL", self.domain + "/probe"):
                with self.assertRaises(CurlError):
                    await proxy_tester.test_proxy(self.settings, proxy, 3)
                result = await proxy_tester.test_proxy(self.settings, proxy, 3, verify_ssl=False)
                self.assertFalse(result.ssl_verified)
                self.assertEqual(result.status_code, 200)
            self.settings.proxy = proxy
            self.settings.verify_ssl = False
            config = self.settings.to_runtime_config()
            async with MediaCore(config) as media:
                self.assertEqual((await media.session.get(self.domain + "/approved")).content, BODY)
            with patch.object(network_check, "TRACE", self.domain + "/diagnostic"):
                result = await network_check.check_network(config)
            self.assertIn("disabled", " ".join(result))
            self.assertEqual(self.targets, [b"/probe", b"/approved"])

    async def test_gui_wake_closes_a_real_stream_and_reconnects_via_the_same_proxy(self):
        import time

        from src.backend import clients
        from src.backend.config import app_settings
        from src.tests.support.backend import make_account_backend

        backend = make_account_backend(self.enterContext(tempfile.TemporaryDirectory()))
        self.streaming = asyncio.Event()
        try:
            with (patch.object(type(app_settings), "proxy", new_callable=PropertyMock, return_value=self.https_proxy),
                  patch.object(type(app_settings), "require_protected_connection", new_callable=PropertyMock, return_value=True),
                  patch.object(type(app_settings), "service_transport", new_callable=PropertyMock, return_value="direct")):
                clients.refresh_clients(new_identity=True)
                previous = clients.core.session
                async with previous.stream("GET", self.domain + "/stream", timeout=4) as response:
                    chunks = response.aiter_content()
                    self.assertEqual(await anext(chunks), b"begin")
                    backend._last_tick = time.time() - 60
                    backend._check_wake()
                    self.assertIsNot(previous, clients.core.session)
                    with self.assertRaises((CurlError, SNILeak)):
                        await asyncio.wait_for(anext(chunks), 2)
                with self.assertRaises(SNILeak):
                    await previous.get(self.domain + "/stale")
                self.assertEqual((await clients.core.session.get(self.domain + "/new")).content, BODY)
                self.assertEqual(self.connections, [b"origin.invalid:443"] * 2)
                self.assertEqual(self.targets, [b"/stream", b"/new"])
        finally:
            clients.refresh_clients(new_identity=True)
            await clients.close_retired_sessions()

    async def test_kill_switch_revokes_active_streams_and_stale_clients(self):
        self.settings.proxy = self.https_proxy
        self.settings.require_protected_connection = True
        config = self.settings.to_runtime_config()
        self.streaming = asyncio.Event()
        async with MediaCore(config) as media:
            async with media.session.stream("GET", self.domain + "/stream", timeout=4) as response:
                stream = response.aiter_content()
                self.assertEqual(await anext(stream), b"begin")
                config.route_guard.revoke()
                with self.assertRaises(CurlError) as error:
                    await anext(stream)
                self.assertEqual(error.exception.code, 42)
            with self.assertRaises(SNILeak):
                await media.session.get(self.domain + "/stale")
            async with media.clone_for_retry(config) as clone:
                with self.assertRaises(SNILeak):
                    await clone.session.get(self.domain + "/stale-clone")
        await asyncio.wait_for(self.streaming.wait(), timeout=3)
        async with MediaCore(self.settings.to_runtime_config()) as resumed:
            self.assertEqual((await resumed.session.get(self.domain + "/fresh")).content, BODY)
        self.assertEqual(self.targets, [b"/stream", b"/fresh"])

    async def test_https_is_mandatory_at_every_hop_and_for_hls(self):
        self.settings.proxy = self.https_proxy
        async with MediaCore(self.settings.to_runtime_config()) as client:
            for url in ("http://origin.invalid", "ftp://origin.invalid", "file:///tmp/fixture",
                        "http://127.0.0.1:8080/", "https://origin.invalid:0/"):
                with self.subTest(url=url), self.assertRaises(SNILeak):
                    await client.session.get(url)
            for stream in (False, True):
                with self.assertRaises(SNILeak):
                    await client.session.get(self.domain + "/downgrade", stream=stream)
            self.assertEqual((await client.session.get(self.domain + "/relative")).content, BODY)
            self.assertEqual(self.targets, [b"/downgrade", b"/downgrade", b"/relative", b"/secure"])
            self.assertEqual(len(self.connections), 4)

    async def test_stalled_proxy_times_out_without_touching_a_reachable_origin(self):
        connected = asyncio.Event()

        async def stall(reader, writer):
            try:
                await reader.readuntil(b"\r\n\r\n")
                connected.set()
                await reader.read()
            finally:
                writer.close()

        self.settings.proxy = f"http://127.0.0.1:{await self.listen(stall, None)}"
        self.settings.require_protected_connection = True
        async with MediaCore(self.settings.to_runtime_config()) as media:
            with self.assertRaises(CurlError) as error:
                await media.session.get(self.local + "/blocked", timeout=1, stream=True)
        self.assertEqual(error.exception.code, 28)
        self.assertTrue(connected.is_set())
        self.assertFalse(self.targets or self.questions)

    async def test_stopped_proxy_recovers_without_touching_a_reachable_direct_endpoint(self):
        import socket

        from src.shared.route_guard import ProtectedTransfer

        self.settings.require_protected_connection = True
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
            self.settings.proxy = f"http://127.0.0.1:{port}"
            config = self.settings.to_runtime_config()
            async with MediaCore(config) as client:
                transfer = ProtectedTransfer(asyncio.Event())
                with transfer.attempt(), self.assertRaises(CurlError):
                    await client.session.get(self.local + "/unreachable", timeout=1)
                self.assertTrue(transfer.offline)
                self.assertFalse(self.targets or self.questions or self.connections)
        recovered = await asyncio.start_server(self.proxy, "127.0.0.1", port)
        async with recovered, MediaCore(config) as client:
            self.assertTrue(await transfer.retry())
            with transfer.attempt():
                response = await client.session.get(self.local + "/restored", timeout=2)
                self.assertEqual(response.content, BODY)
            self.assertFalse(transfer.offline)
            self.assertEqual(self.targets, [b"/restored"])
            self.assertEqual(len(self.connections), 1)
