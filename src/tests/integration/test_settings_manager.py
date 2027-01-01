from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings, QUrl

from src.backend.config import SettingsManager


class TestSettingsManagerComprehensive(unittest.TestCase):
    """Direct unit tests for 100% branch and edge-case coverage on SettingsManager."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.ini_path = Path(self.temp_dir.name) / "manager_test.ini"
        self.qsettings = QSettings(str(self.ini_path), QSettings.Format.IniFormat)
        self.manager = SettingsManager(self.qsettings)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_ios_download_directory_follows_app_container_after_update(self):
        downloads = "/var/mobile/Containers/Data/Application/new/Documents/Downloads"
        with (patch("src.backend.config.sys.platform", "ios"),
              patch("src.backend.config.QStandardPaths.writableLocation", return_value=downloads)):
            self.assertEqual(self.manager.output_path, downloads)
            self.qsettings.setValue("Video/output_path", downloads.replace("/new/", "/old/"))
            self.assertEqual(self.manager.output_path, downloads)
            self.manager.output_path = "/custom"
            self.assertEqual(self.manager.output_path, "/custom")

    def test_invalid_storage_values_are_safe_without_rewriting_the_profile(self):
        for value in (" 1 ", "YES", "On", " true "):
            self.qsettings.setValue("Test/bool", value)
            self.assertTrue(self.manager.get_bool("Test/bool"))
        for value in (" 0 ", "no", "Off", " false "):
            self.qsettings.setValue("Test/bool", value)
            self.assertFalse(self.manager.get_bool("Test/bool", True))
        self.qsettings.setValue("Privacy/dns_over_https", "invalid")
        self.assertTrue(self.manager.dns_over_https)
        self.qsettings.setValue("Privacy/network_choice_pending", "invalid")
        self.manager.refresh()
        self.assertTrue(self.manager.network_choice_pending)
        for value in ("NaN", "-inf", float("inf")):
            self.qsettings.setValue("Test/number", value)
            self.assertEqual(self.manager.get_int("Test/number", 9), 9)
            self.assertEqual(self.manager.get_float("Test/number", 1.5), 1.5)
        for key, name, invalid, expected in (
            ("Video/quality", "quality", -5, 5),
            ("Misc/log_level", "log_level", 999, 0),
            ("Video/locale", "locale", "unsupported", "en-US"),
            ("Library/metadata_layout", "metadata_layout", "broken", "alongside"),
            ("Misc/http_version", "http_version", "invalid", "v2"),
            ("UI/core_style", "core_style", "unknown", "Material"),
            ("UI/accent_color", "accent_color", "invalid", "#6366f1"),
            ("UI/accent_color", "accent_color", "#00ff9800", "#6366f1"),
        ):
            with self.subTest(key=key):
                self.qsettings.setValue(key, invalid)
                self.assertEqual(getattr(self.manager, name), expected)
                self.assertEqual(self.qsettings.value(key), invalid)

    def test_custom_opaque_accents_are_normalized_before_notifying(self):
        changes = []
        self.manager.accentColorChanged.connect(changes.append)
        self.manager.accent_color = "#AB12CD"
        self.manager.accent_color = "#ab12cd"
        self.assertEqual(self.manager.accent_color, "#ab12cd")
        self.manager.accent_color = "transparent"
        self.assertEqual(self.qsettings.value("UI/accent_color"), "#6366f1")
        self.assertEqual(changes, ["#ab12cd", "#6366f1"])

    def test_performance_bounds_on_read_and_write(self):
        for name in ("download_workers", "videos_concurrency", "pages_concurrency", "parallel_downloads", "timeout"):
            with self.subTest(name=name):
                key = "Performance/" + ("semaphore" if name == "parallel_downloads" else name)
                self.qsettings.setValue(key, 0)
                self.assertEqual(getattr(self.manager, name), 1)
                setattr(self.manager, name, 5)
                setattr(self.manager, name, -2)
                self.assertEqual(self.qsettings.value(key), 1)
        self.manager.download_workers = 9999
        self.assertEqual(self.manager.download_workers, 100)
        self.manager.speed_limit = float("nan")
        self.assertEqual(self.manager.speed_limit, 0.0)
        for name in ("processing_delay", "network_delay", "result_limit", "retries", "response_cache_size",
                     "segment_cache_ttl", "speed_limit"):
            setattr(self.manager, name, 0)
            self.assertEqual(getattr(self.manager, name), 0)

    def test_accessibility_no_ops_and_processing_delay_do_not_refresh_clients(self):
        changes, reloads = [], []
        self.manager.accessibilityChanged.connect(lambda: changes.append(True))
        self.manager.reloadClients.connect(reloads.append)
        for name in ("car_controls", "high_contrast", "reduced_motion"):
            setattr(self.manager, name, False)
            setattr(self.manager, name, True)
            setattr(self.manager, name, True)
        self.assertEqual(len(changes), 3)
        self.manager.processing_delay = 1
        self.assertEqual(reloads, [])
        self.manager.download_workers = 4
        self.assertEqual(reloads, [4])

    def test_invalid_video_selection_can_be_replaced(self):
        valid = {"title": {"op": "contains", "literal": "test"}}
        for saved in ("{bad", "null", "[]", '{"title":3}', '{"date":{"op":"max","hi":[]}}'):
            with self.subTest(saved=saved):
                self.qsettings.setValue("VideoSelection/v1", saved)
                self.assertEqual(self.manager.video_selection(), {})
                self.manager.edit_video_selection(valid)
                self.assertEqual(self.manager.video_selection(), valid)

    def test_failed_writes_do_not_announce_or_keep_unsaved_choices(self):
        self.ini_path.touch()
        storage = QSettings(str(self.ini_path / "blocked.ini"), QSettings.IniFormat)
        manager = SettingsManager(storage)
        changes = []
        manager.setupChanged.connect(lambda: changes.append("setup"))
        manager.reloadClients.connect(changes.append)
        manager.accept_application_license("test")
        manager.mark_license_offer_seen()
        manager.set_error_reporting_consent(True)
        self.assertFalse(manager.finish_setup(False))
        self.assertFalse(manager.license_accepted or manager.error_reporting_decided or manager.enable_logging)
        self.assertFalse(manager.apply_proxy_settings("https://proxy.invalid:443", True))
        self.assertEqual(manager.proxy, "")
        storage.setValue("Performance/download_workers", 3)
        self.assertFalse(manager.reset())
        self.assertEqual(manager.download_workers, 3)
        self.assertEqual(changes, [])
        with self.assertRaises(OSError):
            manager.sync()

    def test_malformed_ini_cannot_be_overwritten_by_reset(self):
        path = self.ini_path.with_name("malformed.ini")
        original = b"[Misc\nnetwork_logging=true\n[Video]\nquality=9\n"
        path.write_bytes(original)
        settings = SettingsManager(QSettings(str(path), QSettings.IniFormat))
        with self.assertRaises(OSError):
            settings.sync()
        self.assertFalse(settings.reset())
        self.assertEqual(path.read_bytes(), original)

    def test_proxy_save_failure_never_reports_applied(self):
        from src.backend.network_controller import apply_proxy

        backend = Mock()
        backend._proxy_ca.return_value = ""
        with patch.object(self.manager, "sync", side_effect=OSError("read only")):
            apply_proxy(backend, self.manager, "https://proxy.invalid:443", True)
        backend.proxyTestFailed.emit.assert_called_once()
        backend.proxyApplied.emit.assert_not_called()
        self.assertEqual(self.manager.proxy, "")

    def test_android_tracking_stays_disabled_with_old_settings(self) -> None:
        self.qsettings.setValue("Video/track_videos", True)
        changed = []
        self.manager.trackVideosChanged.connect(changed.append)
        with patch("src.backend.config.IS_ANDROID", True):
            self.assertFalse(self.manager.track_videos)
            self.manager.track_videos = True
            self.assertFalse(self.manager.track_videos)
        self.assertEqual(changed, [])

        # Do not erase existing settings or history: desktop settings still work normally.
        with patch("src.backend.config.IS_ANDROID", False):
            self.assertTrue(self.manager.track_videos)

    def test_getters_with_type_fallbacks(self) -> None:
        # get_bool
        self.manager._settings.setValue("Test/bool_true", True)
        self.manager._settings.setValue("Test/bool_str_true", "True")
        self.manager._settings.setValue("Test/bool_str_false", "false")
        self.manager._settings.setValue("Test/bool_int", 1)
        self.assertTrue(self.manager.get_bool("Test/bool_true"))
        self.assertTrue(self.manager.get_bool("Test/bool_str_true"))
        self.assertFalse(self.manager.get_bool("Test/bool_str_false"))
        self.assertTrue(self.manager.get_bool("Test/bool_int"))
        self.assertFalse(self.manager.get_bool("Test/non_existent", False))
        self.assertTrue(self.manager.get_bool("Test/non_existent", True))

        # get_int
        self.manager._settings.setValue("Test/int_val", 42)
        self.manager._settings.setValue("Test/int_str", "100")
        self.manager._settings.setValue("Test/int_invalid", "not_a_number")
        self.assertEqual(self.manager.get_int("Test/int_val"), 42)
        self.assertEqual(self.manager.get_int("Test/int_str"), 100)
        self.assertEqual(self.manager.get_int("Test/int_invalid", 7), 7)
        self.assertEqual(self.manager.get_int("Test/missing", 99), 99)

        # get_float
        self.manager._settings.setValue("Test/float_val", 3.14)
        self.manager._settings.setValue("Test/float_str", "2.718")
        self.manager._settings.setValue("Test/float_invalid", "not_float")
        self.assertAlmostEqual(self.manager.get_float("Test/float_val"), 3.14)
        self.assertAlmostEqual(self.manager.get_float("Test/float_str"), 2.718)
        self.assertAlmostEqual(self.manager.get_float("Test/float_invalid", 1.23), 1.23)
        self.assertAlmostEqual(self.manager.get_float("Test/missing", 0.5), 0.5)

        # get_str
        self.manager._settings.setValue("Test/str_val", "hello")
        self.assertEqual(self.manager.get_str("Test/str_val"), "hello")
        self.assertEqual(self.manager.get_str("Test/missing", "default_str"), "default_str")

    def test_path_helpers(self) -> None:
        url = self.manager.path_to_file_url("/tmp/test/path")
        self.assertTrue(url.isLocalFile())
        self.assertIn("test/path", url.toLocalFile())

        parent_url = self.manager.parent_directory_url("/tmp/test/path/file.txt")
        self.assertTrue(parent_url.isLocalFile())
        self.assertIn("test/path", parent_url.toLocalFile())

        local = self.manager.local_path_from_url(QUrl.fromLocalFile("/tmp/sample"))
        self.assertTrue(local.endswith("sample"))

        empty_local = self.manager.local_path_from_url(QUrl(""))
        self.assertEqual(empty_local, "")

    def test_no_op_setters_when_value_unchanged(self) -> None:
        """Verifies that setting a property to its current value does not re-emit signals."""
        signals_emitted = []
        self.manager.qualityChanged.connect(lambda v: signals_emitted.append("quality"))
        self.manager.modelVideosChanged.connect(lambda v: signals_emitted.append("model_videos"))
        self.manager.localeChanged.connect(lambda v: signals_emitted.append("locale"))
        self.manager.strictEnforcementChanged.connect(lambda v: signals_emitted.append("strict_enforcement"))
        self.manager.resultLimitChanged.connect(lambda v: signals_emitted.append("result_limit"))
        self.manager.outputPathChanged.connect(lambda v: signals_emitted.append("output_path"))
        self.manager.writeMetadataChanged.connect(lambda v: signals_emitted.append("write_metadata"))
        self.manager.skipExistingFilesChanged.connect(lambda v: signals_emitted.append("skip_existing_files"))
        self.manager.trackVideosChanged.connect(lambda v: signals_emitted.append("track_videos"))
        self.manager.pocketbaseDataPathChanged.connect(lambda v: signals_emitted.append("pocketbase_data_path"))
        self.manager.downloadWorkersChanged.connect(lambda v: signals_emitted.append("download_workers"))
        self.manager.networkDelayChanged.connect(lambda v: signals_emitted.append("network_delay"))
        self.manager.parallelDownloadsChanged.connect(lambda v: signals_emitted.append("parallel_downloads"))
        self.manager.retriesChanged.connect(lambda v: signals_emitted.append("retries"))
        self.manager.timeoutChanged.connect(lambda v: signals_emitted.append("timeout"))
        self.manager.processingDelayChanged.connect(lambda v: signals_emitted.append("processing_delay"))
        self.manager.speedLimitChanged.connect(lambda v: signals_emitted.append("speed_limit"))
        self.manager.videosConcurrencyChanged.connect(lambda v: signals_emitted.append("videos_concurrency"))
        self.manager.pagesConcurrencyChanged.connect(lambda v: signals_emitted.append("pages_concurrency"))
        self.manager.responseCacheSizeChanged.connect(lambda v: signals_emitted.append("response_cache_size"))
        self.manager.responseCacheTTLChanged.connect(lambda v: signals_emitted.append("response_cache_ttl"))
        self.manager.segmentCacheSizeChanged.connect(lambda v: signals_emitted.append("segment_cache_size"))
        self.manager.segmentCacheTTLChanged.connect(lambda v: signals_emitted.append("segment_cache_ttl"))
        self.manager.requestInitialRetryDelayChanged.connect(lambda v: signals_emitted.append("request_initial_retry_delay"))
        self.manager.requestRetryMaxDelayChanged.connect(lambda v: signals_emitted.append("request_retry_max_delay"))
        self.manager.requestRetryMultiplierChanged.connect(lambda v: signals_emitted.append("request_retry_multiplier"))
        self.manager.requestRetryJitterChanged.connect(lambda v: signals_emitted.append("request_retry_jitter"))
        self.manager.updateChecksChanged.connect(lambda v: signals_emitted.append("update_checks"))
        self.manager.supressErrorsChanged.connect(lambda v: signals_emitted.append("supress_errors"))
        self.manager.trustEnvironmentChanged.connect(lambda v: signals_emitted.append("trust_environment"))
        self.manager.debugModeChanged.connect(lambda v: signals_emitted.append("debug_mode"))
        self.manager.logLevelChanged.connect(lambda v: signals_emitted.append("log_level"))
        self.manager.httpVersionChanged.connect(lambda v: signals_emitted.append("http_version"))
        self.manager.impersonationChanged.connect(lambda v: signals_emitted.append("impersonation"))
        self.manager.customJA3Changed.connect(lambda v: signals_emitted.append("custom_ja3"))
        self.manager.interfaceChanged.connect(lambda v: signals_emitted.append("interface"))
        self.manager.anonymousModeChanged.connect(lambda v: signals_emitted.append("anonymous_mode"))
        self.manager.encryptedCHChanged.connect(lambda v: signals_emitted.append("encrypted_ch"))
        self.manager.dnsOverHTTPSChanged.connect(lambda v: signals_emitted.append("dns_over_https"))
        self.manager.serviceTransportChanged.connect(lambda v: signals_emitted.append("service_transport"))
        self.manager.dnsServerChanged.connect(lambda v: signals_emitted.append("dns_server"))
        self.manager.fallbackDNSChanged.connect(lambda v: signals_emitted.append("fallback_dns"))
        self.manager.proxyChanged.connect(lambda v: signals_emitted.append("proxy"))
        self.manager.proxySSLVerificationChanged.connect(lambda v: signals_emitted.append("proxy_ssl_verification"))
        self.manager.languageChanged.connect(lambda v: signals_emitted.append("language"))
        self.manager.fontSizeChanged.connect(lambda v: signals_emitted.append("font_size"))
        self.manager.coreStyleChanged.connect(lambda v: signals_emitted.append("core_style"))
        self.manager.darkModeChanged.connect(lambda v: signals_emitted.append("dark_mode"))
        self.manager.accentColorChanged.connect(lambda v: signals_emitted.append("accent_color"))

        # Re-assign current values
        self.manager.quality = self.manager.quality
        self.manager.model_videos = self.manager.model_videos
        self.manager.locale = self.manager.locale
        self.manager.strict_enforcement = self.manager.strict_enforcement
        self.manager.result_limit = self.manager.result_limit
        self.manager.output_path = self.manager.output_path
        self.manager.write_metadata = self.manager.write_metadata
        self.manager.skip_existing_files = self.manager.skip_existing_files
        self.manager.track_videos = self.manager.track_videos
        self.manager.pocketbase_data_path = self.manager.pocketbase_data_path
        self.manager.download_workers = self.manager.download_workers
        self.manager.network_delay = self.manager.network_delay
        self.manager.parallel_downloads = self.manager.parallel_downloads
        self.manager.retries = self.manager.retries
        self.manager.timeout = self.manager.timeout
        self.manager.processing_delay = self.manager.processing_delay
        self.manager.speed_limit = self.manager.speed_limit
        self.manager.videos_concurrency = self.manager.videos_concurrency
        self.manager.pages_concurrency = self.manager.pages_concurrency
        self.manager.response_cache_size = self.manager.response_cache_size
        self.manager.response_cache_ttl = self.manager.response_cache_ttl
        self.manager.segment_cache_size = self.manager.segment_cache_size
        self.manager.segment_cache_ttl = self.manager.segment_cache_ttl
        self.manager.request_initial_retry_delay = self.manager.request_initial_retry_delay
        self.manager.request_retry_max_delay = self.manager.request_retry_max_delay
        self.manager.request_retry_multiplier = self.manager.request_retry_multiplier
        self.manager.request_retry_jitter = self.manager.request_retry_jitter
        self.manager.update_checks = self.manager.update_checks
        self.manager.supress_errors = self.manager.supress_errors
        self.manager.trust_environment = self.manager.trust_environment
        self.manager.debug_mode = self.manager.debug_mode
        self.manager.log_level = self.manager.log_level
        self.manager.http_version = self.manager.http_version
        self.manager.impersonation = self.manager.impersonation
        self.manager.custom_ja3 = self.manager.custom_ja3
        self.manager.interface = self.manager.interface
        self.manager.anonymous_mode = self.manager.anonymous_mode
        self.manager.encrypted_ch = self.manager.encrypted_ch
        self.manager.dns_over_https = self.manager.dns_over_https
        self.manager.service_transport = self.manager.service_transport
        self.manager.dns_server = self.manager.dns_server
        self.manager.fallback_dns = self.manager.fallback_dns
        self.manager.proxy = self.manager.proxy
        self.manager.language = self.manager.language
        self.manager.font_size = self.manager.font_size
        self.manager.core_style = self.manager.core_style
        self.manager.dark_mode = self.manager.dark_mode
        self.manager.accent_color = self.manager.accent_color

        self.assertEqual(signals_emitted, [], f"No signals should be emitted on identical assignments: {signals_emitted}")

    def test_error_reporting_consent_and_logging(self) -> None:
        self.assertFalse(self.manager.error_reporting_decided)
        self.assertFalse(self.manager.enable_logging)

        # First explicit consent
        self.manager.set_error_reporting_consent(True)
        self.assertTrue(self.manager.error_reporting_decided)
        self.assertTrue(self.manager.enable_logging)

        # Changing consent
        self.manager.set_error_reporting_consent(False)
        self.assertFalse(self.manager.enable_logging)

        # enable_logging setter when decided
        self.manager.enable_logging = True
        self.assertTrue(self.manager.enable_logging)

    def test_old_error_reporting_opt_in_requires_updated_consent(self) -> None:
        self.qsettings.setValue("Misc/error_reporting_decided", True)
        self.qsettings.setValue("Misc/network_logging", True)
        self.assertFalse(self.manager.error_reporting_decided)
        self.assertFalse(self.manager.enable_logging)

        self.manager.set_error_reporting_consent(True)
        reloaded = SettingsManager(self.qsettings)
        self.assertTrue(reloaded.error_reporting_decided)
        self.assertTrue(reloaded.enable_logging)

        self.qsettings.remove("Misc/error_reporting_consent_version")
        self.qsettings.setValue("Misc/network_logging", False)
        self.assertTrue(self.manager.error_reporting_decided)
        self.assertFalse(self.manager.enable_logging)

    def test_apply_proxy_settings_variations(self) -> None:
        # No-op when unchanged
        self.manager.apply_proxy_settings(self.manager.proxy, self.manager.proxy_ssl_verification)

        # Proxy only change
        self.manager.apply_proxy_settings("http://test.local:8080", self.manager.proxy_ssl_verification)
        self.assertEqual(self.manager.proxy, "http://test.local:8080")

        # SSL verification only change
        self.manager.apply_proxy_settings("http://test.local:8080", False)
        self.assertFalse(self.manager.proxy_ssl_verification)

        # Both change
        self.manager.apply_proxy_settings("socks5://10.0.0.1:9050", True)
        self.assertEqual(self.manager.proxy, "socks5://10.0.0.1:9050")
        self.assertTrue(self.manager.proxy_ssl_verification)

    def test_legacy_database_path_and_refresh(self) -> None:
        self.assertEqual(self.manager.legacy_database_path, "./downloads.db")
        self.manager.refresh()
        self.manager.sync()

    def test_set_settings_storage(self) -> None:
        new_ini = Path(self.temp_dir.name) / "new_store.ini"
        new_qs = QSettings(str(new_ini), QSettings.Format.IniFormat)
        self.manager.set_settings_storage(new_qs)
        self.manager.result_limit = 300
        self.manager.sync()
        self.assertTrue(new_ini.exists())
        self.assertIn("result_limit=300", new_ini.read_text())

    def test_proxy_and_ssl_direct_setters(self) -> None:
        self.manager.proxy = "http://direct.proxy:8080"
        self.assertEqual(self.manager.proxy, "http://direct.proxy:8080")
        # No-op re-assignment
        self.manager.proxy = "http://direct.proxy:8080"

        # No writable QML property can skip the backend consent gate.
        prop = self.manager.metaObject().property(self.manager.metaObject().indexOfProperty("proxy_ssl_verification"))
        self.assertFalse(prop.isWritable())
        self.assertFalse(self.manager.setProperty("proxy_ssl_verification", False))
        self.assertTrue(self.manager.proxy_ssl_verification)

    def test_default_settings_manager_refresh(self) -> None:
        temp_ini = Path(self.temp_dir.name) / "default_test.ini"
        default_qs = QSettings(str(temp_ini), QSettings.Format.IniFormat)
        # Create a manager without custom_settings passed to __init__
        with patch("src.backend.config.QSettings", return_value=default_qs):
            sm = SettingsManager()
            self.assertIsNone(sm._custom_settings)
            sm.refresh()

    def test_get_str_none_fallback(self) -> None:
        with patch.object(self.qsettings, "value", return_value=None):
            self.assertEqual(self.manager.get_str("NonExistentKey", "my_default"), "my_default")


if __name__ == "__main__":
    unittest.main()
