"""Unit tests for Qt IFW auto-update integration and maintenance tool orchestration."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from src.backend.update_cache import create_stage
from src.backend.update_service import (
    AutoUpdater,
    CheckUpdates,
    find_maintenance_tool,
    load_update_root,
)
from src.shared.version import RELEASE_TIMESTAMP


class UpdateServiceTests(unittest.TestCase):
    def test_unreadable_embedded_update_root_never_uses_a_loose_file(self):
        with (patch("src.backend.update_service.QFile") as resource,
              patch("src.backend.update_service.ROOT_FILE") as loose):
            resource.return_value.exists.return_value = True
            resource.return_value.open.return_value = False
            with self.assertRaisesRegex(ValueError, "Cannot load update trust root"):
                load_update_root()
            loose.read_bytes.assert_not_called()

    def test_update_button_allows_android_with_source_flag_and_keeps_desktop_guard(self):
        from src.backend.application import Backend

        for source_run, android, allowed in [(True, True, True), (True, False, False), (False, False, True)]:
            with self.subTest(source_run=source_run, android=android):
                backend = SimpleNamespace(
                    _auto_update_task=None, _verified_update=None, _spawn=MagicMock(), _is_shutting_down=False,
                    auto_updater=SimpleNamespace(run=MagicMock(return_value="update-operation")),
                    notifications=MagicMock(), updateStatus=MagicMock(), updateFinished=MagicMock(),
                    tr=lambda text: text,
                )
                with patch("src.backend.application.IS_SOURCE_RUN", source_run), \
                     patch("src.shared.android_updates.is_android_device", return_value=android):
                    Backend.auto_update(backend)
                if allowed:
                    backend._spawn.assert_called_once_with("update-operation", name="auto-update")
                    backend.auto_updater.run.assert_called_once_with(update=None)
                    backend.updateFinished.emit.assert_not_called()
                    backend.notifications.publish.assert_not_called()
                else:
                    backend._spawn.assert_not_called()
                    backend.auto_updater.run.assert_not_called()
                    backend.updateFinished.emit.assert_called_once_with()
                    self.assertIn("only available in installed builds", backend.updateStatus.emit.call_args.args[0])

    def test_find_maintenance_tool_via_env(self):
        with tempfile.NamedTemporaryFile(suffix=".exe" if sys.platform == "win32" else "", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            if sys.platform != "win32":
                tmp_path.chmod(0o755)
            with patch.dict(os.environ, {"PORNFETCH_MAINTENANCETOOL_PATH": str(tmp_path)}):
                found = find_maintenance_tool()
                self.assertIsNotNone(found)
                self.assertEqual(found, tmp_path.resolve())
        finally:
            tmp_path.unlink(missing_ok=True)

    def test_find_maintenance_tool_missing(self):
        with patch.dict(os.environ, {"PORNFETCH_MAINTENANCETOOL_PATH": "/path/to/nonexistent/maintenancetool"}):
            with patch("src.backend.update_service.get_original_executable_path", return_value=None):
                found = find_maintenance_tool()
                self.assertIsNone(found)

    def test_find_macos_maintenance_tool_beside_app(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            app_executable = target / "Porn Fetch.app" / "Contents" / "MacOS" / "Porn Fetch"
            app_executable.parent.mkdir(parents=True)
            app_executable.touch()
            tool = target / "maintenancetool.app" / "Contents" / "MacOS" / "maintenancetool"
            tool.parent.mkdir(parents=True)
            tool.write_text("tool")
            tool.chmod(0o755)
            with (patch.dict(os.environ, APPIMAGE=directory, PORNFETCH_MAINTENANCETOOL_PATH=""),
                  patch.object(sys, "argv", [str(app_executable)]), patch.object(sys, "platform", "darwin")):
                self.assertEqual(find_maintenance_tool(), tool.resolve())


class AsyncUpdateServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_ios_discovers_only_published_ipas_without_the_desktop_repository(self):
        ipa = {"platform": "ios", "kind": "ipa", "arch": "arm64", "size": 500_000_000}
        release = {"version": "3.10.0", "channel": "stable", "notes": "# New release", "artifacts": [ipa]}
        response = MagicMock()
        response.json.return_value = {"releases": [
            {**release, "version": "3.11.0", "artifacts": [{"platform": "android", "kind": "apk"}]},
            {**release, "version": "3.12.0", "artifacts": [{**ipa, "kind": "notices"}]},
            release,
            {**release, "version": "3.9.0"},
        ]}
        core = SimpleNamespace(request=AsyncMock(return_value=response))
        with patch("src.backend.update_service.sys.platform", "ios"), \
             patch("src.backend.update_service.__version__", "3.9.0"), \
             patch("src.backend.update_service.service_core", core), \
             patch.object(CheckUpdates, "check_signed_repository", AsyncMock()) as desktop:
            update = await CheckUpdates.check()
        desktop.assert_not_awaited()
        core.request.assert_awaited_once_with(url="https://pornfetch.to/download/catalog.json")
        response.raise_for_status.assert_called_once()
        assert update is not None
        self.assertEqual(update["version"], "3.10.0")
        self.assertFalse(update["install_allowed"])
        self.assertEqual(update["release_url"], "https://pornfetch.to/download/ios")
        self.assertEqual(update["changelog"], "# New release")
        self.assertEqual(update["changelog_format"], "markdown")
        self.assertEqual(update["download_size"], 500_000_000)

    async def test_ios_does_not_offer_the_installed_version(self):
        response = MagicMock()
        response.json.return_value = {"releases": [{
            "version": "3.9.0", "channel": "stable",
            "artifacts": [{"platform": "ios", "kind": "ipa", "arch": "arm64"}],
        }]}
        with patch("src.backend.update_service.__version__", "3.9"), \
             patch("src.backend.update_service.service_core", SimpleNamespace(request=AsyncMock(return_value=response))):
            self.assertIsNone(await CheckUpdates.check_ios_release())

    async def test_ios_update_presentation_requires_manual_sideloading(self):
        from src.backend.application import Backend

        backend = SimpleNamespace(
            _update_check_manual=False, notifications=MagicMock(), logger=MagicMock(),
            updateStatus=MagicMock(), updateAvailable=MagicMock(), tr=lambda text: text,
        )
        with patch("src.backend.application.is_ios", True), \
             patch.object(CheckUpdates, "check", AsyncMock(return_value={
                 "version": "3.10.0", "source": "ios_catalog", "release_url": "https://pornfetch.to/download/ios",
             })):
            await Backend._check_for_updates(backend)
        details = backend.updateAvailable.emit.call_args.args[0]
        self.assertTrue(details["automatic"])
        self.assertFalse(details["install_allowed"])
        self.assertIn("sideloading tool", details["entitlement_message"])
        self.assertEqual(details["release_url"], "https://pornfetch.to/download/ios")
        self.assertEqual(backend.notifications.publish.call_args.kwargs["action"], "updates")

    async def test_component_manager_stages_current_repository_before_ifw_launch(self):
        shutdown = MagicMock()
        updater = AutoUpdater(request_shutdown=shutdown)
        update = {"version": "3.9"}
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tool, repository = root / "maintenance tool", create_stage(root / "Verified updates ü")
        with patch("src.backend.update_service.find_maintenance_tool", return_value=tool), \
                patch.object(CheckUpdates, "check_signed_repository", AsyncMock(return_value=update)) as check, \
                patch.object(updater, "_stage_repository", AsyncMock(return_value=repository)) as stage, \
                patch("src.backend.update_service.subprocess.Popen", return_value=SimpleNamespace(pid=1234)) as launch:
            await updater.run("components")
        check.assert_awaited_once_with(include_current=True)
        stage.assert_awaited_once_with(update)
        self.assertEqual(launch.call_args.args[0], [
            str(tool), "--start-package-manager", "--set-temp-repository", repository.as_uri(), "--no-proxy",
        ])
        shutdown.assert_called_once()

    async def test_component_preparation_failure_never_launches_ifw_or_closes_app(self):
        from src.shared.tor_runtime import TorUnavailable

        shutdown = MagicMock()
        updater = AutoUpdater(request_shutdown=shutdown)
        with patch("src.backend.update_service.find_maintenance_tool", return_value=Path("/tool")), \
                patch.object(CheckUpdates, "check_signed_repository", AsyncMock(side_effect=TorUnavailable("offline"))), \
                patch("src.backend.update_service.subprocess.Popen", return_value=SimpleNamespace(pid=1234)) as launch:
            await updater.run("components")
        launch.assert_not_called()
        shutdown.assert_not_called()

    async def test_component_discovery_accepts_current_version_but_rejects_older_repository(self):
        release = {"version": "3.9", "channel": "stable"}
        metadata = SimpleNamespace(signed=SimpleNamespace(targets={
            "Updates.xml": SimpleNamespace(length=1_000),
            "core.7z": SimpleNamespace(length=400_000_000),
            "optional.7z": SimpleNamespace(length=99_999_000),
        }))
        core = SimpleNamespace(tor_enabled=False, request=AsyncMock(return_value=SimpleNamespace(status_code=200, content=b"signed")))
        with patch("src.backend.update_service.service_core", core), \
                patch("src.backend.update_service.QFile") as resource, \
                patch("src.backend.update_service.ROOT_FILE") as root, \
                patch("src.backend.update_service.__version__", "3.9.0"), \
                patch("src.backend.update_service.verify_repository_manifest", return_value=(metadata, release)):
            resource.return_value.exists.return_value = False
            root.read_bytes.return_value = b"root"
            self.assertIsNone(await CheckUpdates.check_signed_repository(channel="stable"))
            update = await CheckUpdates.check_signed_repository(include_current=True, channel="stable")
            assert update is not None
            self.assertEqual(update["version"], "3.9")
            self.assertEqual(update["download_size"], 500_000_000)
            release["version"] = "3.8"
            with self.assertRaisesRegex(ValueError, "older"):
                await CheckUpdates.check_signed_repository(include_current=True, channel="stable")

    async def test_tor_metadata_errors_report_the_response_without_unsigned_fallback(self):
        from src.shared.service_transport import ServicePolicy, TorServiceFailure

        for status in (302, 502, 200):
            with self.subTest(status=status):
                policy = ServicePolicy(SimpleNamespace(service_transport="tor"))
                core = SimpleNamespace(
                    tor_enabled=True, policy=policy,
                    request=AsyncMock(return_value=SimpleNamespace(
                        status_code=status, content=b"" if status == 502 else b"<html>Not an update manifest</html>",
                        headers={"Content-Type": "text/html"},
                    )),
                )
                with patch("src.backend.update_service.service_core", core), \
                     patch("src.backend.update_service.QFile") as resource, \
                     patch("src.shared.service_transport.failure_listener") as notice:
                    resource.return_value.exists.return_value = False
                    with self.assertRaises(TorServiceFailure) as raised:
                        await CheckUpdates.check()
                self.assertIn("signed update metadata over Tor", str(raised.exception))
                self.assertIn("No direct connection was attempted", str(raised.exception))
                if status != 200:
                    self.assertIn(f"HTTP {status}", str(raised.exception))
                self.assertEqual(notice.call_args.args[0], str(raised.exception))
                core.request.assert_awaited_once()

    async def test_missing_tor_update_failure_preserves_reason_without_stacking_dialogs(self):
        from src.backend.application import Backend
        from src.shared.service_transport import TorServiceFailure
        from src.shared.tor_runtime import TOR_BINARY_MISSING_MESSAGE

        backend = SimpleNamespace(
            _update_check_manual=True, notifications=MagicMock(), logger=MagicMock(),
            updateStatus=MagicMock(), tr=lambda text: text,
        )
        with patch.object(CheckUpdates, "check", AsyncMock(side_effect=TorServiceFailure(TOR_BINARY_MISSING_MESSAGE))):
            await Backend._check_for_updates(backend)
        self.assertEqual(backend.updateStatus.emit.call_args.args[0], TOR_BINARY_MISSING_MESSAGE)
        self.assertEqual(backend.notifications.publish.call_args.args[0], TOR_BINARY_MISSING_MESSAGE)
        self.assertFalse(backend.notifications.publish.call_args.kwargs["direct"])

    async def test_no_update_result_is_direct_only_for_manual_checks(self):
        from src.backend.application import Backend

        for manual in (False, True):
            backend = SimpleNamespace(
                _update_check_manual=manual, notifications=MagicMock(),
                updateStatus=MagicMock(), tr=lambda text: text,
            )
            with patch.object(CheckUpdates, "check", AsyncMock(return_value=None)):
                await Backend._check_for_updates(backend)
            if manual:
                self.assertTrue(backend.notifications.publish.call_args.kwargs["direct"])
            else:
                backend.notifications.publish.assert_not_called()
            self.assertFalse(backend._update_check_manual)

    async def test_update_errors_distinguish_unavailable_unverified_and_network(self):
        from src.backend.application import Backend
        from src.shared.update_channels import UpdateUnavailable

        for error, expected in ((UpdateUnavailable(), "unavailable"), (ValueError(), "verify"),
                                (TimeoutError(), "connection")):
            backend = SimpleNamespace(
                _update_check_manual=True, notifications=MagicMock(), logger=MagicMock(),
                updateStatus=MagicMock(), tr=lambda text: text,
            )
            with self.subTest(error=error), patch.object(CheckUpdates, "check", side_effect=error):
                await Backend._check_for_updates(backend)
                self.assertIn(expected, backend.updateStatus.emit.call_args.args[0])
                self.assertFalse(backend._update_check_manual)

    async def test_cancel_before_start_resets_dialog_and_keeps_current_offer(self):
        from src.backend.application import Backend

        task = asyncio.create_task(asyncio.sleep(0))
        offer = {"version": "5.0"}
        backend = SimpleNamespace(
            _auto_update_task=task, _background_tasks={task}, updateFinished=MagicMock(), logger=MagicMock(),
            _update_activity=MagicMock(), _is_shutting_down=False, _client_refresh_pending=False,
            _verified_update=offer, _update_check_manual=True,
        )
        Backend.cancel_update(backend)
        Backend._start_update_check(backend)
        self.assertIs(backend._verified_update, offer)
        with self.assertRaises(asyncio.CancelledError):
            await task
        Backend._background_task_done(backend, task)
        backend.updateFinished.emit.assert_called_once_with()

    async def test_update_uses_normal_shutdown_only_after_successful_launch(self):
        shutdown = MagicMock()
        updater = AutoUpdater(request_shutdown=shutdown)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch("src.backend.update_service.find_maintenance_tool", return_value=root / "tool"), \
             patch.object(CheckUpdates, "check_signed_repository", AsyncMock(return_value={})), \
             patch.object(updater, "_stage_repository", AsyncMock(side_effect=lambda update: create_stage(root))), \
             patch("subprocess.Popen", side_effect=OSError("could not launch")) as launch, \
             patch("src.backend.update_service.QCoreApplication.quit") as quit_app:
            await updater.run()
            launch.assert_called_once()
            shutdown.assert_not_called()
            quit_app.assert_not_called()
            launch.side_effect = None
            launch.return_value.pid = 1234
            await updater.run()
            self.assertEqual(launch.call_count, 2)
            shutdown.assert_called_once()
            quit_app.assert_not_called()

    async def test_missing_maintenance_tool_finishes_without_starting_installation(self):
        updater = AutoUpdater()
        finished = []
        updater.finished.connect(lambda: finished.append(True))
        with (
            patch("src.backend.update_service.find_maintenance_tool", return_value=None),
            patch("subprocess.Popen") as launch,
        ):
            await updater.run()
        launch.assert_not_called()
        self.assertEqual(finished, [True])

    async def test_signed_updates_are_offered_without_license_bridge(self):
        from src.backend.application import Backend

        backend = SimpleNamespace(
            _license_bridge=None, _auto_update_task=None, updateAvailable=MagicMock(), updateStatus=MagicMock(), logger=MagicMock(),
            _update_check_manual=False, notifications=MagicMock(), tr=lambda text: text,
        )
        for source in ("signed_repository", "signed_android", "http"):
            with self.subTest(source=source), patch("src.backend.application.IS_SOURCE_RUN", False), \
                 patch("src.backend.application.find_maintenance_tool", return_value=Path("/tool")), \
                 patch.object(CheckUpdates, "check", AsyncMock(return_value={
                "source": source, "version": "3.10", "release_timestamp": RELEASE_TIMESTAMP,
                "download_size": 500_000_000,
            })):
                await Backend._check_for_updates(backend)
                details = backend.updateAvailable.emit.call_args.args[0]
                self.assertTrue(details["automatic"])
                self.assertEqual(details["download_size"], 500_000_000)
                self.assertEqual(backend.notifications.publish.call_args.kwargs["action"], "updates")
                Backend.review_update(backend)
                self.assertFalse(backend.updateAvailable.emit.call_args.args[0]["automatic"])
                self.assertEqual(details["install_allowed"], source != "http")
                if source == "signed_repository":
                    self.assertIn("save download progress", details["entitlement_message"])

    async def test_android_updater_without_license_requests_install(self):
        updater = AutoUpdater()
        with (
            patch("src.shared.android_updates.is_android_device", return_value=True),
            patch("src.shared.android_updates.prepare_install", return_value={"version": "5.0"}) as prepare,
            patch("src.shared.android_updates.request_install") as install,
            patch("src.licensing.service.create_license_service", side_effect=AssertionError("Updates must not contact licensing")),
        ):
            await updater._run()
            prepare.assert_called_once()
            install.assert_called_once_with({"version": "5.0"})

    async def test_auto_updater_runs_cleanup_and_spawns(self):
        with tempfile.NamedTemporaryFile(suffix=".exe" if sys.platform == "win32" else "", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            if sys.platform != "win32":
                tmp_path.chmod(0o755)

            cleanup_called = False

            async def mock_cleanup():
                nonlocal cleanup_called
                cleanup_called = True

            updater = AutoUpdater(before_update=mock_cleanup)
            repository = create_stage(Path(self.enterContext(tempfile.TemporaryDirectory())))

            with patch("src.backend.update_service.find_maintenance_tool", return_value=tmp_path):
                with patch("subprocess.Popen", return_value=SimpleNamespace(pid=1234)) as mock_popen:
                    with patch("PySide6.QtCore.QCoreApplication.quit") as mock_quit:
                        with patch.object(CheckUpdates, "check_signed_repository", AsyncMock(return_value={"release_timestamp": RELEASE_TIMESTAMP})), patch.object(updater, "_stage_repository", AsyncMock(return_value=repository)):
                            await updater._run()
                        self.assertTrue(cleanup_called, "Pre-update cleanup hook was not invoked")
                        mock_popen.assert_called_once()
                        self.assertEqual(mock_popen.call_args.args[0], [
                            str(tmp_path), "--updater", "--set-temp-repository", repository.as_uri(),
                            "--no-proxy",
                        ])
                        mock_quit.assert_called_once()
        finally:
            tmp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()


class MaintenanceAndCleanupTests(unittest.TestCase):
    def test_maintenance_opens_interactive_mode_with_space_in_path(self):
        from src.backend.update_service import launch_maintenance_tool

        tool = Path("/some folder/maintenancetool")
        with tempfile.TemporaryDirectory() as directory, \
                patch("src.backend.update_service.shared_data_dir", return_value=Path(directory)), \
                patch("src.backend.update_service.subprocess.Popen", return_value=SimpleNamespace(pid=1234)) as launch:
            launch_maintenance_tool(tool, "uninstall")
            command = launch.call_args.args[0]
            self.assertEqual(command[:3], [str(tool), "--start-uninstaller", "--set-temp-repository"])
            self.assertTrue(command[3].startswith("file:"))
            self.assertEqual(command[4], "--no-proxy")
            self.assertEqual(len(list(Path(directory).rglob("Updates.xml"))), 1)
        self.assertEqual(launch.call_args.kwargs["cwd"], str(tool.parent))

    def test_active_downloads_block_cleanup_even_after_confirmation(self):
        from src.backend.application import Backend

        backend = SimpleNamespace(
            _download_tasks={1: SimpleNamespace(done=lambda: False)}, _cleanup_busy=False, _is_shutting_down=False,
            notifications=MagicMock(), tr=lambda text: text, _spawn=MagicMock(),
        )
        backend._start_cleanup = lambda confirmed: Backend._start_cleanup(backend, confirmed)
        Backend.clear_temporary_files(backend)
        Backend._accept_decision(backend, "clear-temporary-files")
        backend.notifications.request_decision.assert_not_called()
        backend._spawn.assert_not_called()
        self.assertEqual(backend.notifications.publish.call_count, 2)

    def test_failed_maintenance_launch_keeps_app_open(self):
        from src.backend.application import Backend

        backend = SimpleNamespace(notifications=MagicMock(), logger=MagicMock(), tr=lambda text: text,
                                  initiate_shutdown=MagicMock(), _auto_update_task=None)
        with patch("src.backend.application.find_maintenance_tool", return_value=Path("/tool")), \
             patch("src.backend.application.launch_maintenance_tool", side_effect=OSError("failed")):
            Backend._accept_decision(backend, "maintenance-uninstall")
        backend.initiate_shutdown.assert_not_called()
        self.assertEqual(backend.notifications.publish.call_args.kwargs["severity"], "error")
