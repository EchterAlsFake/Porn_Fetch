import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import QCoreApplication, QFile, QUrl

from src.backend.download_manager import DownloadListModel
from src.backend.license_bridge import LicenseBridge, load_production_config
from src.licensing import LicenseError, LicenseStatus
from src.shared.media import VideoObject


class FakeLicenseClient:
    def __init__(self) -> None:
        self.status = LicenseStatus("unlicensed", False)
        self.import_error: LicenseError | None = None
        self.import_calls = 0
        self.closed = False
        self.check_forces: list[bool] = []

    async def check(self, *, force: bool = False) -> LicenseStatus:
        self.check_forces.append(force)
        return self.status

    async def import_license(self, blob: bytes) -> LicenseStatus:
        self.import_calls += 1
        if self.import_error is not None:
            raise self.import_error
        return self.status

    async def deactivate(self) -> LicenseStatus:
        self.status = LicenseStatus("deactivated", False)
        return self.status

    async def close(self) -> None:
        self.closed = True


class LicenseIntegrationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt_app = QCoreApplication.instance() or QCoreApplication([])

    async def asyncSetUp(self) -> None:
        self.client = FakeLicenseClient()
        self.bridge = LicenseBridge(self.client)

    async def asyncTearDown(self) -> None:
        await self.bridge.shutdown()

    async def test_async_check_updates_the_feature_gate(self) -> None:
        self.client.status = LicenseStatus("valid", True, time.time() + 3600)

        await self.bridge._run_check(force=True)

        self.assertTrue(self.bridge.isPremium)
        self.assertEqual(self.bridge.state, "valid")

    async def test_start_schedules_initial_check_on_the_running_loop(self) -> None:
        self.client.status = LicenseStatus("valid", True, time.time() + 3600)

        task = self.bridge.start()

        self.assertIsNotNone(task)
        await task
        self.assertTrue(self.bridge.isPremium)
        self.assertFalse(self.bridge.busy)
        self.assertEqual(self.client.check_forces, [True])

    async def test_unchanged_checks_only_notify_busy_observers(self):
        busy, changes = [], []
        self.bridge.busyChanged.connect(lambda: busy.append(self.bridge.busy))
        self.bridge.statusChanged.connect(lambda: changes.append(self.bridge.state))
        self.bridge.refresh()
        await self.bridge._task
        self.assertEqual(busy, [True, False])
        self.assertEqual(changes, [])

    async def test_error_expiry_and_recovery_publish_each_access_transition_once(self):
        self.client.clock = Mock(return_value=100)
        active = LicenseStatus("valid", True, expires_at=200)
        changes, errors = [], []
        self.bridge.entitlementChanged.connect(lambda: changes.append(self.bridge.isPremium))
        self.bridge.operationFailed.connect(errors.append)
        self.client.check = AsyncMock(side_effect=[active, LicenseError("private"), active, active])
        for _ in range(3):
            self.bridge.refresh()
            await self.bridge._task
        self.client.clock.return_value = 201
        await self.bridge._run_check()
        self.assertEqual(changes, [True, False, True, False])
        self.assertEqual(len(errors), 1)
        self.assertNotIn("private", errors[0])

    async def test_immediate_shutdown_resets_busy_and_prevents_restarting(self):
        self.bridge.start()
        await self.bridge.close()
        self.assertFalse(self.bridge.busy)
        self.assertIsNone(self.bridge._task)
        self.assertIsNone(self.bridge.start())
        self.bridge.refresh()
        self.assertFalse(self.bridge.busy)

    async def test_file_and_paste_finish_once_after_busy_clears(self):
        finished, activated = [], []
        self.bridge.importFinished.connect(lambda ok, msg: finished.append((ok, self.bridge.busy)))
        self.bridge.firstActivation.connect(lambda: activated.append(self.bridge.busy))
        self.client.status = LicenseStatus("valid", True)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "test license.lic"
        path.write_bytes(b"valid")
        self.bridge.installFromPath(QUrl.fromLocalFile(str(path)).toString())
        await self.bridge._task
        self.bridge.installFromText("valid")
        await self.bridge._task
        self.bridge.installFromText("é" * 17000)
        await self.bridge._task
        self.assertEqual(self.client.import_calls, 2)
        self.assertEqual(finished, [(True, False), (True, False), (False, False)])
        self.assertEqual(activated, [False])
        self.assertTrue(self.bridge.isPremium)

    async def test_document_provider_reads_only_the_selected_uri_on_a_worker(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stale = root / "last_selected_license.dat"
        stale.write_bytes(b"stale")
        uri = "content://fixture/selected"
        main_thread = threading.get_ident()
        self.client.import_license = AsyncMock(return_value=LicenseStatus("valid", True))
        source = Mock()
        source.error.return_value = QFile.FileError.NoError

        def read(limit):
            self.assertNotEqual(threading.get_ident(), main_thread)
            self.assertEqual(limit, 32769)
            return b"selected"

        source.read.side_effect = read
        with (patch.dict(os.environ, ANDROID_PRIVATE=str(root)),
              patch("src.backend.license_bridge.QFile", return_value=source) as file_class):
            file_class.FileError = QFile.FileError
            self.bridge.installFromPath(uri)
            await self.bridge._task
            file_class.assert_called_once_with(uri)
            source.close.assert_called_once()
            self.client.import_license.assert_awaited_once_with(b"selected")
            source.read.side_effect = lambda limit: b"x" * limit
            self.bridge.installFromPath(uri)
            await self.bridge._task
            self.assertEqual(self.client.import_license.await_count, 1)
        self.assertEqual(stale.read_bytes(), b"stale")

    async def test_unexpected_errors_are_reported_without_private_details(self):
        errors, imports = [], []
        self.bridge.operationFailed.connect(errors.append)
        self.bridge.importFinished.connect(lambda ok, msg: imports.append((ok, msg)))
        self.client.deactivate = AsyncMock(side_effect=RuntimeError("private-value"))
        self.client.import_license = AsyncMock(side_effect=RuntimeError("private-value"))
        with self.assertLogs("src.backend.license_bridge", level="WARNING") as logs:
            self.bridge.deactivate()
            await self.bridge._task
            self.bridge.installFromText("private-value")
            await self.bridge._task
        self.assertEqual(len(errors), 1)
        self.assertEqual(len(imports), 1)
        self.assertFalse(imports[0][0])
        self.assertNotIn("private-value", str((errors, imports, logs.output)))

    async def test_guest_requires_outage_consent_and_no_other_active_check(self) -> None:
        self.client.check_as_guest = AsyncMock(return_value=LicenseStatus("valid", True, time.time() + 1800))
        self.bridge.verifyAsGuest(True)
        self.assertFalse(self.bridge.busy)
        self.bridge._set_status(LicenseStatus("expired_grace", False, failure="network_unavailable"))
        self.assertTrue(self.bridge.canCheckAsGuest)
        self.bridge.verifyAsGuest(False)
        self.client.check_as_guest.assert_not_called()
        self.bridge.verifyAsGuest(True)
        self.bridge.verifyAsGuest(True)
        await self.bridge._task
        self.client.check_as_guest.assert_awaited_once_with(consent=True)
        self.assertTrue(self.bridge.isPremium)
        self.assertEqual(self.bridge.guestCheckState, "verified")
        self.assertFalse(self.bridge.canCheckAsGuest)

    async def test_online_rejection_emits_notice(self) -> None:
        notices = []
        self.bridge.licenseRejected.connect(notices.append)
        self.client.status = LicenseStatus("revoked", False, server_rejected=True)

        await self.bridge._run_check(force=True)

        self.assertEqual(len(notices), 1)
        self.assertIn("support@echteralsfake.me", notices[0])

    async def test_download_model_uses_license_status_allowed(self) -> None:
        model = DownloadListModel(premium_access=lambda: self.bridge.isPremium)
        video = VideoObject(url="https://example.test/video", title="Example", author="",
                            length=None, tags=[], thumbnail_url="", video_id="one",
                            publish_date=None, qualities=[720, 1080], status="pending", identifier="one")
        model.add_video(video, "720")

        self.assertFalse(model.set_video_quality("one", "1080"))
        self.bridge._set_status(LicenseStatus("valid", True))
        self.assertTrue(model.set_video_quality("one", "1080"))
        self.bridge._set_status(LicenseStatus("expired_grace", False))
        self.assertFalse(model.set_video_quality("one", "1080"))

    async def test_oversized_import_is_bounded_and_never_reaches_client(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            license_path = Path(directory) / "oversized.license"
            license_path.write_bytes(b"x" * 32769)

            self.bridge.installFromPath(str(license_path))
            await self.bridge._task

        self.assertEqual(self.client.import_calls, 0)
        self.assertEqual(self.bridge.state, "unlicensed")

    async def test_malformed_replacement_does_not_remove_current_access(self) -> None:
        self.bridge._set_status(LicenseStatus("valid", True))
        self.client.import_error = LicenseError("Import a valid schema-2 license file")
        with tempfile.TemporaryDirectory() as directory:
            license_path = Path(directory) / "bad.license"
            license_path.write_text("not JSON", encoding="utf-8")

            self.bridge.installFromPath(str(license_path))
            await self.bridge._task

        self.assertTrue(self.bridge.isPremium)
        self.assertEqual(self.bridge.state, "valid")

    async def test_shutdown_closes_the_long_lived_client(self) -> None:
        await self.bridge.shutdown()
        self.assertTrue(self.client.closed)

    def test_bundled_configuration_contains_only_public_identifiers(self) -> None:
        config = load_production_config()
        self.assertEqual(
            set(config),
            {"public_key", "account_id", "product_id", "policy_id", "base_url", "emergency_public_key"},
        )
        self.assertFalse(any("token" in key or "private" in key for key in config))

    def test_production_configuration_is_embedded_in_qt_resources(self) -> None:
        import src.frontend.UI.resources  # noqa: F401

        self.assertTrue(QFile.exists(":/licensing/production.json"))
        self.assertEqual(
            load_production_config(),
            __import__("json").loads(Path("src/licensing/production.json").read_text()),
        )

    async def test_license_bridge_expiry_properties(self) -> None:
        now = time.time()
        # Lifetime valid license
        self.bridge._set_status(LicenseStatus("valid", True, expires_at=now + 604800, next_check_at=now + 604800))
        self.assertEqual(self.bridge.licenseExpiresAt, "Lifetime / Never")
        self.assertNotEqual(self.bridge.nextCheckAt, "")

        # Retry scheduling must not move the displayed signed permit deadline.
        permit_expiry = self.bridge.permitExpiresAt
        self.bridge._set_status(LicenseStatus(
            "emergency_access", True, expires_at=now + 604800, next_check_at=now + 60,
        ))
        self.assertEqual(self.bridge.permitExpiresAt, permit_expiry)
        self.assertNotEqual(self.bridge.permitExpiresAt, self.bridge.nextCheckAt)
        self.bridge._set_status(LicenseStatus(
            "emergency_access", True, expires_at=now + 604800, next_check_at=now + 3600,
        ))
        self.assertEqual(self.bridge.permitExpiresAt, permit_expiry)

        # Expiring license
        exp_ts = now + 86400 * 30
        self.bridge._set_status(LicenseStatus("valid", True, expires_at=now + 604800, license_expires_at=exp_ts, next_check_at=now + 604800))
        self.assertNotEqual(self.bridge.licenseExpiresAt, "Lifetime / Never")
        self.assertIn(":", self.bridge.licenseExpiresAt)

    async def test_first_activation_signal_and_show_help(self) -> None:
        activations = []
        self.bridge.firstActivation.connect(lambda: activations.append(True))

        # Initial state is unlicensed (allowed == False)
        self.assertFalse(self.bridge.isValid)

        # Calling showActivationHelp slot emits signal
        self.bridge.showActivationHelp()
        self.assertEqual(len(activations), 1)

        # Import valid license when previously not allowed -> emits firstActivation
        self.client.status = LicenseStatus("valid", True, expires_at=time.time() + 604800)
        with tempfile.TemporaryDirectory() as directory:
            license_path = Path(directory) / "test.license"
            license_path.write_text('{"schema": 2}', encoding="utf-8")
            self.bridge.installFromPath(str(license_path))
            await self.bridge._task

        self.assertEqual(len(activations), 2)


if __name__ == "__main__":
    unittest.main()
