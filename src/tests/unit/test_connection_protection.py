"""Network policy invariants, no Qt or external requests."""
from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from curl_cffi import CurlError

from src.cli.flows.settings import confirm_tls_exception
from src.cli.settings import CliSettings, SettingsStore
from src.shared.error_reporting import build_error_report
from src.shared.errors import SNILeak
from src.shared.logging_setup import protect_logs
from src.shared.network_policy import Connection
from src.shared.proxy_consent import ProxyConsent
from src.shared.proxy_probe import ProxyProbeError, probe_proxy, validate_proxy_url
from src.shared.route_guard import ProtectedTransfer, interrupted

PROXY = "https://127.0.0.1:8123"


class ConsentTests(unittest.IsolatedAsyncioTestCase):
    def test_proxy_authority_validation_preserves_encoded_credentials_and_ipv6(self):
        for url in ("https://u%40mail:p%3Ass%23%25@[2001:db8::1]:443/", "socks5h://localhost:1080",
                    "http://user:two%20words@host.example:8080"):
            self.assertEqual(validate_proxy_url(url), url)
        for authority in ("@host:80", ":secret@host:80", "u:secret@more@host:80", "host:80?", "host:80#",
                          "host:80/path", "host\\name:80", "host\0.local:80", "host:80\r", "host%00:80",
                          "[::1]extra:443", "user:secret%3@host:80", "host:65536"):
            with self.subTest(authority=authority), self.assertRaises(ProxyProbeError) as error:
                validate_proxy_url("https://" + authority)
            self.assertNotIn("secret", str(error.exception))

    async def test_conflicting_proxy_routes_stop_before_creating_a_session(self):
        for options, message in (({"require_ech": True}, "ECH"), ({"pq_mode": "strict"}, "Strict"),
                                 ({"service_transport": "tor_all"}, "Tor")):
            with self.subTest(options=options), patch("src.shared.proxy_probe.AsyncSession") as session:
                with self.assertRaisesRegex(ProxyProbeError, message):
                    await probe_proxy(CliSettings(**options), PROXY, 3, verify_ssl=True)
                session.assert_not_called()

    async def test_cli_explains_route_conflict_before_consent_wait(self):
        ctx = SimpleNamespace(settings=CliSettings(proxy=PROXY, require_ech=True), console=MagicMock())
        with patch("src.cli.flows.settings.print_error") as explain:
            self.assertFalse(await confirm_tls_exception(ctx))
        ctx.console.status.assert_not_called()
        self.assertIn("ECH", explain.call_args.args[-1])

    def test_deadline_is_monotonic_proxy_scoped_and_single_use(self):
        gate = ProxyConsent()
        with patch("src.shared.proxy_consent.time") as clock:
            clock.monotonic.return_value = 10
            gate.begin(PROXY)
            self.assertEqual(gate.remaining(PROXY), 30)
            clock.monotonic.return_value = 39.999
            self.assertEqual(gate.remaining(PROXY), 1)
            gate.tested(PROXY)
            clock.monotonic.return_value = 40
            self.assertEqual(gate.remaining(PROXY), 0)
            self.assertEqual(gate.remaining(PROXY + "0"), 30)
            self.assertFalse(gate.consume(PROXY))
            gate.begin(PROXY)
            clock.monotonic.return_value = 70
            gate.tested(PROXY)
            self.assertTrue(gate.consume(PROXY))
            self.assertFalse(gate.consume(PROXY))

    async def test_cli_waits_before_default_no_confirmation(self):
        ctx = SimpleNamespace(settings=CliSettings(proxy=PROXY), console=MagicMock())
        with (patch("src.shared.proxy_consent.time") as clock,
              patch("src.cli.flows.settings.asyncio.sleep", new_callable=AsyncMock) as sleep,
              patch("src.cli.flows.settings.questionary.confirm") as confirm):
            clock.monotonic.side_effect = [0, *range(31)]
            confirm.return_value.ask_async = AsyncMock(return_value=None)
            self.assertFalse(await confirm_tls_exception(ctx))
            self.assertEqual(sleep.await_count, 30)
            self.assertFalse(confirm.call_args.kwargs["default"])

    async def test_cli_consent_expires_if_the_route_changes_during_the_probe(self):
        for change in ({"proxy": "https://127.0.0.1:8124"}, {"proxy_auth": "new:credentials"},
                       {"proxy_ca_file": "new.pem"}, {"service_transport": "tor_all"}):
            ctx = SimpleNamespace(settings=CliSettings(proxy=PROXY), console=MagicMock())

            async def change_route(*args, **kwargs):
                ctx.settings = ctx.settings.overridden(**change)

            with (self.subTest(change=change), patch("src.shared.proxy_consent.time") as clock,
                  patch("src.cli.flows.settings.questionary.confirm") as confirm,
                  patch("src.shared.proxy_probe.probe_proxy", side_effect=change_route) as probe):
                clock.monotonic.side_effect = [0, 30, 30, 30]
                confirm.return_value.ask_async = AsyncMock(return_value=True)
                self.assertFalse(await confirm_tls_exception(ctx))
                probe.assert_awaited_once()
                self.assertTrue(ctx.settings.verify_ssl)

    def test_malformed_privacy_flags_are_not_treated_as_truthy_strings(self):
        for option in ("trust_environment", "require_protected_connection", "dns_over_https", "verify_ssl"):
            with self.subTest(option=option), self.assertRaises(ValueError):
                CliSettings(**{option: "false"}).to_runtime_config()

    def test_older_cli_profiles_and_edited_proxy_restore_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SettingsStore(Path(directory) / "settings.json")
            store.path.write_text(json.dumps({"proxy": PROXY, "verify_ssl": False}))
            settings = store.load()
            self.assertTrue(settings.verify_ssl)
            self.assertEqual(settings.proxy, PROXY)
            settings.verify_ssl = False
            store.save(settings)
            self.assertFalse(store.load().verify_ssl)
            self.assertTrue(settings.overridden(proxy="").verify_ssl)
            self.assertTrue(settings.overridden(proxy_auth="new:credentials").verify_ssl)
            store.path.write_text(store.path.read_text().replace(PROXY, "https://127.0.0.1:8124"))
            self.assertTrue(store.load().verify_ssl)


