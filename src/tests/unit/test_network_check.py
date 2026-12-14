"""Opt-in connection checks use the selected route and return fixed status text."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from curl_cffi.const import CurlInfo
from curl_cffi.requests import AsyncSession

from src.cli.settings import CliSettings, SettingsStore
from src.shared.errors import SNILeak
from src.shared.network_check import EXIT_CHECK, METADATA, TRACE, check_network
from src.shared.service_transport import ServiceCore, ServicePolicy
from src.shared.tor_transport import MediaCore, runtime


def response(content=b"", *, proxied=False, status=200, **fields):
    return SimpleNamespace(status_code=status, content=content, infos={CurlInfo.USED_PROXY: int(proxied)},
                           json=lambda: fields)


class CheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_reports_only_evidence_from_this_request_without_sending_cookies(self):
        for evidence, expected in ((b"sni=encrypted", "confirmed ECH"), (b"sni=plaintext", "cleartext"),
                                   (b"other=sni=encrypted", "did not confirm")):
            with self.subTest(evidence=evidence), patch.object(AsyncSession, "request", autospec=True) as send:
                send.return_value = response(b"ip=192.0.2.1\n" + evidence)
                settings = CliSettings(verify_ssl=False)
                config = settings.to_runtime_config()
                config.cookies = {"session": "secret"}
                result = await check_network(config, settings)
                client, = send.await_args.args
                self.assertEqual(send.await_args.kwargs["url"], TRACE)
                self.assertEqual(send.await_args.kwargs["method"], "GET")
                self.assertFalse(client.cookies)
                self.assertTrue(send.await_args.kwargs["verify"])
                self.assertFalse(send.await_args.kwargs["allow_redirects"])
                self.assertTrue(send.await_args.kwargs["discard_cookies"])
                self.assertEqual(config.cookies, {"session": "secret"})
                self.assertTrue(config.verify_ssl)  # A proxy exception never applies to direct traffic.
                self.assertIn("directly", result[0])
                self.assertIn(expected, result[1])
                self.assertNotIn("192.0.2.1", str(result))

    async def test_hybrid_result_requires_exact_evidence(self):
        settings = CliSettings(pq_mode="strict")
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            for field in (b"kex=X25519", b"other=kex=X25519MLKEM768", b""):
                send.return_value = response(field)
                result = await check_network(settings.to_runtime_config(), settings)
                self.assertIn("could not confirm hybrid", result[0])
            send.return_value = response(b"sni=encrypted\nkex=X25519MLKEM768\n")
            result = await check_network(settings.to_runtime_config(), settings)
            self.assertIn("confirmed hybrid", result[-1])

    async def test_refuses_unverified_proxy_and_plaintext_in_required_mode(self):
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            send.return_value = response(b"sni=plaintext")
            settings = CliSettings(require_ech=True)
            self.assertIn("blocked", (await check_network(settings.to_runtime_config(), settings))[0])
            settings = CliSettings(proxy="https://proxy.invalid:443")
            self.assertIn("Could not verify", (await check_network(settings.to_runtime_config(), settings))[0])
            send.return_value = response(b"sni=plaintext", proxied=True)
            result = await check_network(settings.to_runtime_config(), settings)
            self.assertIn("used a proxy", result[0])
            self.assertIn("link to the proxy is encrypted", result[1])
            self.assertEqual(send.await_count, 3)

    async def test_tor_exit_requires_proxy_and_positive_exit_confirmation(self):
        settings = CliSettings(service_transport="tor_all")
        with patch.object(runtime, "ensure_ready", return_value="socks5h://127.0.0.1:19050"), \
                patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            for proxy, is_tor, message in ((False, True, "Could not verify"), (True, False, "could not confirm"),
                                           (True, True, "confirmed a Tor exit")):
                send.return_value = response(proxied=proxy, IsTor=is_tor, IP="192.0.2.1")
                result = await check_network(settings.to_runtime_config(), settings)
                self.assertEqual(send.await_args.kwargs["url"], EXIT_CHECK)
                self.assertIn(message, result[0])
                self.assertNotIn("192.0.2.1", str(result))

    async def test_service_only_tor_reports_independent_media_and_onion_results(self):
        settings = CliSettings(service_transport="tor")
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send, \
                patch.object(ServiceCore, "request", new_callable=AsyncMock) as request:
            send.side_effect = TimeoutError("sensitive")
            request.return_value = response(signed={})
            result = await check_network(settings.to_runtime_config(), settings)
            request.assert_awaited_once_with(METADATA, timeout=(90, 20))
            self.assertIn("Could not verify", result[0])
            self.assertIn("Reached", result[1])
            self.assertNotIn("sensitive", str(result))
            send.side_effect = None
            send.return_value = response(status=302)
            request.return_value = response()
            result = await check_network(settings.to_runtime_config(), settings)
            self.assertIn("Could not verify", result[0])
            self.assertIn("Could not reach", result[1])
            send.side_effect = asyncio.CancelledError
            with self.assertRaises(asyncio.CancelledError):
                await check_network(settings.to_runtime_config(), settings)
            self.assertEqual(request.await_count, 2)

    async def test_pending_upgrade_blocks_services_raw_media_and_checks_before_network(self):
        manager = Mock()
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            for mode in ("direct", "tor", "tor_all"):
                active = SimpleNamespace(service_transport=mode, network_choice_pending=True)
                config = CliSettings(service_transport=mode).to_runtime_config()
                with self.assertRaises(SNILeak):
                    ServicePolicy(active, manager=manager).route(METADATA)
                with self.assertRaises(SNILeak):
                    await check_network(config, active)
                async with MediaCore(config, settings=active, manager=manager) as core:
                    with self.assertRaises(SNILeak):
                        await core.session.get(TRACE, stream=True)
        manager.ensure_ready.assert_not_called()
        send.assert_not_awaited()


class DefaultsTests(unittest.TestCase):
    def test_only_new_cli_profiles_get_encrypted_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SettingsStore(Path(folder) / "settings.json")
            fresh = store.load(legacy_paths=[])
            self.assertTrue(fresh.dns_over_https and fresh.encrypted_client_hello)
            self.assertEqual(fresh.doh_endpoint, "https://doh.applied-privacy.net/query")
            self.assertEqual(fresh.to_runtime_config().dns_over_https, fresh.doh_endpoint)
            self.assertFalse(fresh.require_ech)
            self.assertEqual(store.load(), fresh)
            fresh.doh_endpoint = "https://resolver.invalid/custom#192.0.2.1"
            store.save(fresh)
            self.assertEqual(store.load().doh_endpoint, fresh.doh_endpoint)
            store.path.write_text("{}", encoding="utf-8")
            old = store.load()
            self.assertFalse(old.dns_over_https or old.encrypted_client_hello)
            self.assertEqual(old.doh_endpoint, "https://cloudflare-dns.com/dns-query")
            legacy = Path(folder) / "config.ini"
            for value in ("", "dns_over_https=true\nencrypted_ch=false\ndns_server=https://dns.invalid/query"):
                store.path.unlink()
                legacy.write_text("[Privacy]\n" + value, encoding="utf-8")
                migrated = store.load([legacy])
                self.assertEqual(migrated.dns_over_https, bool(value))
                self.assertFalse(migrated.encrypted_client_hello)
                if value:
                    self.assertEqual(migrated.doh_endpoint, "https://dns.invalid/query")
                else:
                    self.assertEqual(migrated.doh_endpoint, "https://cloudflare-dns.com/dns-query")
