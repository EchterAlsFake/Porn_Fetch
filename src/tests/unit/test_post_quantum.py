"""Contract for the key exchange policy, independent of Qt or public servers."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from curl_cffi import CurlError, CurlOpt, CurlSslVersion
from curl_cffi.requests import AsyncSession

from src.cli.settings import CliSettings, SettingsStore
from src.shared import post_quantum as pq
from src.shared.dns_providers import DOH_PROVIDERS
from src.shared.encrypted_dns import resolver_endpoint
from src.shared.errors import SNILeak
from src.shared.media_routing import checkpoint_scope, session_identity
from src.shared.network_policy import Connection
from src.shared.service_transport import ServicePolicy
from src.shared.tor_transport import MediaCore


class KeyExchangeTests(unittest.TestCase):
    def test_auto_leaves_browser_defaults_and_prefer_has_a_classical_fallback(self):
        self.assertEqual(pq.tls_options("auto"), {})
        prefer = pq.tls_options("prefer")
        self.assertEqual(prefer[CurlOpt.SSL_EC_CURVES].split(b":")[:2], [pq.HYBRID, b"X25519"])
        self.assertNotIn(CurlOpt.SSLVERSION, prefer)
        strict = pq.tls_options("strict")
        self.assertEqual(strict[CurlOpt.SSL_EC_CURVES], pq.HYBRID)
        self.assertEqual(strict[CurlOpt.SSLVERSION] & 0xFFFF, CurlSslVersion.TLSv1_3)
        self.assertEqual(strict[CurlOpt.SSL_SESSIONID_CACHE], 0)
        self.assertEqual(strict[CurlOpt.SSL_VERIFYHOST], 2)
        self.assertEqual(strict[CurlOpt.SSL_VERIFYPEER], 1)
        with patch.object(pq, "native_doh_guard", return_value=True):
            self.assertIs(pq.tls_options("strict")[CurlOpt.SSL_CTX_FUNCTION], True)

    def test_unknown_backend_and_invalid_modes_cannot_silently_downgrade(self):
        with patch.object(pq, "supported_backend", return_value=False):
            self.assertFalse(pq.tls_options("prefer"))
            with self.assertRaises(pq.PostQuantumError):
                pq.tls_options("strict")
            with self.assertRaises(pq.PostQuantumError):
                Connection.from_settings(CliSettings(pq_mode="strict"))
        with self.assertRaises(pq.PostQuantumError):
            pq.tls_options("typo")
        with self.assertRaises(ValueError):
            CliSettings(pq_mode="typo").to_runtime_config()

    def test_cli_migration_and_strict_runtime_overrides_preserve_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text('{"dns_over_https":false,"doh_endpoint":"https://resolver.invalid/dns#127.0.0.1"}')
            store = SettingsStore(path)
            old = store.load()
            self.assertEqual(old.pq_mode, "prefer")
            strict = old.overridden(pq_mode="strict", custom_ja3="custom", http_version="v3")
            store.save(strict)
            saved = store.load()
            config = saved.to_runtime_config()
            self.assertEqual(config.dns_over_https, old.doh_endpoint)
            self.assertEqual(config.http_version, "v2")
            self.assertIsNone(config.custom_ja3)
            self.assertTrue(config.verify_ssl)
            self.assertFalse(saved.dns_over_https)
            self.assertEqual((saved.http_version, saved.custom_ja3), ("v3", "custom"))
            self.assertNotEqual(checkpoint_scope(old), checkpoint_scope(saved))
            self.assertNotEqual(session_identity(old), session_identity(saved))
            self.assertEqual(session_identity(old), session_identity(saved.overridden(pq_mode="auto")))
            self.assertIsNone(saved.overridden(pq_mode="auto").to_runtime_config().dns_over_https)

    def test_all_presets_bootstrap_without_system_dns(self):
        for name, url in DOH_PROVIDERS.items():
            with self.subTest(provider=name):
                endpoint, host, port, addresses = resolver_endpoint(url)
                self.assertEqual(endpoint, url)
                self.assertEqual(port, 443)
                self.assertTrue(addresses)
                if name == "Applied Privacy":
                    self.assertEqual(host, "doh.applied-privacy.net")
                    self.assertEqual(addresses, ("146.255.56.98", "2a02:1b8:10:234::2"))
                    self.assertEqual(resolver_endpoint(url + "#192.0.2.1"), (url, host, port, ("192.0.2.1",)))

    def test_proxy_policy_and_resolver_bootstrap(self):
        for scheme in ("socks5", "socks5h", "http", "https"):
            with self.assertRaises(pq.PostQuantumError):
                Connection.from_settings(CliSettings(proxy=scheme + "://127.0.0.1:8080", pq_mode="strict"))
        with patch.dict(os.environ, {"all_proxy": "http://127.0.0.1:1234"}):
            self.assertEqual(Connection.from_settings(CliSettings(pq_mode="strict")).request_proxy, "")
            with self.assertRaises(pq.PostQuantumError):
                Connection.from_settings(CliSettings(pq_mode="strict", trust_environment=True))
        _, host, _, addresses = resolver_endpoint("https://unfiltered.adguard-dns.com/dns-query")
        self.assertEqual(host, "unfiltered.adguard-dns.com")
        self.assertIn("94.140.14.140", addresses)
        self.assertIn("2a10:50c0::2:ff", addresses)


class MediaHandshakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_generic_tls_error_does_not_blame_hybrid_when_ech_is_also_required(self):
        for mode, ech, code, error_type, message in (
            ("strict", True, 35, SNILeak, "both ECH and post-quantum TLS"),
            ("strict", True, 101, SNILeak, "Required ECH"),
            ("strict", False, 6, pq.PostQuantumError, "Retry or check that the resolver is reachable"),
            ("strict", True, 59, pq.PostQuantumError, "post-quantum"),
            ("strict", False, 35, pq.PostQuantumError, "post-quantum"),
            ("prefer", True, 35, SNILeak, "Required ECH"),
        ):
            settings = CliSettings(pq_mode=mode, require_ech=ech)
            with self.subTest(mode=mode, ech=ech, code=code), patch.object(AsyncSession, "request") as send:
                send.side_effect = CurlError("TLS failure", code=code)
                async with MediaCore(settings.to_runtime_config()) as core:
                    with self.assertRaisesRegex(error_type, message) as caught:
                        await core.session.get("https://origin.invalid/")
                self.assertIs(type(caught.exception), error_type)
                self.assertIs(caught.exception.__cause__, send.side_effect)
                send.assert_awaited_once()


class TorPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_mode_change_during_tor_start_cannot_send_on_the_old_session(self):
        from src.shared.tor_runtime import TorUnavailable

        settings = CliSettings(service_transport="tor_all")
        manager = Mock()

        def start():
            settings.pq_mode = "strict"
            return "socks5h://127.0.0.1:19050"

        manager.ensure_ready.side_effect = start
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            async with MediaCore(settings.to_runtime_config(), settings=settings, manager=manager) as core:
                with self.assertRaises(TorUnavailable):
                    await core.session.get("https://origin.invalid/")
                send.assert_not_awaited()

    async def test_hybrid_inside_tor_without_app_dns_and_no_onion_fallback(self):
        settings = CliSettings(service_transport="tor_all", pq_mode="strict",
                               proxy="https://unused.invalid:80", doh_endpoint="invalid")
        manager = Mock()
        manager.ensure_ready.return_value = "socks5h://127.0.0.1:19050"
        with self.assertRaises(pq.PostQuantumError):
            ServicePolicy(settings, manager=manager).route("https://api.pornfetch.to/")
        manager.ensure_ready.assert_not_called()
        config = settings.to_runtime_config()
        self.assertIsNone(config.dns_over_https)
        with patch.object(AsyncSession, "request", new_callable=AsyncMock) as send:
            send.return_value = Mock(url="https://origin.invalid/")
            async with MediaCore(config, settings=settings, manager=manager) as core:
                await core.session.get("https://origin.invalid/", verify=False, doh_url="invalid", ja3="invalid")
                self.assertEqual(core.session.curl_options[CurlOpt.SSL_EC_CURVES], pq.HYBRID)
                kwargs = send.await_args.kwargs
                self.assertTrue(kwargs["verify"])
                self.assertEqual(kwargs["proxy"], manager.ensure_ready.return_value)
                self.assertFalse({"dns", "doh_url", "ja3"} & kwargs.keys())
