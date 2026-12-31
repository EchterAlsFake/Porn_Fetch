"""Upgrade active profiles without silently changing their connection."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QMetaObject, QObject, QSettings, Qt
from PySide6.QtTest import QTest

from src.backend.config import SettingsManager
from src.tests.integration import test_mobile_onboarding as mobile


class NetworkChoiceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = str(Path(temporary.name) / "settings.ini")
        self.storage = QSettings(self.path, QSettings.IniFormat)

    def reopen(self):
        self.storage.sync()
        return SettingsManager(QSettings(self.path, QSettings.IniFormat))

    def legacy(self, enabled=True):
        self.storage.setValue("Privacy/sni_obfuscation", enabled)
        self.storage.setValue("Privacy/sni_obfuscation_strict", True)
        self.storage.setValue("Privacy/sni_obfuscation_strict_profile", "reverse")
        return self.reopen()

    def test_new_and_reset_profiles_use_applied_privacy_without_fallback(self):
        fresh = self.reopen()
        self.assertEqual(fresh.pq_mode, "prefer")
        self.assertEqual(fresh.dns_server, "https://doh.applied-privacy.net/query")
        self.assertEqual(fresh.fallback_dns, "")
        fresh.dns_server = "https://cloudflare-dns.com/dns-query"
        fresh.fallback_dns = "https://unfiltered.adguard-dns.com/dns-query"
        existing = self.reopen()
        self.assertEqual(existing.dns_server, "https://cloudflare-dns.com/dns-query")
        self.assertEqual(existing.fallback_dns, "https://unfiltered.adguard-dns.com/dns-query")
        existing.reset()
        reset = self.reopen()
        self.assertEqual(reset.dns_server, "https://doh.applied-privacy.net/query")
        self.assertEqual(reset.fallback_dns, "")

    def test_missing_dns_uses_current_defaults_and_explicit_choices_survive(self):
        self.storage.setValue("Privacy/dns_over_https", False)
        old = self.reopen()
        self.assertEqual(old.pq_mode, "prefer")
        self.assertEqual(old.dns_server, "https://doh.applied-privacy.net/query")
        self.assertEqual(old.fallback_dns, "")
        old.dns_server = "https://resolver.invalid/custom#192.0.2.1"
        old.fallback_dns = ""
        for mode in ("strict", "auto", "prefer"):
            old.pq_mode = mode
            new = self.reopen()
            self.assertEqual(new.pq_mode, mode)
            self.assertFalse(new.dns_over_https)
            self.assertEqual(new.dns_server, old.dns_server)
            self.assertEqual(new.fallback_dns, "")
        with self.assertRaises(ValueError):
            old.pq_mode = "unknown"
        self.storage.setValue("Privacy/pq_mode", "typo")
        self.assertEqual(self.reopen().pq_mode, "strict")

    def test_independent_explicit_dns_choices_and_missing_report_detail(self):
        from src.shared.error_reporting import ERROR_REPORT_CONSENT_VERSION
        self.storage.setValue("Misc/update_channel", "stable")
        self.storage.setValue("Misc/network_logging", True)
        self.storage.setValue("Misc/error_reporting_decided", True)
        self.storage.setValue("Misc/error_reporting_consent_version", ERROR_REPORT_CONSENT_VERSION)
        self.storage.setValue("Privacy/fallback_dns", "https://dns.quad9.net/dns-query")
        settings = self.reopen()
        self.assertTrue(settings.enable_logging)
        self.assertFalse(settings.error_reporting_full_traceback)
        self.assertEqual(settings.dns_server, "https://doh.applied-privacy.net/query")
        self.assertEqual(settings.fallback_dns, "https://dns.quad9.net/dns-query")
        self.storage.remove("Privacy/fallback_dns")
        self.storage.setValue("Privacy/dns_server", "https://dns.mullvad.net/dns-query")
        settings = self.reopen()
        self.assertEqual(settings.dns_server, "https://dns.mullvad.net/dns-query")
        self.assertEqual(settings.fallback_dns, "")

    def test_default_and_inactive_profiles_are_not_interrupted(self):
        fresh = self.reopen()
        self.assertTrue(fresh.dns_over_https and fresh.encrypted_ch)
        self.assertFalse(fresh.require_ech or fresh.network_choice_pending)
        fresh.encrypted_ch = False
        fresh.dns_over_https = False
        settings = self.legacy("false")
        self.assertFalse(settings.network_choice_pending)
        self.assertFalse(settings.dns_over_https or settings.encrypted_ch)
        self.assertFalse(any(key.startswith("Privacy/sni_") for key in self.storage.allKeys()))

    def test_old_insecure_profile_keeps_route_but_an_exception_cannot_follow_an_edit(self):
        proxy = "https://127.0.0.1:38443"
        self.storage.setValue("Privacy/proxy", proxy)
        self.storage.setValue("Privacy/proxy_ssl_verification", False)
        settings = self.reopen()
        self.assertEqual(settings.proxy, proxy)
        self.assertTrue(settings.proxy_ssl_verification)
        settings.apply_proxy_settings(proxy, False)
        self.assertFalse(self.reopen().proxy_ssl_verification)
        self.storage.setValue("Privacy/proxy", "https://127.0.0.1:38444")
        self.storage.sync()
        self.assertTrue(settings.proxy_ssl_verification)
        self.assertTrue(self.reopen().proxy_ssl_verification)

    def test_explicit_decision_survives_reload_and_cannot_be_replayed(self):
        for option in ("keep", "https", "tor_all", "ech"):
            with self.subTest(option=option):
                self.storage.clear()
                settings = self.legacy("1")
                self.assertTrue(settings.network_choice_pending)
                settings.service_transport = "tor"
                settings.apply_proxy_settings("", False)
                settings.encrypted_ch = False
                settings.dns_over_https = False
                proxy = "https://proxy.invalid:443"
                self.assertEqual(settings.choose_network_route(option, proxy), "")
                self.assertFalse(settings.network_choice_pending)
                settings.choose_network_route("tor_all")
                saved = self.reopen()
                self.assertFalse(saved.network_choice_pending)
                self.assertFalse(any(key.startswith("Privacy/sni_") for key in self.storage.allKeys()))
                self.assertEqual(saved.service_transport, "tor_all" if option == "tor_all" else "tor")
                self.assertEqual(saved.proxy, proxy if option == "https" else "")
                self.assertTrue(saved.proxy_ssl_verification)  # Direct routes cannot inherit a TLS bypass.
                self.assertEqual(saved.require_ech, option == "ech")
                self.assertFalse(saved.encrypted_ch or saved.dns_over_https)

    def test_switch_away_from_all_traffic_preserves_onion_services(self):
        settings = self.legacy()
        settings.service_transport = "tor_all"
        self.assertEqual(settings.choose_network_route("ech"), "")
        self.assertTrue(self.reopen().require_ech)
        self.assertEqual(self.reopen().service_transport, "tor")

    def test_pending_connection_blocks_the_final_setup_write(self):
        settings = self.legacy()
        settings.accept_application_license("Test license")
        settings.mark_license_offer_seen()
        settings.set_error_reporting_options(False, False)
        self.assertFalse(settings.finish_setup(False))
        self.assertFalse(self.reopen().setup_completed)
        self.assertEqual(settings.choose_network_route("keep"), "")
        self.assertTrue(settings.finish_setup(False))
        self.assertTrue(self.reopen().setup_completed)

    def test_invalid_choices_reset_and_proxy_conflicts_stay_blocked(self):
        settings = self.legacy()
        settings.reset()
        self.assertTrue(self.reopen().network_choice_pending)
        settings.proxy = "socks5h://localhost:9001"
        settings.require_ech = True
        for choice, url in (("bad", ""), ("keep", ""), ("ech", ""), ("https", "http://localhost:9001"),
                            ("https", "https://localhost"), ("https", "https://localhost:99/path")):
            self.assertTrue(settings.choose_network_route(choice, url))
            self.assertTrue(self.reopen().network_choice_pending)
            self.assertEqual(self.reopen().proxy, "socks5h://localhost:9001")
        self.assertEqual(settings.choose_network_route("tor_all"), "")
        self.assertEqual(self.reopen().proxy, "socks5h://localhost:9001")

    def test_route_changes_are_published_once_after_unlock(self):
        settings = self.legacy()
        settings.service_transport = "tor_all"
        settings.require_ech = True
        events = []
        for signal in (settings.serviceTransportChanged, settings.requireEchChanged, settings.proxyChanged,
                       settings.reloadClients):
            signal.connect(lambda value: events.append((value, settings.network_choice_pending)))
        proxy = "https://proxy.invalid:443"
        self.assertEqual(settings.choose_network_route("https", proxy), "")
        self.assertEqual(events, [("tor", False), (False, False), (proxy, False), ("https", False)])

    def test_failed_unlock_restores_profile_and_keeps_traffic_blocked(self):
        settings = self.legacy()
        settings.service_transport = "tor_all"
        reloads = []
        settings.reloadClients.connect(reloads.append)
        with patch.object(settings, "sync", side_effect=[None, OSError("unlock failed")]):
            self.assertTrue(settings.choose_network_route("https", "https://proxy.invalid:443"))
        self.assertTrue(settings.network_choice_pending)
        self.assertTrue(self.reopen().network_choice_pending)
        self.assertEqual(settings.service_transport, "tor_all")
        self.assertEqual(settings.proxy, "")
        self.assertEqual(reloads, [])

    def test_failed_storage_sync_does_not_unlock_traffic(self):
        self.legacy()
        invalid = Path(self.path) / "not-a-directory.ini"
        storage = QSettings(str(invalid), QSettings.IniFormat)
        storage.setValue("Privacy/sni_obfuscation", True)
        settings = SettingsManager(storage)
        self.assertTrue(settings.choose_network_route("keep"))
        self.assertTrue(settings.network_choice_pending)
        self.assertTrue(storage.value("Privacy/sni_obfuscation"))


class NetworkMigrationTests(mobile.OnboardingFixture):
    def test_remote_focus_moves_without_choosing_or_saving_a_route(self):
        self.settings._settings.setValue("Privacy/sni_obfuscation", True)
        self.settings.refresh()
        window = self.load("NetworkMigration { id: dialog; settings: appSettings }")
        popup = window.findChild(QObject, "networkMigration")
        for name in ("chooseTor", "chooseEch", "chooseHttps"):
            QTest.keyClick(window, Qt.Key_Down)
            self.assertEqual(window.activeFocusItem().objectName(), name)
            self.assertEqual(popup.property("choice"), "")
        QTest.keyClick(window, Qt.Key_Select)
        QTest.keyClick(window, Qt.Key_Down)
        self.assertEqual(window.activeFocusItem().objectName(), "migrationProxy")
        QTest.keyClick(window, Qt.Key_Up)
        QTest.keyClick(window, Qt.Key_Up)
        QTest.keyClick(window, Qt.Key_Enter)
        self.assertEqual(popup.property("choice"), "ech")
        self.assertTrue(self.settings.network_choice_pending)
        for _ in range(3):
            QTest.keyClick(window, Qt.Key_Down)
        self.assertEqual(window.activeFocusItem().objectName(), "migrationContinue")
        QTest.keyClick(window, Qt.Key_Enter)
        self.assertFalse(self.settings.network_choice_pending)
        self.assertTrue(self.settings.require_ech)
        self.assertEqual(self.warnings, [])

    def test_explicit_confirmation_required_even_after_escape(self):
        self.settings._settings.setValue("Privacy/sni_obfuscation", True)
        self.settings.refresh()
        window = self.load("NetworkMigration { id: dialog; settings: appSettings }")
        popup = window.findChild(QObject, "networkMigration")
        proceed = window.findChild(QObject, "migrationContinue")
        self.assertFalse(proceed.property("enabled"))
        QTest.keyClick(window, Qt.Key_Escape)
        self.assertTrue(popup.property("visible"))
        QMetaObject.invokeMethod(window.findChild(QObject, "chooseHttps"), "click")
        self.assertFalse(proceed.property("enabled"))
        window.findChild(QObject, "migrationProxy").setProperty("text", "http://localhost:8080")
        QMetaObject.invokeMethod(proceed, "click")
        self.assertTrue(window.findChild(QObject, "migrationError").property("visible"))
        self.assertTrue(popup.property("visible"))
        QMetaObject.invokeMethod(window.findChild(QObject, "chooseTor"), "click")
        self.assertEqual(window.findChild(QObject, "migrationProxy").property("text"), "")
        self.assertTrue(self.settings.network_choice_pending)
        self.assertFalse(window.findChild(QObject, "migrationError").property("visible"))
        self.assertTrue(proceed.property("enabled"))
        QMetaObject.invokeMethod(proceed, "click")
        QTest.qWait(250)
        self.assertFalse(popup.property("visible"))
        saved = SettingsManager(QSettings(self.path, QSettings.IniFormat))
        self.assertFalse(saved.network_choice_pending)
        self.assertEqual(saved.service_transport, "tor_all")
        self.assertEqual(self.warnings, [])
