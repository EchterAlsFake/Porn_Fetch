"""Offline queue lifecycle regressions, with no real provider requests or downloads."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PORN_FETCH_TEST_ENV"] = "1"

from src.backend.android_storage import SHARED_DOWNLOADS
from src.backend.application import Backend, OutputFolderError
from src.backend.download_manager import DownloadListModel, DownloadManager
from src.shared.media import VideoObject


def video(identifier):
    return VideoObject(url="https://example.test/video", title="Example", author="Author",
                       length=2, tags=[], thumbnail_url="", video_id=identifier, publish_date=None,
                       qualities=[720], identifier=identifier, index=1, selected_quality="720", status="pending")


class RevealDownloadTests(unittest.TestCase):
    def test_macos_reveal_uses_folder_only_when_the_helper_fails(self):
        from PySide6.QtCore import QProcess, QUrl
        from PySide6.QtGui import QDesktopServices

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip #1 %20+ ü.mp4"
            owner = SimpleNamespace(_result_paths={"job": path})
            for outcome in ("selected", "missing", "launch_failed", "crashed"):
                with (self.subTest(outcome=outcome), patch("sys.platform", "darwin"),
                      patch("PySide6.QtCore.QProcess") as launch, patch.object(QDesktopServices, "openUrl") as open_url):
                    Backend.show_in_folder(owner, "job")
                    process = launch.return_value
                    process.start.assert_called_once_with("/usr/bin/open", ["-R", str(path)])
                    open_url.assert_not_called()
                    if outcome == "launch_failed":
                        process.errorOccurred.connect.call_args.args[0](launch.ProcessError.FailedToStart)
                    else:
                        status = QProcess.ExitStatus.NormalExit
                        if outcome == "crashed":
                            process.errorOccurred.connect.call_args.args[0](launch.ProcessError.Crashed)
                            status = launch.ExitStatus.CrashExit
                        process.finished.connect.call_args.args[0](int(outcome == "missing"), status)
                    if outcome == "selected":
                        open_url.assert_not_called()
                    else:
                        open_url.assert_called_once_with(QUrl.fromLocalFile(str(path.parent)))
                    process.deleteLater.assert_called_once_with()


class QueueNumberingTests(unittest.TestCase):
    def test_session_downloads_survive_removal_and_keep_retry_progress(self):
        model = DownloadListModel()
        history = model.session_history
        roles = {name.decode(): role for role, name in history.roleNames().items()}

        def value(row, field):
            return history.data(history.index(row, 0), roles[field])

        model.add_video(video("job"), "720")
        self.assertEqual(history.rowCount(), 0)
        model.set_status("job", "queued")
        model.set_status("job", "downloading")
        model.update_progress("job", 42)
        model.set_status("job", "failed")
        self.assertEqual(value(0, "status"), "failed")
        self.assertEqual(value(0, "progress"), 42)
        model.set_status("job", "queued")
        self.assertEqual(history.rowCount(), 1)
        model.update_progress("job", 100)
        model.set_status("job", "completed")
        model.remove_video("job")
        self.assertEqual(model.rowCount(), 0)
        self.assertEqual(value(0, "title"), "Example")
        self.assertEqual(value(0, "status"), "completed")
        self.assertEqual(value(0, "progress"), 100)

        model.add_video(video("job"), "720")
        model.set_status("job", "queued")
        model.set_status("job", "cancelled")
        model.remove_video("job")
        self.assertEqual(history.rowCount(), 2)
        self.assertEqual(value(0, "status"), "completed")
        self.assertEqual(value(1, "status"), "cancelled")
        self.assertEqual(DownloadListModel().session_history.rowCount(), 0)

    def test_undo_preserves_quality_selection_and_running_jobs(self):
        from src.backend.account_diagnostics import make_account_backend
        backend = make_account_backend()
        model = backend._downloads_model
        for job in ("first", "running", "last"):
            item = video(job)
            item.qualities = [240, 720]
            backend.download_manager.add_video(item)
        model.set_video_quality("last", "240")
        model.set_selected("first", True)
        model.set_status("running", "downloading")
        model.set_status("last", "queued")
        model.set_status("last", "cancelled")
        backend.remove_prepared("")
        self.assertEqual(model.job_ids(), ["running"])
        self.assertTrue(backend.canUndoRemoval)
        backend.undo_removal()
        self.assertFalse(backend.canUndoRemoval)
        self.assertEqual(model.job_ids(), ["first", "running", "last"])
        self.assertEqual(model.selected_job_ids(), ["first"])
        self.assertEqual(model.get_video("last").selected_quality, "240")
        self.assertEqual(model.get_status("running"), "downloading")
        model.set_status("last", "queued")
        self.assertEqual(model.session_history.rowCount(), 2)

    def test_bulk_actions_only_count_work_that_can_start(self):
        model = DownloadListModel()
        for job in ("first", "second", "third"):
            model.add_video(video(job), "720")
        model.set_all_selected(True)
        model.set_status("first", "queued")
        self.assertEqual(model.selectedCount, 2)
        self.assertEqual(model.removableCount, 2)
        model.set_all_selected(True)
        self.assertEqual(model.selected_job_ids(), ["second", "third"])
        removed = []
        model.rowsRemoved.connect(lambda _, first, last: removed.append((first, last)))
        rows = model.take_prepared("", set())
        self.assertEqual(removed, [(1, 2)])
        self.assertEqual(model.removableCount, 0)
        model.restore_rows(rows)
        self.assertEqual(model.selectedCount, 2)
        model.set_status("first", "cancelled")
        self.assertEqual(model.removableCount, 3)

    def test_numbering_and_job_lookup_follow_row_removal(self):
        model = DownloadListModel()
        for identifier in ("a", "b", "c"):
            model.add_video(video(identifier), "720")
        self.assertEqual([model.data(model.index(row, 0), model.TitleRole) for row in range(3)],
                         ["1) Example", "2) Example", "3) Example"])
        model.remove_video("b")
        self.assertEqual(model.rowCount(), 2)
        self.assertEqual(model.data(model.index(1, 0), model.TitleRole), "2) Example")
        model.set_selected("c", True)
        self.assertEqual(model.selected_job_ids(), ["c"])
        self.assertIsNone(model.get_video("b"))
        self.assertEqual(model.get_video("c").identifier, "c")


class QueueLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_downloads_routes_to_native_export_and_reports_failure(self):
        source = Path('/private/completed.mp4')
        backend = SimpleNamespace(logger=Mock())
        settings = SimpleNamespace(android_output_folder=SHARED_DOWNLOADS, skip_existing_files=True)
        with patch('src.backend.application.app_settings', settings), \
             patch('src.backend.application.save_shared_download', new_callable=AsyncMock) as export:
            await Backend._save_to_output_folder(backend, source)
            export.assert_awaited_once_with(source, True)
            export.side_effect = OSError('Storage unavailable')
            with self.assertRaises(OutputFolderError):
                await Backend._save_to_output_folder(backend, source)

    def backend(self, item):
        model = DownloadListModel()
        manager = DownloadManager()
        model.add_video(item, "720")
        manager.add_video(item)
        backend = SimpleNamespace(_downloads_model=model, download_manager=manager,
                                  _result_paths={}, queueResult=Mock(),
                                  _download_semaphore=asyncio.Semaphore(1), _download_tasks={},
                                  _download_stop_events={}, _route_restarts=set(), logger=Mock(), notifications=Mock(),
                                  has_premium_access=lambda: False, tr=lambda text: text)
        for method in ("remove_video", "stop_download", "_download_task_finished", "_record_result"):
            setattr(backend, method, MethodType(getattr(Backend, method), backend))
        return backend

    async def test_waiting_job_resolves_again_and_downgrade_or_stop_cancels_pending_restart(self):
        from src.backend import clients
        from src.cli.settings import CliSettings

        for action in ("resume", "downgrade", "stop"):
            item = video("job")
            backend = self.backend(item)
            backend._is_shutting_down = False
            backend.cancelPrivacyCheck = Mock()
            backend.accountStateChanged = Mock()
            settings = CliSettings(require_protected_connection=True)
            stop = asyncio.Event()
            backend._download_stop_events["job"] = stop
            backend._downloads_model.set_status("job", "queued")
            states = []

            async def download(job, current, flag, cleanup, *, resuming):
                states.append((flag.is_set(), resuming))
                backend._downloads_model.set_status(job, "completed")

            backend._download_video = download
            with (patch("src.backend.application.app_settings", settings),
                  patch.object(clients, "config", settings),
                  patch.object(clients, "refresh_clients", return_value=False)):
                task = asyncio.create_task(Backend._run_transfer(backend, "job", item, stop, False, False))
                await asyncio.sleep(0)
                self.assertEqual(backend._downloads_model.get_status("job"), "waiting")
                self.assertFalse(states)
                settings.proxy = "https://127.0.0.1:38443"
                Backend._change_route(backend)
                if action == "downgrade":
                    settings.proxy = ""
                    settings.require_protected_connection = False
                    Backend._change_route(backend)
                if action == "stop":
                    backend.stop_download("job")
                await asyncio.wait_for(task, .5)
            self.assertEqual(states, [(False, True)] if action == "resume" else [])
            self.assertEqual(backend._downloads_model.get_status("job"),
                             "completed" if action == "resume" else "cancelled")

    async def test_unknown_account_item_remains_listed_when_the_guest_request_is_denied(self):
        from base_api.modules.errors import VideoUnavailable

        from src.backend.video_processor import ProcessVideos
        from src.shared.public_media import UNAVAILABLE_MESSAGE

        canonical = "https://www.xvideos.com/video.fixture/clip"
        account = SimpleNamespace(
            core=SimpleNamespace(account_only=True), url=canonical + "?token=account",
            title="Account listing", download=AsyncMock(),
        )
        with patch("src.backend.clients.get_video", AsyncMock(side_effect=VideoUnavailable())) as guest:
            source, item = await ProcessVideos.process_single_video(account)
            self.assertIsNone(source)
            self.assertTrue(item.is_from_account)
            self.assertFalse(item.provider_restricted)
            self.assertEqual(item.url, canonical)
            self.assertEqual(item.title, "Account listing")
            item.identifier = "job"
            item.url += "?token=legacy"
            backend = self.backend(item)
            await Backend._download_video(backend, "job", item, asyncio.Event(), False)
            self.assertEqual(guest.await_count, 2)
            guest.assert_awaited_with(canonical)
        account.download.assert_not_awaited()
        self.assertEqual(backend._downloads_model.get_status("job"), "failed")
        backend.notifications.download_failed.assert_called_once_with("", UNAVAILABLE_MESSAGE)

    async def test_success_records_completion_then_clears_both_lists(self):
        with tempfile.TemporaryDirectory() as directory:
            item = video("job")
            item.output_path = Path(directory) / "output.mp4"
            async def transfer(configuration):
                configuration.path.write_bytes(b"completed media")
                return SimpleNamespace(status="completed")
            item.source_video = SimpleNamespace(download=AsyncMock(side_effect=transfer))
            backend = self.backend(item)
            backend.database_bridge = SimpleNamespace(tracker=SimpleNamespace(enabled=True))
            statuses = []
            backend.download_manager.video_updated.connect(lambda entry: statuses.append(entry.status))
            settings = SimpleNamespace(processing_delay=0, skip_existing_files=False, write_metadata=False)
            with (patch("src.backend.application.app_settings", settings),
                  patch("src.backend.application.TEMP_DIRECTORY_STATES", Path(directory) / "states"),
                  patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", Path(directory) / "segments")):
                await Backend._download_video(backend, "job", item, asyncio.Event(), False)
            self.assertEqual(statuses, ["completed"])
            from hashlib import sha256
            self.assertEqual(item.sha256, sha256(b"completed media").hexdigest())
            self.assertEqual(backend._downloads_model.rowCount(), 0)
            self.assertIsNone(backend.download_manager.get_video("job"))

    async def test_completion_without_an_output_file_stays_failed_and_retryable(self):
        with tempfile.TemporaryDirectory() as directory:
            item = video("job")
            item.output_path = Path(directory) / "missing.mp4"
            item.source_video = SimpleNamespace(download=AsyncMock(return_value=SimpleNamespace(status="completed")))
            backend = self.backend(item)
            settings = SimpleNamespace(processing_delay=0, skip_existing_files=False,
                write_metadata=False, enable_logging=False, error_reporting_full_traceback=False)
            with (patch("src.backend.application.app_settings", settings),
                  patch("src.backend.application.report_exception", AsyncMock(return_value="missing-output"))):
                await Backend._download_video(backend, "job", item, asyncio.Event(), False)
            self.assertEqual(backend._downloads_model.get_status("job"), "failed")
            backend.notifications.download_completed.assert_not_called()
            self.assertIn("output file was not created", backend._downloads_model.error_details("job"))

    async def test_skip_existing_does_not_accept_a_file_with_a_wrong_saved_checksum(self):
        from hashlib import sha256
        with tempfile.TemporaryDirectory() as directory:
            item = video("job")
            item.output_path = Path(directory) / "output.mp4"
            item.output_path.write_bytes(b"changed bytes")
            item.source_video = SimpleNamespace(download=AsyncMock())
            backend = self.backend(item)
            backend.database_bridge = SimpleNamespace(tracker=SimpleNamespace(_videos={item.url: {
                "output_path": str(item.output_path), "sha256": sha256(b"original bytes").hexdigest()}}))
            settings = SimpleNamespace(processing_delay=0, skip_existing_files=True,
                write_metadata=False, enable_logging=False, error_reporting_full_traceback=False)
            with (patch("src.backend.application.app_settings", settings),
                  patch("src.backend.application.report_exception", AsyncMock(return_value="changed-output"))):
                await Backend._download_video(backend, "job", item, asyncio.Event(), False)
            self.assertEqual(backend._downloads_model.get_status("job"), "failed")
            self.assertEqual(item.output_path.read_bytes(), b"changed bytes")
            item.source_video.download.assert_not_awaited()
            backend.notifications.download_completed.assert_not_called()

    async def test_free_queue_stays_serial_even_with_an_old_larger_semaphore(self):
        for premium in (False, True):
            with self.subTest(premium=premium), tempfile.TemporaryDirectory() as directory:
                active = maximum = 0

                async def transfer(configuration):
                    nonlocal active, maximum
                    active += 1
                    maximum = max(maximum, active)
                    await asyncio.sleep(0.02)
                    active -= 1
                    configuration.path.write_bytes(b"completed media")
                    return SimpleNamespace(status="completed")

                first, second = video("one"), video("two")
                backend = self.backend(first)
                backend._downloads_model.add_video(second, "720")
                backend.download_manager.add_video(second)
                backend._download_semaphore = asyncio.Semaphore(4)
                backend.has_premium_access = lambda: premium
                for item in (first, second):
                    item.output_path = Path(directory) / (item.identifier + ".mp4")
                    item.source_video = SimpleNamespace(download=AsyncMock(side_effect=transfer))
                settings = SimpleNamespace(processing_delay=0, skip_existing_files=False, write_metadata=False)
                with patch("src.backend.application.app_settings", settings), \
                     patch("src.backend.application.TEMP_DIRECTORY_STATES", Path(directory) / "states"), \
                     patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", Path(directory) / "segments"):
                    await asyncio.gather(*(Backend._download_video(backend, item.identifier, item, asyncio.Event(), False)
                                           for item in (first, second)))
                self.assertEqual(maximum, 2 if premium else 1)
                self.assertEqual(backend.notifications.download_completed.call_count, 2)

    async def test_remux_progress_is_separate_and_late_callbacks_cannot_change_results(self):
        from copy import deepcopy

        item = video("job")
        backend = self.backend(item)
        model = backend._downloads_model
        steps = []
        model.dataChanged.connect(lambda *_: steps.append((model.get_status("job"), model._items[0]["progress"])))
        callbacks = []

        async def transfer(configuration):
            configuration.callback(18, 18)
            await asyncio.sleep(0)
            callback = deepcopy(configuration.callback_remux)
            callbacks.append(callback)
            await asyncio.to_thread(callback, 0, 0)
            await asyncio.to_thread(callback, 14, 40)
            await asyncio.to_thread(callback, 40, 40)
            configuration.path.write_bytes(b"finished")
            return SimpleNamespace(status="completed")

        with tempfile.TemporaryDirectory() as directory:
            item.output_path = Path(directory) / "result.mp4"
            item.source_video = SimpleNamespace(download=transfer)
            settings = SimpleNamespace(processing_delay=0, skip_existing_files=False, write_metadata=False)
            with (patch("src.backend.application.app_settings", settings),
                  patch("src.backend.application.TEMP_DIRECTORY_STATES", Path(directory) / "states"),
                  patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", Path(directory) / "segments")):
                await Backend._download_video(backend, "job", item, asyncio.Event(), False)
        self.assertIn(("downloading", 99), steps)
        self.assertIn(("remuxing", 35), steps)
        self.assertIn(("remuxing", 99), steps)
        self.assertNotIn(("remuxing", 100), steps)
        self.assertEqual(steps[-1], ("completed", 100))
        model.add_video(video("job"), "720")
        model.set_status("job", "downloading")
        callbacks[0](15, 40)
        await asyncio.sleep(0)
        self.assertEqual(steps[-1], ("downloading", 0))
        self.assertEqual(model.session_history._items[0]["progress"], 100)

    async def test_stopped_download_stays_available_to_resume(self):
        item = video("job")
        backend = self.backend(item)
        stop = asyncio.Event()
        stop.set()
        await Backend._download_video(backend, "job", item, stop, False)
        self.assertEqual(backend._downloads_model.get_status("job"), "cancelled")
        self.assertIs(backend.download_manager.get_video("job"), item)

    async def test_output_folder_failure_keeps_row_and_original_without_completion_notice(self):
        with tempfile.TemporaryDirectory() as directory:
            item = video("job")
            item.output_path = Path(directory) / "output.mp4"
            item.output_path.write_bytes(b"completed private file")
            item.source_video = SimpleNamespace(download=AsyncMock(return_value=SimpleNamespace(status="completed")))
            backend = self.backend(item)
            backend.tr = lambda text: text
            backend._save_to_output_folder = AsyncMock(side_effect=OutputFolderError("folder denied"))
            settings = SimpleNamespace(processing_delay=0, skip_existing_files=False,
                                       write_metadata=False, enable_logging=False, error_reporting_full_traceback=False)
            with (patch("src.backend.application.app_settings", settings),
                  patch("src.backend.application.is_mobile", True),
                  patch("src.backend.application.report_exception", AsyncMock(return_value="output-error"))):
                await Backend._download_video(backend, "job", item, asyncio.Event(), False)
            self.assertEqual(backend._downloads_model.get_status("job"), "failed")
            self.assertTrue(item.output_path.is_file())
            backend.notifications.download_completed.assert_not_called()
            self.assertIn("output folder", backend.notifications.download_failed.call_args.args[1])

    async def test_failed_provider_report_keeps_the_row_available_to_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            item = video("job")
            item.output_path = Path(directory) / "output.mp4"
            item.source_video = SimpleNamespace(download=AsyncMock(
                return_value=SimpleNamespace(status="failed", missing=[2])))
            backend = self.backend(item)
            settings = SimpleNamespace(processing_delay=0, skip_existing_files=False,
                                       write_metadata=False, enable_logging=False, error_reporting_full_traceback=False, supress_errors=True)
            with (patch("src.backend.application.app_settings", settings),
                  patch("src.backend.application.TEMP_DIRECTORY_STATES", Path(directory) / "states"),
                  patch("src.backend.application.TEMP_DIRECTORY_SEGMENTS", Path(directory) / "segments"),
                  patch("src.backend.application.report_exception", AsyncMock(return_value="test"))):
                await Backend._download_video(backend, "job", item, asyncio.Event(), False)
            self.assertEqual(item.status, "failed")
            self.assertEqual(item.missing_segments, [2])
            self.assertEqual(backend._downloads_model.get_status("job"), "failed")
            self.assertIs(backend.download_manager.get_video("job"), item)
            self.assertIn("missing segments: [2]", backend._downloads_model.error_details("job"))

    async def test_provider_exception_details_keep_traceback_and_cause_without_reporting_consent(self):
        async def fail(_configuration):
            try:
                raise ConnectionError("provider refused the request, proxy_auth=hide_this")
            except ConnectionError as cause:
                raise RuntimeError("could not download video") from cause

        with tempfile.TemporaryDirectory() as directory:
            item = video("job")
            item.output_path = Path(directory) / "output.mp4"
            item.source_video = SimpleNamespace(download=fail)
            backend = self.backend(item)
            settings = SimpleNamespace(processing_delay=0, skip_existing_files=False,
                                       write_metadata=False, enable_logging=False, error_reporting_full_traceback=False, anonymous_mode=False)
            with patch("src.backend.application.app_settings", settings), \
                 patch("src.backend.application.report_exception", AsyncMock(return_value="local-error")) as report:
                await Backend._download_video(backend, "job", item, asyncio.Event(), False)
                details = Backend.download_error_details(backend, "job")
                self.assertIn("Traceback (most recent call last)", details)
                self.assertIn("ConnectionError: provider refused the request", details)
                self.assertIn("RuntimeError: could not download video", details)
                self.assertNotIn(item.url, details)
                self.assertIn("https://example.test/", details)
                self.assertNotIn("hide_this", details)
                self.assertFalse(report.call_args.kwargs["enabled"])
                settings.anonymous_mode = True
                backend.tr = lambda text: text
                self.assertNotIn("provider refused", Backend.download_error_details(backend, "job"))
            self.assertEqual(backend._downloads_model.get_status("job"), "failed")
            backend._downloads_model.set_error("job", "")
            self.assertEqual(backend._downloads_model.error_details("job"), "")

    async def test_clear_list_removes_every_row_and_keeps_completed_files(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = video("first"), video("second")
            first.output_path = Path(directory) / "completed.mp4"
            first.output_path.write_bytes(b"completed video")
            backend = self.backend(first)
            backend._downloads_model.add_video(second, "720")
            backend.download_manager.add_video(second)
            backend._is_shutting_down = False
            backend.busy = True
            backend.cancel_fetching = Mock()
            backend._clear_download_list = MethodType(Backend._clear_download_list, backend)
            Backend.clear_download_list(backend)
            backend.cancel_fetching.assert_called_once()
            self.assertEqual(backend._downloads_model.rowCount(), 0)
            self.assertIsNone(backend.download_manager.get_video("second"))
            self.assertEqual(first.output_path.read_bytes(), b"completed video")

    async def test_clear_active_list_waits_for_confirmation_then_stops_writers(self):
        first, pending = video("active"), video("pending")
        backend = self.backend(first)
        backend._downloads_model.add_video(pending, "720")
        backend.download_manager.add_video(pending)
        backend._is_shutting_down = False
        backend.busy = False
        backend.tr = lambda text: text
        backend._clear_download_list = MethodType(Backend._clear_download_list, backend)
        stop = asyncio.Event()
        task = asyncio.create_task(stop.wait())
        backend._download_stop_events["active"] = stop
        backend._download_tasks["active"] = task
        backend._downloads_model.set_status("active", "downloading")
        task.add_done_callback(lambda done: backend._download_task_finished("active", done))
        Backend.clear_download_list(backend)
        self.assertFalse(stop.is_set())
        self.assertEqual(backend._downloads_model.rowCount(), 2)
        self.assertEqual(backend.notifications.request_decision.call_args.args[0], "clear-download-list")
        Backend._accept_decision(backend, "clear-download-list")
        self.assertTrue(stop.is_set())
        self.assertIsNone(backend.download_manager.get_video("pending"))
        self.assertIsNotNone(backend.download_manager.get_video("active"))
        await task
        await asyncio.sleep(0)
        self.assertEqual(backend._downloads_model.rowCount(), 0)
        self.assertIsNone(backend.download_manager.get_video("active"))

    async def test_removing_active_entry_stops_before_removing_it(self):
        item = video("job")
        backend = self.backend(item)
        stop = asyncio.Event()
        backend._download_stop_events["job"] = stop
        backend._downloads_model.set_status("job", "downloading")
        task = asyncio.create_task(stop.wait())
        backend._download_tasks["job"] = task
        task.add_done_callback(lambda done: backend._download_task_finished("job", done))
        backend.remove_video("job")
        self.assertTrue(stop.is_set())
        self.assertEqual(backend._downloads_model.get_status("job"), "stopping")
        await task
        await asyncio.sleep(0)
        self.assertEqual(backend._downloads_model.rowCount(), 0)
        self.assertIsNone(backend.download_manager.get_video("job"))
        self.assertEqual(backend._download_tasks, {})

    async def test_removing_queued_entry_does_not_wait_for_an_unrelated_active_download(self):
        for already_waiting in (False, True):
            with self.subTest(already_waiting=already_waiting):
                item = video("job")
                item.source_video = SimpleNamespace(download=AsyncMock())
                backend = self.backend(item)
                await backend._download_semaphore.acquire()
                stop = asyncio.Event()
                backend._download_stop_events["job"] = stop
                backend._downloads_model.set_status("job", "queued")
                task = asyncio.create_task(Backend._download_video(backend, "job", item, stop, False))
                backend._download_tasks["job"] = task
                task.add_done_callback(lambda done: backend._download_task_finished("job", done))
                try:
                    if already_waiting:
                        await asyncio.sleep(0)
                    backend.remove_video("job")
                    for _ in range(5):
                        await asyncio.sleep(0)
                    self.assertTrue(task.done(), "Queued cancellation waited for the semaphore")
                    self.assertEqual(backend._downloads_model.rowCount(), 0)
                    self.assertIsNone(backend.download_manager.get_video("job"))
                    self.assertEqual(backend._download_tasks, {})
                    item.source_video.download.assert_not_awaited()
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    unittest.main()