class PolicyTests(unittest.IsolatedAsyncioTestCase):
    def test_download_state_is_not_replayed_across_routes_or_after_manual_signout(self):
        from src.shared.download_recovery import new_checkpoint_session, prepare_public_checkpoint
        from src.shared.media_routing import checkpoint_scope

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, state, segments = root / "file.mp4", root / "states" / "item", root / "parts"
            settings = CliSettings()

            def prepare():
                prepare_public_checkpoint(path, state, segments, "https://example.test/video", "720",
                                          checkpoint_scope(settings))

            prepare()
            for reset in (False, True):
                state.write_text("signed_link")
                segments.mkdir()
                prepare()
                self.assertEqual(state.read_text(), "signed_link")
                if reset:
                    new_checkpoint_session(state.parent)
                else:
                    settings.proxy = PROXY
                prepare()
                self.assertFalse(state.exists() or segments.exists())
            self.assertEqual(len(list(state.parent.glob("item.unverified-*"))), 2)

    def test_doh_cannot_try_another_bootstrap_address_after_a_route_change(self):
        from curl_cffi.requests.exceptions import RequestException

        from src.shared.encrypted_dns import _exchange, resolver_endpoint
        from src.shared.route_guard import RouteGuard

        guard = RouteGuard()

        def first_request(*args, **kwargs):
            guard.revoke()
            raise RequestException("first address unavailable")

        with patch("src.shared.encrypted_dns.requests.Session") as session:
            send = session.return_value.__enter__.return_value.post
            send.side_effect = first_request
            with self.assertRaises(SNILeak):
                _exchange(b"query", resolver_endpoint("https://dns.google/dns-query"), None, guard)
            send.assert_called_once()

    def test_only_explicit_routes_qualify_and_local_dns_is_blocked(self):
        for config in ({}, {"trust_environment": True}, {"require_ech": True},
                       {"interface": "lo", "dns_over_https": False},
                       {"proxy": "socks5://127.0.0.1:9050", "dns_over_https": False},
                       {"proxy": "https://proxy.invalid", "dns_over_https": False}):
            with self.subTest(config=config), self.assertRaises(SNILeak):
                Connection.from_settings(CliSettings(**config, require_protected_connection=True))
        for config in ({"interface": "lo"}, {"proxy": PROXY, "dns_over_https": False},
                       {"proxy": "socks5h://127.0.0.1:9050", "dns_over_https": False}):
            conn = Connection.from_settings(CliSettings(**config, require_protected_connection=True, trust_environment=True))
            self.assertFalse(conn.trust_env)

    async def test_interruption_state_stays_with_its_job_and_stop_is_immediate(self):
        a, b = ProtectedTransfer(asyncio.Event()), ProtectedTransfer(asyncio.Event())

        async def child():
            interrupted(CurlError("connection reset", 56))

        with a.attempt():
            task = asyncio.create_task(child())
        with b.attempt():
            interrupted(CurlError("bad certificate", 60))
            await task
        self.assertTrue(a.offline)
        self.assertFalse(b.offline)
        a.delay = 30
        wait = asyncio.create_task(a.retry())
        await asyncio.sleep(0)
        a.stop.set()
        self.assertFalse(await asyncio.wait_for(wait, .5))

    def test_logs_and_reports_filter_material_after_formatting(self):
        values = ("socks5h://u:proxy_pass@proxy.invalid:1080", "https://host.invalid/file?sig=signed_secret",
                  "session_id=private_session", "{'X-Api-Key': 'private_key'}",
                  r"C:\Users\Alice\Documents\private.mov", "/home/bob/Downloads/private.mp4",
                  "Proxy-Authorization: Basic private_auth")
        logger = logging.Logger("isolated")
        stream = StringIO()
        logger.addHandler(logging.StreamHandler(stream))
        protect_logs(logger)
        try:
            raise RuntimeError("\n".join(values))
        except RuntimeError as error:
            logger.exception("Transfer of %s failed", values[1])
            report, _ = build_error_report(error, operation="download", location="test",
                                           context={"cookies": list(values), "url": values[1]})
        for secret in ("proxy_pass", "signed_secret", "private_session", "private_key", "Alice", "bob", "private_auth"):
            self.assertNotIn(secret, stream.getvalue())
            self.assertNotIn(secret, report)
        self.assertIn("RuntimeError", report)
