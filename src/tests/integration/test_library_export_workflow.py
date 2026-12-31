"""Real GUI slots regenerate a completed file's sidecars without provider traffic."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from src.backend import application
from src.shared.library_export import ExportOptions, export_library_bundle
from src.shared.library_metadata import LibraryMetadata
from src.tests.support.backend import make_test_backend


class LibraryExportWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.backend = make_test_backend(premium=True)
        self.backend.notifications = Mock()
        self.outcomes = []
        self.backend.libraryExportFinished.connect(self.outcomes.append)
        self.settings = SimpleNamespace(metadata_export="off", metadata_layout="alongside", metadata_genres=False,
                                        metadata_studio_fallback=False, jellyfin_url="")
        self.enterContext(patch.object(application, "app_settings", self.settings))
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "example.mp4"
        self.path.write_bytes(b"completed video")
        self.metadata = LibraryMetadata("bellesa", "video", "123", "https://bellesa.co/videos/123", "Example")
        self.options = ExportOptions("jellyfin")

    async def wait_for_export(self):
        task = self.backend._library_task
        assert task is not None
        await task
        self.assertFalse(self.backend.libraryExportBusy)

    async def test_gui_preview_and_export_use_saved_snapshot_offline(self):
        previews = []
        self.backend.libraryPreviewReady.connect(previews.append)
        await export_library_bundle(self.path, self.metadata, self.options, premium=True)
        self.path.with_suffix(".nfo").unlink()
        self.backend._library_pending[str(self.path)] = self.metadata, self.options, False
        with patch.object(application.clients, "get_video", AsyncMock()) as fetch:
            self.backend.preview_library_export(str(self.path), "")
            await self.wait_for_export()
            self.assertIn("Title: Example", previews[-1])
            self.backend.export_library_metadata()
            await self.wait_for_export()
        fetch.assert_not_awaited()
        self.assertTrue(self.path.with_suffix(".nfo").exists())
        self.assertIn("Library metadata saved", self.outcomes[-1])
        self.assertEqual(self.path.read_bytes(), b"completed video")
        self.assertFalse(self.backend._library_pending)

    async def test_successful_retry_only_needs_notification_after_server_failure(self):
        self.settings.jellyfin_url = "https://example.test"
        pending = self.backend._library_pending
        pending[str(self.path)] = self.metadata, self.options, False
        with (patch.object(application.clients, "client_for") as provider,
              patch("src.shared.jellyfin.notify_jellyfin", AsyncMock(side_effect=[OSError("offline"), None])) as notify):
            self.backend.retry_library_exports()
            await self.wait_for_export()
            self.assertTrue(pending[str(self.path)][2])
            self.assertTrue(self.path.with_suffix(".nfo").exists())
            with patch("src.shared.library_export.export_library_bundle", AsyncMock()) as export:
                self.backend.retry_library_exports()
                await self.wait_for_export()
                export.assert_not_awaited()
            self.assertEqual(notify.await_count, 2)
            provider.assert_not_called()
        self.assertFalse(pending)

    async def test_notification_retry_requires_access_server_and_original_file(self):
        pending = self.backend._library_pending
        pending[str(self.path)] = self.metadata, self.options, True
        with patch("src.shared.jellyfin.notify_jellyfin", AsyncMock()) as notify:
            self.backend.retry_library_exports()
            await self.wait_for_export()
            self.settings.jellyfin_url = "https://example.test"
            with patch.object(application.Backend, "has_premium_access", return_value=False):
                self.backend.retry_library_exports()
                await self.wait_for_export()
            self.path.unlink()
            self.backend.retry_library_exports()
            await self.wait_for_export()
            notify.assert_not_awaited()
        self.assertIn(str(self.path), pending)
        self.assertEqual(self.backend.notifications.publish.call_args.kwargs["action"], "metadata")

    async def test_retry_does_not_remove_a_newer_export_at_the_same_path(self):
        self.settings.jellyfin_url = "https://example.test"
        pending = self.backend._library_pending
        pending[str(self.path)] = self.metadata, self.options, True
        replacement = (self.metadata, self.options, False)

        async def replace_pending(*args):
            pending[str(self.path)] = replacement

        with patch("src.shared.jellyfin.notify_jellyfin", side_effect=replace_pending):
            self.backend.retry_library_exports()
            await self.wait_for_export()
        self.assertIs(pending[str(self.path)], replacement)

    async def test_filesystem_denial_is_not_reported_as_license_rejection(self):
        self.backend._library_selection = self.path, self.metadata, None, self.options
        with patch("src.shared.library_export._atomic_write", side_effect=PermissionError("read only")):
            self.backend.export_library_metadata()
            await self.wait_for_export()
        self.assertIn("Metadata export failed", self.outcomes[-1])
        with patch("src.shared.jellyfin.save_api_key", side_effect=OSError("read only")):
            self.assertFalse(self.backend.save_jellyfin_api_key("test"))
        self.assertIn("could not be saved", self.outcomes[-1])
