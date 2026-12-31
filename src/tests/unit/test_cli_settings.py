"""Profile validation, concurrent edits and invocation-only CLI preferences."""
import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from dataclasses import fields
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from src.cli.settings import CliSettings, SettingsStore
from src.shared.error_reporting import ERROR_REPORT_CONSENT_VERSION


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.json"
        self.store = SettingsStore(self.path)

    def test_strict_types_before_consent_and_runtime_translation(self):
        consent = dict(error_reporting=True, error_reporting_decided=True,
                       error_reporting_consent_version=ERROR_REPORT_CONSENT_VERSION)
        defaults = CliSettings()
        malformed = [(f.name, "false") for f in fields(defaults) if type(getattr(defaults, f.name)) is bool]
        malformed.extend([("timeout", True), ("request_attempts", 1.5), ("response_cache_mb", "3"),
                          ("processing_delay", float("nan")), ("retry_multiplier", float("inf")),
                          ("log_level", None), ("error_reporting_consent_version", 3.0)])
        for name, value in malformed:
            with self.subTest(name=name):
                raw = json.dumps({**consent, name: value})
                self.path.write_text(raw)
                with self.assertRaises(ValueError):
                    self.store.load()
                self.assertEqual(self.path.read_text(), raw)

    def test_network_validation_matches_menu_without_a_request(self):
        for key, value in (("proxy", "bad url"), ("doh_endpoint", "http://example.invalid"), ("doh_endpoint", "")):
            with self.subTest(key=key):
                self.path.write_text(json.dumps({key: value}))
                with self.assertRaises(ValueError):
                    self.store.load()
        self.assertNotIn("credential", repr(CliSettings(proxy="https://u:credential@host:443",
                                                      proxy_auth="u:credential")))

    def test_stale_writer_cannot_undo_opt_out(self):
        self.store.save(CliSettings(error_reporting=True, error_reporting_decided=True,
                                    error_reporting_consent_version=ERROR_REPORT_CONSENT_VERSION))
        other = SettingsStore(self.path)
        stale = other.load()
        self.store.save(self.store.load().overridden(error_reporting=False))
        other.save(stale.overridden(timeout=50))
        settings = self.store.load()
        self.assertFalse(settings.error_reporting)
        self.assertEqual(settings.timeout, 50)

    def test_two_snapshots_saved_by_the_same_store_preserve_opt_out(self):
        self.store.save(CliSettings(error_reporting=True, error_reporting_decided=True,
                                    error_reporting_consent_version=ERROR_REPORT_CONSENT_VERSION))
        first, stale = self.store.load(), self.store.load()
        self.store.save(first.overridden(error_reporting=False))
        self.store.save(stale.overridden(timeout=45))
        self.assertFalse(self.store.load().error_reporting)
        self.assertNotIn("_original", self.path.read_text())

    def test_stale_proxy_exception_cannot_transfer_to_a_new_proxy(self):
        self.store.save(CliSettings(proxy="https://first.invalid:443"))
        first, stale = self.store.load(), self.store.load()
        self.store.edit(first, proxy="https://second.invalid:443")
        stale = self.store.edit(stale, timeout=30)
        with self.assertRaisesRegex(ValueError, "another session"):
            self.store.edit(stale, verify_ssl=False)
        self.assertTrue(self.store.load().verify_ssl)

    def test_unrelated_edit_refreshes_reporting_and_keeps_invocation_values(self):
        self.store.save(CliSettings(error_reporting=True, error_reporting_decided=True,
                                    error_reporting_consent_version=ERROR_REPORT_CONSENT_VERSION))
        session = self.store.load().overridden(quality="720", output_path="temporary")
        self.store.edit(self.store.load(), error_reporting=False)
        updated = self.store.edit(session, timeout=30)
        self.assertFalse(updated.reporting_enabled)
        self.assertEqual(updated.output_path, "temporary")
        self.assertEqual(self.store.load().output_path, ".")
        self.assertEqual(self.store.load().quality, "best")

    def test_simultaneous_edits_keep_both_fields(self):
        barrier = Barrier(2)

        def edit(**changes):
            store = SettingsStore(self.path)
            settings = store.load()
            barrier.wait(timeout=5)
            store.save(settings.overridden(**changes))

        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(edit, timeout=31), pool.submit(edit, result_limit=12)]
            for job in jobs:
                job.result(timeout=10)
        saved = self.store.load()
        self.assertEqual((saved.timeout, saved.result_limit), (31, 12))

    def test_unknown_fields_survive_migration_and_edits(self):
        self.path.write_text(json.dumps({"quality": "720", "extra": {"x": 1}}))
        self.store.load()
        raw = json.loads(self.path.read_bytes())
        self.assertEqual(raw["settings"]["extra"], {"x": 1})
        raw["extension"] = [42]
        self.path.write_text(json.dumps(raw))
        self.store.save(self.store.load().overridden(timeout=30))
        result = json.loads(self.path.read_bytes())
        self.assertEqual(result["extension"], [42])
        self.assertEqual(result["settings"]["extra"], {"x": 1})

    def test_unreadable_or_newer_file_is_never_overwritten_by_stale_save(self):
        settings = self.store.load()
        for invalid in (b"{broken", b"\xff", b'{"version":999,"settings":{}}'):
            with self.subTest(invalid=invalid):
                self.path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    self.store.save(settings.overridden(timeout=25))
                self.assertEqual(self.path.read_bytes(), invalid)

    def test_invalid_profile_stops_interactive_and_batch_without_disclosing_credentials(self):
        from src.cli.batch import main

        self.path.write_text('{"proxy_auth":"user:private", "error_reporting":"false"}')
        for args in (["--interactive"], ["--no-error-reporting"]):
            with self.subTest(args=args), patch("src.cli.settings_store.default_settings_path", return_value=self.path), \
                    redirect_stderr(io.StringIO()) as errors, patch("src.shared.error_reporting.report_public_error") as send:
                self.assertEqual(main(args), 1)
                self.assertIn("error_reporting", errors.getvalue())
                self.assertNotIn("private", errors.getvalue())
                self.assertNotIn("Traceback", errors.getvalue())
                send.assert_not_called()

    def test_direct_proxy_edit_resets_old_exception_and_ca(self):
        self.store.save(CliSettings(proxy="https://first.invalid:443", proxy_ca_file="first.pem", verify_ssl=False))
        settings = self.store.load()
        self.assertFalse(settings.verify_ssl)
        settings.proxy = "https://second.invalid:443"
        self.store.save(settings)
        saved = self.store.load()
        self.assertTrue(saved.verify_ssl)
        self.assertEqual(saved.proxy_ca_file, "")

    def test_session_can_explicitly_save_the_overridden_value(self):
        original = self.store.load()
        active = original.overridden(output_path="session", quality="720")
        active = self.store.edit(active, quality="720")
        self.assertEqual(active.output_path, "session")
        saved = self.store.load()
        self.assertEqual((saved.quality, saved.output_path), ("720", "."))

    def test_failed_publication_preserves_previous_profile(self):
        settings = self.store.load()
        previous = self.path.read_bytes()
        with patch("src.shared.file_io.os.replace", side_effect=OSError("disk full")), self.assertRaisesRegex(ValueError, "access settings"):
            self.store.save(settings.overridden(timeout=23))
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(list(self.path.parent.glob(".pornfetch-*")), [])
