"""Preference cleanup works with minimal Qt installations, including iOS build hosts."""
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

from PySide6.QtCore import QSettings

from src.backend.profile_migrations import initialize_profile


class ProfileDefaultsTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = QSettings(str(Path(folder) / "settings.ini"), QSettings.IniFormat)

    def test_unrelated_preferences_do_not_freeze_defaults(self):
        self.store.setValue("AppleLanguages", ["de"])
        self.store.setValue("Misc/update_checks", False)
        initialize_profile(self.store)
        self.assertEqual(self.store.allKeys(), ["AppleLanguages", "Misc/update_checks"])

    def test_explicit_choices_are_kept_once(self):
        for enabled, services, expected in ((True, True, "tor"), (True, False, "direct"), (False, True, "direct")):
            with self.subTest(enabled=enabled, services=services):
                self.store.clear()
                self.store.setValue("Privacy/enable_tor", enabled)
                self.store.setValue("Privacy/enable_tor_server_routing", services)
                self.store.setValue("UI/language", 2)
                initialize_profile(self.store)
                initialize_profile(self.store)
                self.assertEqual(self.store.allKeys(), ["Privacy/service_transport", "UI/language_locale"])
                self.assertEqual(self.store.value("Privacy/service_transport"), expected)
                self.assertEqual(self.store.value("UI/language_locale"), "de_DE")

    def test_new_choices_take_precedence_and_pending_route_survives(self):
        self.store.setValue("Privacy/service_transport", "tor_all")
        self.store.setValue("Privacy/enable_tor", False)
        self.store.setValue("UI/language_locale", "fr")
        self.store.setValue("UI/language", 2)
        self.store.setValue("Privacy/sni_obfuscation", True)
        initialize_profile(self.store)
        self.assertEqual(self.store.value("Privacy/service_transport"), "tor_all")
        self.assertEqual(self.store.value("UI/language_locale"), "fr")
        self.assertTrue(self.store.value("Privacy/network_choice_pending"))
        self.assertFalse(self.store.contains("Privacy/sni_obfuscation"))

    def test_string_switches_use_the_same_conversions_as_current_settings(self):
        for enabled, services, expected in (("off", "yes", "direct"), ("on", " NO ", "direct"),
                                            ("yes", "1", "tor"), ("true", None, "tor")):
            with self.subTest(enabled=enabled, services=services):
                self.store.clear()
                self.store.setValue("Privacy/enable_tor", enabled)
                if services is not None:
                    self.store.setValue("Privacy/enable_tor_server_routing", services)
                initialize_profile(self.store)
                self.assertEqual(self.store.value("Privacy/service_transport"), expected)

    def test_invalid_language_indexes_leave_the_default_unset(self):
        for index in (True, 2.7, float("inf"), float("nan"), -1, 999, "bad"):
            with self.subTest(index=index):
                self.store.setValue("UI/language", index)
                initialize_profile(self.store)
                self.assertFalse(self.store.contains("UI/language"))
                self.assertFalse(self.store.contains("UI/language_locale"))

    @unittest.skipUnless(sys.platform == "darwin", "Requires native Apple preferences")
    def test_native_apple_settings(self):
        settings = QSettings("PFProfileTest" + uuid.uuid4().hex, "Test")
        self.addCleanup(settings.sync)
        self.addCleanup(settings.clear)
        initialize_profile(settings)
        settings.setFallbacksEnabled(False)
        self.assertFalse(settings.contains("Privacy/dns_server"))
        self.assertFalse(settings.contains("Privacy/fallback_dns"))
