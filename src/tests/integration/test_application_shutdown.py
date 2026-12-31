"""Offline regression checks for shutdown and deferred history relocation."""

import gc
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import QSettings

from src.backend import application_shutdown as shutdown
from src.backend.config import SettingsManager
from src.backend.license_bridge import LicenseBridge
from src.database.bridge import DatabaseBridge
from src.database.tracker import PocketBaseTracker
from src.tests.integration.test_license_integration import FakeLicenseClient
from src.tests.support.backend import make_test_backend


class ApplicationShutdownTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "current"
        self.source.mkdir()
        (self.source / "history").write_bytes(b"fixture")
        self.target = self.root / "new"
        self.settings = SettingsManager(QSettings(str(self.root / "local.ini"), QSettings.IniFormat))
        self.settings.pocketbase_data_path = str(self.source)
        with patch("src.backend.application.app_settings", self.settings):
            self.backend = make_test_backend()
        self.settings.movePocketBaseData.connect(self.backend.pocketbase_data_changed)
        self.backend.logger = Mock()
        self.database = AsyncMock()
        self.backend.database_bridge = self.database
        self.backend._download_recovery = AsyncMock()
        self.close_clients = self.enterContext(patch.object(shutdown.clients, "close_all_clients", AsyncMock()))
        self.enterContext(patch.object(shutdown.service_core, "close", AsyncMock()))
        self.enterContext(patch.object(shutdown.runtime, "stop"))

    async def test_unparented_backends_release_queue_license_and_history_after_shutdown(self):
        # Diagnostics do not always have a QML engine to destroy their QObjects.
        async def run_session():
            backend = make_test_backend()
            backend.set_license_bridge(LicenseBridge(FakeLicenseClient()))
            database = DatabaseBridge(tracker=PocketBaseTracker(self.source, enabled=False))
            backend.bind_database_bridge(database)
            refs = [weakref.ref(item) for item in (
                backend, backend.downloads, backend._license_bridge, database, database.tracker,
            )]
            await shutdown.shutdown_services(backend, self.settings)
            return refs

        with patch("src.backend.application.app_settings", self.settings):
            references = [ref for _ in range(3) for ref in await run_session()]
        gc.collect()
        self.assertEqual([type(ref()).__name__ for ref in references if ref() is not None], [])

    def test_move_notices_stay_with_the_requesting_backend(self):
        other = make_test_backend()
        existing = self.root / "existing"
        existing.mkdir()
        for destination, expected in ((self.source / "child", "outside"),
                                      (existing, "already exists"), (self.target, "after the application shuts down")):
            with self.subTest(destination=destination):
                self.backend.pocketbase_data_changed(str(self.source), str(destination))
                self.assertIn(expected, self.backend.notifications.property("latest")["message"])
                self.assertEqual(other.notifications.entryCount, 0)

    async def test_reverting_or_selecting_existing_folder_cancels_pending_move(self):
        existing = self.root / "existing"
        existing.mkdir()
        for destination in (existing, self.source):
            self.settings.pocketbase_data_path = str(self.target)
            self.settings.pocketbase_data_path = str(destination)
            self.assertIsNone(self.backend._pending_pocketbase_move)
        await shutdown.shutdown_services(self.backend, self.settings)
        self.assertTrue((self.source / "history").exists())
        self.assertFalse(self.target.exists())

    async def test_multiple_changes_move_only_the_original_folder_to_the_final_target(self):
        other = self.root / "other"
        other.mkdir()
        self.settings.pocketbase_data_path = str(other)
        self.settings.pocketbase_data_path = str(self.root / "intermediate")
        self.settings.pocketbase_data_path = str(self.target)
        await shutdown.shutdown_services(self.backend, self.settings)
        self.assertEqual((self.target / "history").read_bytes(), b"fixture")
        self.assertTrue(other.is_dir())
        self.assertFalse(self.source.exists())

    async def test_shutdown_rechecks_destination_even_if_signal_was_blocked(self):
        self.settings.pocketbase_data_path = str(self.target)
        self.settings.blockSignals(True)
        self.settings.pocketbase_data_path = str(self.source)
        await shutdown.shutdown_services(self.backend, self.settings)
        self.assertTrue((self.source / "history").exists())

    async def test_failed_settings_sync_prevents_move(self):
        blocked = self.source / "history" / "blocked.ini"
        self.settings.set_settings_storage(QSettings(str(blocked), QSettings.IniFormat))
        self.settings.pocketbase_data_path = str(self.source)
        self.settings.pocketbase_data_path = str(self.target)
        self.assertIsNotNone(self.backend._pending_pocketbase_move)
        await shutdown.shutdown_services(self.backend, self.settings)
        self.assertFalse(self.target.exists())
        self.assertTrue((self.source / "history").exists())
        self.close_clients.assert_awaited_once()

    async def test_failed_database_close_prevents_move_and_other_services_still_close(self):
        self.settings.pocketbase_data_path = str(self.target)
        self.database.close.side_effect = OSError("history busy")
        await shutdown.shutdown_services(self.backend, self.settings)
        self.assertFalse(self.target.exists())
        self.assertTrue((self.source / "history").exists())
        self.close_clients.assert_awaited_once()

    async def test_failed_creator_stop_still_flushes_recovery_and_closes_services(self):
        self.backend.creator_bridge = AsyncMock()
        self.backend.creator_bridge.stop.side_effect = RuntimeError("creator failure")
        await shutdown.shutdown_services(self.backend, self.settings)
        self.backend._download_recovery.close.assert_awaited_once()
        self.database.close.assert_awaited_once()
        self.close_clients.assert_awaited_once()
