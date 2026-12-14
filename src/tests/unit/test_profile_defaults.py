"""Regression coverage for Apple preferences visible before the first launch."""
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings

from src.backend.profile_defaults import initialize_profile
from src.shared.dns_providers import DEFAULT_DOH_ENDPOINT


class ApplePreferences(QSettings):
    """Expose global preferences on other platforms just as Apple stores do."""

    inherited = ("AppleLanguages",)

    def allKeys(self):
        return super().allKeys() + (list(self.inherited) if self.fallbacksEnabled() else [])


class ProfileDefaultsTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.store = ApplePreferences(str(Path(folder) / "settings.ini"), QSettings.IniFormat)
        self.enterContext(patch("src.shared.version.BUILD_CHANNEL", "beta"))

    def check_new_store(self, settings):
        initialize_profile(settings)
        self.assertEqual(settings.value("Misc/update_channel"), "beta")
        self.assertEqual(settings.value("Privacy/dns_server"), DEFAULT_DOH_ENDPOINT)
        self.assertEqual(settings.value("Privacy/fallback_dns"), "")

    def test_ios_global_keys_do_not_select_legacy_resolvers(self):
        with patch.object(sys, "platform", "ios"):
            self.assertTrue(self.store.allKeys())
            self.check_new_store(self.store)
            self.assertTrue(self.store.fallbacksEnabled())
            self.store.setValue("Privacy/dns_server", "https://example.test/query")
            initialize_profile(self.store)
            self.assertEqual(self.store.value("Privacy/dns_server"), "https://example.test/query")

    def test_existing_apple_profile_keeps_implicit_dns(self):
        with patch.object(sys, "platform", "darwin"):
            self.store.setValue("Misc/update_checks", False)
            initialize_profile(self.store)
            self.assertEqual(self.store.value("Misc/update_channel"), "stable")
            self.assertFalse(self.store.contains("Privacy/dns_server"))
            self.assertFalse(self.store.contains("Privacy/fallback_dns"))
            self.assertTrue(self.store.fallbacksEnabled())

    def test_inherited_apple_resolver_is_not_shadowed(self):
        with patch.object(sys, "platform", "ios"):
            self.store.inherited = ("Privacy/dns_server",)
            initialize_profile(self.store)
            self.store.setFallbacksEnabled(False)
            self.assertFalse(self.store.contains("Privacy/dns_server"))
            self.assertFalse(self.store.contains("Privacy/fallback_dns"))

    @unittest.skipUnless(sys.platform == "darwin", "Requires native Apple preferences")
    def test_native_apple_settings(self):
        # The iOS workflow runs this on macOS with the same Qt version.
        settings = QSettings("PFProfileTest" + uuid.uuid4().hex, "Test")
        self.addCleanup(settings.sync)
        self.addCleanup(settings.clear)
        self.check_new_store(settings)
        self.assertTrue(settings.fallbacksEnabled())
