"""Real PocketBase and QML adapter, with controlled media transfers."""
import asyncio
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor  # noqa: F401 - resolve Python 3.15 lazy import before Shiboken
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["QML_DISABLE_DISK_CACHE"] = "1"
os.environ.setdefault("PORN_FETCH_TEST_ENV", "1")

import shiboken6
from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuick import QQuickWindow  # noqa: F401 - register the concrete QML window wrapper

from src.backend import clients
from src.backend.config import app_settings
from src.backend.creator_bridge import CreatorBridge
from src.backend.download_manager import DownloadListModel, DownloadManager
from src.backend.qml_lifecycle import destroy_qml_engine
from src.database.creators import MEMBERSHIPS, SUBSCRIPTIONS, VIDEOS
from src.database.errors import PocketBaseError
from src.database.tracker import PocketBaseTracker
from src.shared.media import VideoObject

_app = QGuiApplication.instance() or QGuiApplication([])
BINARY = os.environ.get("PORN_FETCH_TEST_POCKETBASE")


class Transfers:
    def __init__(self):
        self.premium = True
        self._downloads_model = DownloadListModel(premium_access=self.has_premium_access)
        self.download_manager = DownloadManager()
        self.download_manager.video_added.connect(lambda video: self._downloads_model.add_video(video, "720"))
        self._download_tasks = {}
        self._license_bridge = None
        self.starts = 0
        self.gate = asyncio.Event()
        self.gate.set()

    def has_premium_access(self):
        return self.premium

    def download_video(self, job):
        if job in self._download_tasks:
            return
        self.starts += 1
        async def download():
            self._downloads_model.set_status(job, "downloading")
            await self.gate.wait()
            self._downloads_model.set_status(job, "completed")
            self._downloads_model.update_progress(job, 100)
            self.download_manager.update_status(job, "completed")
            self.remove_video(job)  # Production transfers remove their completed rows immediately.
        self._download_tasks[job] = asyncio.create_task(download())

    def stop_download(self, job):
        task = self._download_tasks.get(job)
        if task:
            task.cancel()

    def remove_video(self, job):
        self._downloads_model.remove_video(job)
        self.download_manager.remove_video(job)


class CreatorAvailabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="creator-availability-test-")
        self.tracker = PocketBaseTracker(self.folder.name, enabled=False, binary_path=BINARY)
        self.backend = Transfers()
        self.bridge = CreatorBridge(self.backend, self.tracker)

    async def asyncTearDown(self):
        await self.bridge.close()
        await self.tracker.close()
        self.folder.cleanup()

    async def test_startup_detects_missing_pocketbase_before_any_source_and_blocks_add(self):
        with patch("src.backend.creator_bridge.PocketBaseService.find_binary", side_effect=PocketBaseError("Runtime not installed")):
            self.assertFalse(self.bridge.available)
            self.bridge.start()
            await self.bridge._availability_task
        self.assertEqual(self.bridge.availability, "unavailable")
        self.assertIn("--install-pocketbase", self.bridge.availabilityHelp)
        self.assertEqual(self.bridge.availabilityError, "Runtime not installed")
        self.assertFalse((Path(self.folder.name) / "data.db").exists())
        self.assertEqual(self.bridge.defaultQuality, "best")

        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
        component = QQmlComponent(engine)
        component.setData(b'''import QtQuick
QtObject { property bool dark_mode: true; property bool high_contrast: false
property string accent_color: "#a69bff"; property int font_size: 12
property bool anonymous_mode: false; property bool reduced_motion: true }''', QUrl())
        settings = component.create()
        engine.rootContext().setContextProperty("appSettings", settings)
        engine.rootContext().setContextProperty("creatorBridge", self.bridge)
        ui = Path(__file__).resolve().parents[2] / "frontend/UI/CreatorsPreview.qml"
        engine.load(QUrl.fromLocalFile(str(ui)))
        try:
            self.assertTrue(engine.rootObjects(), warnings)
            window = engine.rootObjects()[0]
            self.assertFalse(window.findChild(QObject, "creatorAddButton").property("enabled"))
            self.assertEqual(window.findChild(QObject, "creatorAvailabilityTitle").property("text"), "PocketBase is unavailable")
            self.assertTrue(window.findChild(QObject, "creatorCheckAvailabilityButton").property("visible"))
            self.assertEqual(warnings, [])
        finally:
            destroy_qml_engine(engine)
            shiboken6.delete(settings)

    @unittest.skipUnless(BINARY, "Set PORN_FETCH_TEST_POCKETBASE for repair/recheck verification")
    async def test_check_again_recovers_after_pocketbase_is_installed(self):
        with patch("src.backend.creator_bridge.PocketBaseService.find_binary", side_effect=PocketBaseError("Runtime not installed")):
            self.bridge.start()
            await self.bridge._availability_task
        self.assertFalse(self.bridge.available)
        self.bridge.checkAvailability()
        await self.bridge._availability_task
        self.assertTrue(self.bridge.available)
        self.assertEqual(self.bridge.availabilityError, "")
        self.assertIsNotNone(self.bridge.library)
        self.assertEqual(self.bridge.sources, [])


@unittest.skipUnless(BINARY, "Set PORN_FETCH_TEST_POCKETBASE for real database checks")
class CreatorBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="creator-bridge-test-")
        self.tracker = PocketBaseTracker(self.folder.name, enabled=False, binary_path=BINARY)
        self.backend = Transfers()
        self.bridge = CreatorBridge(self.backend, self.tracker)
        await self.bridge.ensure_ready()
        self.source = await self.bridge.repo.create(SUBSCRIPTIONS, {"url": "https://www.bellesa.co/channels/demo", "provider": "bellesa", "name": "Real library", "folder": self.folder.name, "quality": "720", "status": "complete"})
        await self.bridge.repo.remember_many(self.source, [{"identity": "bellesa:video:123", "provider": "bellesa", "url": "https://www.bellesa.co/videos/123", "title": "Persisted video"}], "2026-11-16")
        await self.bridge._refresh()

    async def asyncTearDown(self):
        await self.bridge.close()
        await self.tracker.close()
        self.folder.cleanup()

    async def wait_for(self, condition):
        for _ in range(200):
            _app.processEvents()
            if await condition():
                return
            await asyncio.sleep(.02)
        self.fail(f"Operation did not reach its expected state: selection={self.bridge._selection!r}, total={self.bridge.videoTotal}, message={self.bridge.message}, refresh={self.bridge._refresh_task!r}, sources={self.bridge.sources!r}")

    async def test_pause_between_pending_lookup_and_claim_wins(self):
        repo = self.bridge.repo
        selected, release = asyncio.Event(), asyncio.Event()
        page = repo.page

        async def hold_candidate(collection, **kwargs):
            result = await page(collection, **kwargs)
            if (collection == MEMBERSHIPS and "video.owner" in kwargs.get("filter", "")
                    and result["items"] and not selected.is_set()):
                selected.set()
                await release.wait()
            return result

        async def paused():
            return (await repo.page(VIDEOS))["items"][0]["status"] == "paused"

        with patch.object(repo, "page", hold_candidate), patch.object(clients, "get_video", AsyncMock()) as fetch:
            await self.bridge.library.queue(self.source["id"], "download")
            try:
                await asyncio.wait_for(selected.wait(), 2)
                self.bridge.bulk(self.source["id"], "pause")
                await self.wait_for(paused)
            finally:
                release.set()
            await asyncio.sleep(.35)
            fetch.assert_not_awaited()
            self.assertTrue(await paused())

    async def test_dispatch_recovers_after_transient_database_error(self):
        repo = self.bridge.repo
        page = repo.page
        failed = asyncio.Event()

        async def fail_once(collection, **kwargs):
            if collection == MEMBERSHIPS and "video.owner" in kwargs.get("filter", "") and not failed.is_set():
                failed.set()
                raise PocketBaseError("Temporary read failure")
            return await page(collection, **kwargs)

        with patch.object(repo, "page", fail_once), patch.object(
            clients, "get_video", AsyncMock(side_effect=ValueError("controlled metadata failure"))
        ) as fetch, self.assertLogs("src.backend.creator_bridge", "ERROR"):
            await self.bridge.library.queue(self.source["id"], "download")
            await asyncio.wait_for(failed.wait(), 2)

            async def retried():
                return fetch.await_count > 0

            await self.wait_for(retried)
            fetch.assert_awaited_once()

    async def test_ignored_owner_does_not_block_another_subscription(self):
        repo = self.bridge.repo
        other = await repo.create(SUBSCRIPTIONS, {
            "url": "https://www.bellesa.co/channels/second", "name": "Second", "provider": "bellesa",
            "folder": self.folder.name, "quality": "720", "status": "complete",
        })
        member = (await repo.page(MEMBERSHIPS))["items"][0]
        video = await repo.get(VIDEOS, member["video"])
        await repo.remember_many(other, [video], "2026-11-18")
        await repo.put(VIDEOS, video["id"], {"status": "failed", "owner": self.source["id"]})
        self.bridge.videoAction(self.source["id"], member["id"], "ignored")

        async def ignored():
            return (await repo.get(MEMBERSHIPS, member["id"]))["ignored"]

        await self.wait_for(ignored)
        with patch.object(clients, "get_video", AsyncMock(side_effect=ValueError("controlled failure"))) as fetch:
            await self.bridge.library.queue(other["id"], "download")

            async def dispatched():
                return fetch.await_count == 1

            await self.wait_for(dispatched)
            self.assertEqual((await repo.get(VIDEOS, video["id"]))["owner"], other["id"])
            self.assertTrue(await ignored())

    async def test_late_download_click_does_not_take_over_a_shared_queued_video(self):
        repo = self.bridge.repo
        member = (await repo.page(MEMBERSHIPS))["items"][0]
        video = await repo.get(VIDEOS, member["video"])
        other = await repo.create(SUBSCRIPTIONS, {
            "url": "https://www.bellesa.co/channels/second", "name": "Second", "provider": "bellesa",
            "folder": self.folder.name, "quality": "480", "status": "complete",
        })
        await repo.remember_many(other, [video], "2026-11-18")
        await repo.put(VIDEOS, video["id"], {"status": "pending", "owner": other["id"]})
        with patch.object(self.bridge, "request_dispatch"):
            self.bridge.videoAction(self.source["id"], member["id"], "downloading")
            await asyncio.gather(*tuple(self.bridge._tasks))
        self.assertEqual((await repo.get(VIDEOS, video["id"]))["owner"], other["id"])

    async def test_late_pause_does_not_overwrite_a_failed_download(self):
        repo = self.bridge.repo
        member = (await repo.page(MEMBERSHIPS))["items"][0]
        await repo.put(VIDEOS, member["video"], {"status": "failed", "error": "Interrupted", "job": "old-job"})
        with patch.object(self.bridge.dispatcher, "stop_job") as stop:
            self.bridge.videoAction(self.source["id"], member["id"], "paused")
            await asyncio.gather(*tuple(self.bridge._tasks))
        video = await repo.get(VIDEOS, member["video"])
        self.assertEqual((video["status"], video["error"]), ("failed", "Interrupted"))
        stop.assert_not_called()

    async def test_account_import_skips_existing_sources_without_opening_a_provider(self):
        from src.tests.support.backend import make_account_backend

        account_backend = make_account_backend(self.folder.name)
        account_backend._account_states["pornhub"] = {"phase": "connected", "configured": True}
        self.backend.accountStates = account_backend.accountStates
        self.backend.accountStateChanged = account_backend.accountStateChanged
        url = "https://www.pornhub.com/channels/fixture"

        async def subscriptions(**kwargs):
            creator = SimpleNamespace(url=url, name="Sample")
            yield SimpleNamespace(error=None, unwrap=lambda: creator)

        client = SimpleNamespace(account=SimpleNamespace(get_subscriptions=subscriptions))
        with (patch.object(clients, "account_client", return_value=client),
              patch("src.backend.creator_bridge.verify_account_session", new_callable=AsyncMock),
              patch("src.backend.creator_bridge.resolve_subscription",
                    return_value=(SimpleNamespace(provider="pornhub", profile_mode=""), url, "Channel")) as resolve,
              patch.object(self.bridge.require_library(), "scan") as scan):
            for added, existing in ((1, 0), (0, 1)):
                self.bridge.importSubscriptions("pornhub")
                task = self.bridge._import_task
                self.bridge.importSubscriptions("pornhub")
                self.assertIs(task, self.bridge._import_task)
                await task
                state = self.bridge.property("subscriptionImport")
                self.assertEqual((state["phase"], state["added"], state["existing"]), ("done", added, existing))
                self.assertFalse(self.bridge.property("saving"))
            resolve.assert_awaited_once()
            scan.assert_called_once()

    async def test_ignore_during_preparation_transfers_work_to_other_creator(self):
        repo = self.bridge.repo
        member = (await repo.page(MEMBERSHIPS))["items"][0]
        video = await repo.get(VIDEOS, member["video"])
        other = await repo.create(SUBSCRIPTIONS, {
            "url": "https://www.bellesa.co/channels/second", "name": "Second", "provider": "bellesa",
            "folder": self.folder.name, "quality": "480", "status": "complete",
        })
        await repo.remember_many(other, [video], "2026-11-18")
        preparing, release = asyncio.Event(), asyncio.Event()

        async def metadata(native):
            preparing.set()
            await release.wait()
            return VideoObject(url=video["url"], title="Shared", author="", length=1, tags=[], thumbnail_url="",
                               video_id="123", publish_date=None, qualities=[480, 720], status="pending")

        async def reassigned():
            return (await repo.get(VIDEOS, video["id"]))["owner"] == other["id"]

        async def completed():
            return (await repo.get(VIDEOS, video["id"]))["status"] == "completed"

        with (patch.object(clients, "get_video", AsyncMock(return_value=object())),
              patch.object(clients, "load_video_attributes", metadata)):
            await self.bridge.library.queue(self.source["id"], "download")
            await asyncio.wait_for(preparing.wait(), 2)
            self.bridge.videoAction(self.source["id"], member["id"], "ignored")
            try:
                await self.wait_for(reassigned)
            finally:
                release.set()
            await self.wait_for(completed)
        self.assertEqual(self.backend.starts, 1)
        self.assertEqual((await repo.get(VIDEOS, video["id"]))["quality"], "480")

    async def test_view_read_error_after_commit_does_not_report_failed_save(self):
        results = []
        self.bridge.saveFinished.connect(lambda source, error: results.append((source, error)))
        with (patch.object(self.bridge, "_refresh", side_effect=PocketBaseError("Temporary read failure")),
              self.assertLogs("src.backend.creator_bridge", "ERROR")):
            await self.bridge._save(self.source["id"], dict(self.source, name="Committed"))
        self.assertEqual(results, [(self.source["id"], "")])
        await self.bridge._refresh_task
        self.assertEqual(self.bridge.sources[0]["name"], "Committed")

    async def test_subscription_save_does_not_depend_on_preferences(self):
        results = []
        self.bridge.saveFinished.connect(lambda source, error: results.append((source, error)))
        with patch.object(app_settings, "_commit", side_effect=OSError("read-only preferences")):
            await self.bridge._save(self.source["id"], dict(self.source, name="Edited"))
        self.assertEqual(results, [(self.source["id"], "")])
        self.assertEqual(self.bridge.sources[0]["name"], "Edited")

    async def test_view_selection_never_polls_the_queue(self):
        repo = self.bridge.repo
        for i in range(19):
            await repo.create(SUBSCRIPTIONS, {
                "url": f"https://www.bellesa.co/channels/extra-{i}", "name": f"Channel {i}",
                "provider": "bellesa", "folder": self.folder.name, "quality": "720", "status": "complete",
            })
        for premium, budget in ((True, 4), (False, 5)):
            self.backend.premium = premium
            with self.subTest(premium=premium), patch.object(repo, "page", wraps=repo.page) as page:
                self.bridge.select(self.source["id"], 0, 0)
                await self.bridge._refresh_task
                self.assertEqual(len(self.bridge.sources), 20)
                self.assertEqual(self.bridge.videoTotal, 1)
                self.assertFalse(any("video.owner" in call.kwargs.get("filter", "") for call in page.await_args_list))
                self.assertLessEqual(page.await_count, budget)

    async def test_selection_drops_stale_rows_and_coalesces_filter_changes(self):
        bridge, repo = self.bridge, self.bridge.repo
        source_id = self.source["id"]
        second = await repo.create(SUBSCRIPTIONS, {
            "url": "https://www.bellesa.co/channels/other", "name": "Second channel",
            "provider": "bellesa", "folder": self.folder.name, "quality": "720", "status": "complete",
        })
        bridge.select(source_id, 0, 0)
        await bridge._refresh_task
        self.assertEqual(len(bridge.property("videos")), 1)
        bridge._history = [{"id": "previous-scan"}]
        with patch.object(repo, "video_page", wraps=repo.video_page) as read:
            bridge.select(source_id, 1, 0)
            self.assertEqual(bridge.property("videos"), [])
            self.assertEqual(bridge.property("viewState"), "loading")
            await asyncio.sleep(0)
            bridge.select(second["id"], 0, 0)
            self.assertEqual(bridge.property("scanHistory"), [])
            self.assertEqual(bridge.property("videoTotal"), 0)
            await bridge._refresh_task
            read.assert_awaited_once_with(second["id"], "", 1, preview=False)
        self.assertEqual(bridge.property("viewState"), "ready")
        self.assertEqual(bridge.property("videos"), [])

    async def test_late_page_cannot_replace_the_new_selection_after_a_read_failure(self):
        bridge, repo = self.bridge, self.bridge.repo
        first_read, release = asyncio.Event(), asyncio.Event()
        read = repo.video_page

        async def hold(*args, **kwargs):
            page = await read(*args, **kwargs)
            first_read.set()
            await release.wait()
            return page

        with patch.object(repo, "video_page", side_effect=hold):
            bridge.select(self.source["id"], 0, 0)
            await asyncio.wait_for(first_read.wait(), 3)
            bridge.select(self.source["id"], 6, 0)
            with (patch.object(repo, "video_page", side_effect=PocketBaseError("Temporary failure")),
                  self.assertLogs("src.backend.creator_bridge", "ERROR")):
                release.set()
                await bridge._refresh_task
        self.assertEqual(bridge.property("viewState"), "error")
        self.assertEqual(bridge.property("videos"), [])
        bridge.select(self.source["id"], 6, 0)
        await bridge._refresh_task
        self.assertEqual(bridge.property("viewState"), "ready")
        self.assertEqual(bridge.property("videos"), [])

    async def test_duplicate_urls_are_normalized_before_resolution_and_provider_errors_are_redacted(self):
        values = dict(self.source, url=self.source["url"] + "/?page=2&utm_source=test")
        results = []
        self.bridge.saveFinished.connect(lambda source, error: results.append(error))
        with patch("src.backend.creator_bridge.resolve_subscription", new_callable=AsyncMock) as resolve:
            await self.bridge._save("", values)
            resolve.assert_not_awaited()
            self.assertIn("already", results[-1])
            values["url"] = "https://www.bellesa.co/channels/second"
            resolve.side_effect = OSError("Provider failed at https://example.invalid/account?token=private-value")
            await self.bridge._save("", values)
        self.assertTrue(results[-1])
        self.assertNotIn("private-value", results[-1])
        self.assertNotIn("example.invalid", results[-1])

    async def test_failed_progress_batch_retries_all_jobs_with_newest_values(self):
        repo = self.bridge.repo
        await repo.remember_many(self.source, [
            {"identity": "bellesa:video:124", "provider": "bellesa", "url": "https://www.bellesa.co/videos/124"}
        ], "2026-11-18")
        state = self.bridge.dispatcher.state
        model = self.backend._downloads_model
        rows = (await repo.page(VIDEOS))["items"]
        writes = []
        committed = asyncio.Event()
        update = repo.update_videos

        async def fail_once(updates):
            writes.append(len(updates))
            if len(writes) == 1:
                model.update_progress("job0", 87)
                raise PocketBaseError("Temporary write failure")
            await update(updates)
            committed.set()

        with patch.object(repo, "update_videos", fail_once), self.assertLogs("src.backend.creator_bridge", "ERROR"):
            for i, row in enumerate(rows):
                job = f"job{i}"
                state.jobs[job] = row["id"]
                self.backend.download_manager.add_video(VideoObject(
                    url=row["url"], title="Video", author="", length=1, tags=[], thumbnail_url="",
                    video_id=row["id"], publish_date=None, qualities=[720], status="pending", identifier=job,
                    output_path=Path(self.folder.name) / f"{job}.mp4"))
                model.set_status(job, "downloading")
                for progress in range(1, 21):
                    model.update_progress(job, progress)
            await asyncio.wait_for(committed.wait(), 3)
        self.assertEqual(writes, [2, 2])
        for row, expected in zip(rows, (87, 20)):
            saved = await repo.get(VIDEOS, row["id"])
            self.assertEqual(saved["progress"], expected)
            self.assertEqual(saved["snapshot"]["progress"], expected)

    async def test_failed_completion_write_survives_queue_row_removal(self):
        repo = self.bridge.repo
        update = repo.update_videos
        failed = asyncio.Event()

        async def fail_completion(updates):
            if not failed.is_set() and any(item.get("status") == "completed" for item in updates.values()):
                failed.set()
                raise PocketBaseError("Temporary completion write failure")
            await update(updates)

        fresh = VideoObject(url="https://www.bellesa.co/videos/123", title="Final title", author="", length=1,
                            tags=[], thumbnail_url="", video_id="123", publish_date=None, qualities=[720], status="pending")
        with (patch.object(repo, "update_videos", fail_completion),
              patch.object(clients, "get_video", AsyncMock(return_value=object())),
              patch.object(clients, "load_video_attributes", AsyncMock(return_value=fresh)),
              self.assertLogs("src.backend.creator_bridge", "ERROR")):
            await self.bridge.library.queue(self.source["id"], "download")
            await asyncio.wait_for(failed.wait(), 3)
            self.assertEqual(self.backend._downloads_model.rowCount(), 0)

            async def completed():
                # PocketBase can expose the committed row to a second request before
                # the writer receives its response and releases the in-memory job.
                return (not self.bridge.owns_job(fresh.identifier)
                        and (await repo.page(VIDEOS))["items"][0]["status"] == "completed")

            await self.wait_for(completed)
        self.assertEqual(self.backend.starts, 1)
        self.assertFalse(self.bridge.owns_job(fresh.identifier))

    @contextmanager
    def creator_window(self):
        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
        component = QQmlComponent(engine)
        component.setData(b'''import QtQuick
QtObject { property bool dark_mode: true; property bool high_contrast: false
property string accent_color: "#a69bff"; property int font_size: 12
property bool anonymous_mode: false; property bool reduced_motion: true }''', QUrl())
        settings = component.create()
        engine.rootContext().setContextProperty("appSettings", settings)
        engine.rootContext().setContextProperty("creatorBridge", self.bridge)
        ui = Path(__file__).resolve().parents[2] / "frontend/UI/CreatorsPreview.qml"
        engine.load(QUrl.fromLocalFile(str(ui)))
        try:
            self.assertTrue(engine.rootObjects(), warnings)
            window = engine.rootObjects()[0]
            yield window
            self.assertEqual(warnings, [])
        finally:
            destroy_qml_engine(engine)
            shiboken6.delete(settings)

    async def test_late_save_result_does_not_close_an_unrelated_draft(self):
        with self.creator_window() as window:
            dialog = window.findChild(QObject, "creatorSubscriptionDialog")
            add = window.findChild(QObject, "creatorAddButton")
            add.clicked.emit()
            url = window.findChild(QObject, "creatorUrlInput")
            url.setProperty("text", "https://www.bellesa.co/channels/new")
            window.findChild(QObject, "creatorNameInput").setProperty("text", "Sample")
            save = window.findChild(QObject, "creatorSaveButton")
            with patch.object(self.bridge.require_library(), "save", new_callable=AsyncMock) as store:
                store.return_value = self.source["id"]
                save.clicked.emit()
                self.assertTrue(dialog.property("submitting"))
                self.assertFalse(add.property("enabled"))
                save.clicked.emit()
                dialog.close()
                add.clicked.emit()
                self.assertFalse(dialog.property("opened"))
                await asyncio.gather(*tuple(self.bridge._tasks))
                store.assert_awaited_once()
            add.clicked.emit()
            url.setProperty("text", "https://www.bellesa.co/channels/next")
            self.bridge.saveFinished.emit(self.source["id"], "")
            self.assertTrue(dialog.property("opened"))
            self.assertTrue(url.property("text").endswith("/next"))
            dialog.close()

    async def test_real_controller_renders_persisted_rows(self):
        with self.creator_window() as window:
            page = window.findChild(QObject, "creatorsPage")
            page.setProperty("selectedId", self.source["id"])
            self.assertEqual(self.bridge._selection[0], self.source["id"], str(page.property("dataSource")))
            async def populated():
                return self.bridge.videoTotal == 1
            await self.wait_for(populated)
            self.assertEqual(page.property("pageCount"), 1)
            self.assertTrue(page.property("detailOpen"))
            self.assertEqual(self.bridge.sources[0]["name"], "Real library")
            self.assertEqual(self.bridge.videos[0]["title"], "Persisted video")

    async def test_dispatch_persists_snapshot_and_does_not_duplicate_transfer(self):
        async def metadata(native):
            return VideoObject(url="https://www.bellesa.co/videos/123", title="Fresh title", author="Studio", length=10,
                tags=[], thumbnail_url="", video_id="123", publish_date=None, qualities=[480, 720], status="pending")
        await self.bridge.repo.put(SUBSCRIPTIONS, self.source["id"], {"quality": "480"})
        with patch("src.backend.creator_bridge.clients.get_video", AsyncMock(return_value=object())), patch("src.backend.creator_bridge.clients.load_video_attributes", metadata):
            await self.bridge.library.queue(self.source["id"], "download")
            async def completed():
                return (await self.bridge.repo.page(VIDEOS, filter='status = "completed"'))["totalItems"] == 1
            await self.wait_for(completed)
            row = (await self.bridge.repo.page(VIDEOS))["items"][0]
            self.assertTrue(row["snapshot"])
            self.assertEqual(row["snapshot"]["selected_quality"], "480")
            self.assertTrue(row["output_path"].startswith(self.folder.name))
            self.assertEqual(self.backend.starts, 1)
            await self.bridge.library.queue(self.source["id"], "download")
            await asyncio.sleep(.1)
            self.assertEqual(self.backend.starts, 1)
            self.assertEqual(self.backend._downloads_model.rowCount(), 0)

    async def test_downloads_follow_library_pages_one_at_a_time(self):
        await self.bridge.repo.remember_many(self.source, [
            {"identity": f"bellesa:video:{i}", "provider": "bellesa", "url": f"https://www.bellesa.co/videos/{i}"}
            for i in range(1, 15)], "2026-11-17")
        expected = []
        for page in (1, 2):
            result = await self.bridge.repo.video_page(self.source["id"], page=page)
            expected.extend(m["expand"]["video"]["url"] for m in result["items"])
        prepared = []
        async def metadata(url):
            prepared.append(url)
            self.backend.gate.clear()
            return VideoObject(url=url, title="Ordered download", author="", length=1, tags=[], thumbnail_url="",
                video_id=url.rsplit("/", 1)[-1], publish_date=None, qualities=[720], status="pending")
        with (
            patch("src.backend.creator_bridge.clients.get_video", AsyncMock(side_effect=lambda url: url)),
            patch("src.backend.creator_bridge.clients.load_video_attributes", metadata),
        ):
            await self.bridge.library.queue(self.source["id"], "download")
            for count in range(1, len(expected) + 1):
                async def started():
                    return self.backend.starts == count
                await self.wait_for(started)
                await asyncio.sleep(.03)
                self.assertEqual(prepared, expected[:count])
                self.assertEqual(len(self.bridge.dispatcher.workers), 1)
                self.backend.gate.set()
            async def completed():
                return (await self.bridge.repo.page(VIDEOS, filter='status = "completed"'))["totalItems"] == len(expected)
            await self.wait_for(completed)
        self.assertEqual(prepared, expected)

    async def test_storage_import_previews_existing_subscriptions_before_confirmation(self):
        export = Path(self.folder.name) / "library.zip"
        previews, messages = [], []
        self.bridge.transferPreview.connect(lambda kind, details: previews.append((kind, details)))
        self.bridge.transferFinished.connect(messages.append)
        async def finished():
            return not self.bridge.transferBusy
        self.bridge.exportLibrary(str(export))
        await self.wait_for(finished)
        self.assertTrue(export.is_file(), messages)
        self.bridge.previewImport(str(export))
        await self.wait_for(finished)
        self.assertEqual(previews[-1][0], "import")
        self.assertEqual(previews[-1][1]["existing"], 1)
        self.assertEqual((await self.bridge.repo.page(SUBSCRIPTIONS))["totalItems"], 1)
        self.bridge.confirmTransfer("merge")
        await self.wait_for(finished)
        self.assertIn("Library imported", messages[-1])
        self.assertEqual((await self.bridge.repo.page(SUBSCRIPTIONS))["totalItems"], 1)
        self.assertEqual(len(await self.bridge.repo.client.request("GET", "/api/backups")), 1)

    async def wait_for_storage(self):
        async def finished():
            return not self.bridge.transferBusy
        await self.wait_for(finished)

    async def test_storage_dialog_moves_files_then_exports_and_reviews_a_real_archive(self):
        root = Path(self.folder.name).resolve()
        old, new, archive = root / "old", root / "new", root / "portable.zip"
        old.mkdir()
        video = (await self.bridge.repo.page(VIDEOS))["items"][0]
        source = old / "fixture.mp4"
        source.write_bytes(b"fixture video")
        await self.bridge.repo.put(VIDEOS, video["id"], {"status": "completed", "output_path": str(source)})
        await self.bridge.repo.put(SUBSCRIPTIONS, self.source["id"], {"folder": str(old)})
        await self.bridge._refresh()
        with self.creator_window() as window:
            page = window.findChild(QObject, "creatorsPage")
            page.setProperty("selectedId", self.source["id"])
            dialog = window.findChild(QObject, "libraryStorageDialog")
            window.findChild(QObject, "creatorMoveLocationButton").clicked.emit()
            dialog.findChild(QObject, "storageNewFolder").setProperty("text", str(new))
            dialog.findChild(QObject, "storageMoveButton").clicked.emit()
            await self.wait_for_storage()
            self.assertTrue(dialog.property("reviewing"))
            self.assertTrue(source.is_file())
            self.assertFalse(new.exists())
            dialog.findChild(QObject, "storageConfirmRelocate").clicked.emit()
            await self.wait_for_storage()
            self.assertTrue(dialog.property("completed"), dialog.property("statusText"))
            self.assertFalse(source.exists())
            self.assertEqual((new / source.name).read_bytes(), b"fixture video")
            dialog.close()
            page.setProperty("selectedId", "")

            # Use a temporary filename in place of interacting with the native picker.
            dialog.setProperty("migrationAction", "export")
            dialog.startMigration(str(archive))
            await self.wait_for_storage()
            self.assertTrue(dialog.property("completed"), dialog.property("statusText"))
            self.assertTrue(archive.is_file())
            dialog.close()
            dialog.setProperty("migrationAction", "import")
            dialog.startMigration(str(archive))
            await self.wait_for_storage()
            self.assertTrue(dialog.property("importing"), dialog.property("statusText"))
            dialog.findChild(QObject, "storageConfirmMerge").clicked.emit()
            await self.wait_for_storage()
            self.assertTrue(dialog.property("completed"), dialog.property("statusText"))
            self.assertIn("Library imported", dialog.property("statusText"))
            self.assertEqual(self.bridge.sources[0]["folder"], str(new))
            dialog.close()

    async def test_storage_replace_rechecks_edits_even_when_counts_match(self):
        export = Path(self.folder.name) / "library.zip"
        previews, messages = [], []
        self.bridge.transferPreview.connect(lambda kind, details: previews.append(details))
        self.bridge.transferFinished.connect(messages.append)
        self.bridge.exportLibrary(str(export))
        await self.wait_for_storage()
        self.bridge.previewImport(str(export))
        await self.wait_for_storage()
        self.assertEqual(previews[-1]["existingVideos"], 1)
        self.assertGreaterEqual(previews[-1]["existingRecords"], 3)
        await self.bridge.repo.put(SUBSCRIPTIONS, self.source["id"], {"name": "Edited during review"})
        self.bridge.confirmTransfer("replace")
        await self.wait_for_storage()
        self.assertIn("changed since the preview", messages[-1])
        self.assertEqual((await self.bridge.repo.get(SUBSCRIPTIONS, self.source["id"]))["name"], "Edited during review")

        self.bridge.previewImport(str(export))
        await self.wait_for_storage()
        self.bridge.confirmTransfer("replace")
        await self.wait_for_storage()
        self.assertIn("Library imported", messages[-1])
        self.assertEqual((await self.bridge.repo.get(SUBSCRIPTIONS, self.source["id"]))["name"], self.source["name"])

    async def test_storage_rejected_request_cannot_leave_an_older_move_armed(self):
        new = Path(self.folder.name).with_name("other-library")
        self.bridge.previewRelocation(self.folder.name, str(new), "move")
        await self.wait_for_storage()
        self.assertFalse(self.bridge.message)
        with patch.object(self.backend._downloads_model, "rowCount", return_value=1):
            self.bridge.previewImport("unused.zip")
            await self.wait_for_storage()
        self.assertIn("Clear the Downloads queue", self.bridge.message)
        self.bridge.confirmTransfer("")
        await self.wait_for_storage()
        self.assertIn("Preview the operation first", self.bridge.message)
        self.assertFalse(await self.bridge.repo.client.request("GET", "/api/backups"))

    async def test_storage_cancel_during_preview_discards_the_late_result(self):
        previews = []
        self.bridge.transferPreview.connect(lambda kind, details: previews.append(details))
        self.bridge.previewRelocation(self.folder.name, self.folder.name + "-new", "move")
        self.bridge.cancelTransfer()
        await self.wait_for_storage()
        self.assertFalse(previews)
        self.bridge.confirmTransfer("")
        await self.wait_for_storage()
        self.assertIn("Preview the operation first", self.bridge.message)

    async def test_storage_committed_relink_survives_failed_view_reload(self):
        old = Path(self.folder.name) / "before"
        new = Path(self.folder.name) / "after"
        new.mkdir()
        target = new / "video.mp4"
        target.write_bytes(b"already moved")
        video = (await self.bridge.repo.page(VIDEOS))["items"][0]
        await self.bridge.repo.put(VIDEOS, video["id"], {"status": "completed", "output_path": str(old / target.name)})
        self.bridge.previewRelocation(str(old), str(new), "locate")
        await self.wait_for_storage()
        with patch.object(self.bridge, "_refresh", side_effect=RuntimeError("Could not reload")):
            self.bridge.confirmTransfer("")
            await self.wait_for_storage()
        self.assertEqual(self.bridge.transferProgress, 1)
        self.assertIn("Changes were saved", self.bridge.message)
        self.assertIn("safety backup", self.bridge.message)
        self.assertEqual((await self.bridge.repo.get(VIDEOS, video["id"]))["output_path"], str(target))
        self.assertEqual(target.read_bytes(), b"already moved")

    async def test_storage_redacts_error_details_and_checks_default_folder_again(self):
        old = Path(self.folder.name) / "old"
        new = Path(self.folder.name) / "new"
        await self.bridge.repo.put(SUBSCRIPTIONS, self.source["id"], {"folder": str(old)})
        previews, messages = [], []
        self.bridge.transferPreview.connect(lambda kind, details: previews.append(details))
        self.bridge.transferFinished.connect(messages.append)
        settings = SimpleNamespace(output_path=str(old / "child"))
        with patch("src.backend.creator_storage.app_settings", settings):
            self.bridge.previewRelocation(str(old), str(new), "move")
            await self.wait_for_storage()
            self.assertTrue(previews[-1]["changesDefault"])
            self.assertEqual(previews[-1]["new"], str(new.resolve()))
            settings.output_path = str(new)
            self.bridge.confirmTransfer("")
            await self.wait_for_storage()
        self.assertIn("changed since the preview", messages[-1])
        self.assertFalse(await self.bridge.repo.client.request("GET", "/api/backups"))
        with patch("src.database.transfer.read_library", side_effect=OSError("Failed https://example.com/private?token=abc")):
            self.bridge.previewImport("unused.zip")
            await self.wait_for_storage()
        self.assertEqual(messages[-1], self.bridge.message)
        self.assertNotIn("private", self.bridge.message)
        self.assertNotIn("abc", self.bridge.message)

    async def test_changed_move_preview_requires_confirmation_again(self):
        old = Path(self.folder.name) / "media"
        old.mkdir()
        output = old / "completed.mp4"
        output.write_bytes(b"first")
        new = Path(self.folder.name) / "other"
        row = (await self.bridge.repo.page(VIDEOS))["items"][0]
        await self.bridge.repo.put(VIDEOS, row["id"], {"status": "completed", "output_path": str(output)})
        messages = []
        self.bridge.transferFinished.connect(messages.append)

        async def finished():
            return not self.bridge.transferBusy

        self.bridge.previewRelocation(str(old), str(new), "move")
        await self.wait_for(finished)
        output.write_bytes(b"replacement")
        self.bridge.confirmTransfer("")
        await self.wait_for(finished)
        self.assertIn("changed since the preview", messages[-1])
        self.assertEqual(output.read_bytes(), b"replacement")
        self.assertFalse(new.exists())
        self.assertFalse(await self.bridge.repo.client.request("GET", "/api/backups"))

    async def test_move_publishes_progress_and_destination_before_finished_signal(self):
        old = Path(self.folder.name) / "media"
        new = Path(self.folder.name) / "relocated"
        old.mkdir()
        video = (await self.bridge.repo.page(VIDEOS))["items"][0]
        output = old / "completed.mp4"
        output.write_bytes(b"completed media" * 100000)
        await self.bridge.repo.remember_many(self.source, [{"identity": "bellesa:video:124", "provider": "bellesa",
            "url": "https://bellesa.co/videos/124", "title": "Missing old file"}], "2026-11-15")
        absent = (await self.bridge.repo.page(VIDEOS, filter='identity = "bellesa:video:124"'))["items"][0]
        await self.bridge.repo.put(VIDEOS, absent["id"], {"status": "completed", "output_path": str(old / "missing.mp4")})
        await self.bridge.repo.put(SUBSCRIPTIONS, self.source["id"], {"folder": str(old)})
        await self.bridge.repo.put(VIDEOS, video["id"], {"status": "completed", "output_path": str(output)})
        await self.bridge._refresh()
        folders, progress = [], []
        previews = []
        self.bridge.transferPreview.connect(lambda kind, details: previews.append(details))
        self.bridge.transferProgressChanged.connect(lambda: progress.append(self.bridge.transferProgress))
        self.bridge.transferFinished.connect(lambda message: folders.append(self.bridge.sources[0]["folder"]))
        async def finished():
            return not self.bridge.transferBusy
        self.bridge.previewRelocation(str(old), str(new), "move")
        await self.wait_for(finished)
        self.bridge.confirmTransfer("")
        await self.wait_for(finished)
        self.assertEqual(folders, [str(new)])
        self.assertEqual(previews[0]["missing"], 1)
        self.assertEqual((await self.bridge.repo.get(VIDEOS, absent["id"]))["status"], "failed")
        self.assertIn(0, progress)
        self.assertIn(1, progress)
        self.assertTrue((new / output.name).is_file())
        self.assertFalse(output.exists())

    async def test_startup_checks_hashes_and_manual_check_recognizes_restored_files(self):
        row = (await self.bridge.repo.page(VIDEOS))["items"][0]
        output = Path(self.folder.name) / "completed.mp4"
        output.write_bytes(b"verified original bytes")
        await self.bridge.repo.put(VIDEOS, row["id"], {"status": "completed", "output_path": str(output)})
        self.bridge.start()
        await self.bridge._availability_task
        await self.bridge.storage.integrity_task
        self.assertEqual(self.bridge.integrityTotal, 1)
        self.assertEqual(self.bridge.integrityIssues, 0)
        self.assertTrue((await self.bridge.repo.get(VIDEOS, row["id"]))["sha256"])
        with patch("src.database.integrity.file_digest", side_effect=AssertionError("Quick checks must use metadata")):
            self.bridge.checkIntegrity()
            await self.bridge.storage.integrity_task
        self.assertIn("Unchanged since the last checksum check: 1. Hashed: 0.", self.bridge.integrityMessage)
        self.bridge.fullVerification()
        await self.bridge.storage.integrity_task
        self.assertIn("Full verification: 1 files hashed", self.bridge.integrityMessage)
        output.unlink()
        self.bridge.checkIntegrity()
        await self.bridge.storage.integrity_task
        self.assertEqual(self.bridge.integrityIssues, 1)
        self.assertEqual((await self.bridge.repo.get(VIDEOS, row["id"]))["status"], "failed")
        output.write_bytes(b"verified original bytes")
        self.bridge.checkIntegrity()
        await self.bridge.storage.integrity_task
        self.assertEqual(self.bridge.integrityIssues, 0)
        self.assertEqual((await self.bridge.repo.get(VIDEOS, row["id"]))["status"], "completed")

    async def test_full_verification_pauses_while_another_download_is_active(self):
        row = (await self.bridge.repo.page(VIDEOS))["items"][0]
        output = Path(self.folder.name) / "complete.mp4"
        output.write_bytes(b"completed media")
        await self.bridge.repo.put(VIDEOS, row["id"], {"status": "completed", "output_path": str(output)})
        active = VideoObject(url="https://bellesa.co/videos/999", title="Active", author="", length=1,
            tags=[], thumbnail_url="", video_id="999", publish_date=None, qualities=[720], status="pending", identifier="active")
        self.backend._downloads_model.add_video(active, "720")
        self.backend._downloads_model.set_status("active", "downloading")
        self.bridge.fullVerification()
        await asyncio.sleep(.05)
        self.assertTrue(self.bridge.integrityBusy)
        self.assertTrue(self.bridge.integrityPaused)
        self.backend._downloads_model.remove_video("active")
        await asyncio.wait_for(self.bridge.storage.integrity_task, 4)
        self.assertFalse(self.bridge.integrityBusy)
        self.assertFalse(self.bridge.integrityPaused)
        self.assertEqual(self.bridge.integrityIssues, 0)

    async def test_resume_refreshes_metadata_and_retains_path_and_job(self):
        video = (await self.bridge.repo.page(VIDEOS))["items"][0]
        snapshot = {"url": video["url"], "title": "Old title", "author": "", "length": 10, "tags": [], "video_id": "123",
            "publish_date": None, "qualities": [720], "status": "cancelled", "identifier": "savedjob", "output_path": str(Path(self.folder.name) / "original.mp4"), "selected_quality": "720"}
        await self.bridge.repo.put(VIDEOS, video["id"], {"status": "pending", "owner": self.source["id"], "job": "savedjob", "snapshot": snapshot})
        fresh = VideoObject(url=video["url"], title="Changed title", author="", length=10, tags=[], thumbnail_url="", video_id="123", publish_date=None, qualities=[720], status="pending")
        with patch("src.backend.creator_bridge.clients.get_video", AsyncMock(return_value=object())), patch("src.backend.creator_bridge.clients.load_video_attributes", AsyncMock(return_value=fresh)):
            self.bridge.request_refresh()
            async def completed():
                return (await self.bridge.repo.get(VIDEOS, video["id"]))["status"] == "completed"
            await self.wait_for(completed)
        row = await self.bridge.repo.get(VIDEOS, video["id"])
        self.assertEqual(row["job"], "savedjob")
        self.assertEqual(row["output_path"], snapshot["output_path"])

    async def test_android_dispatch_stages_privately_and_keeps_shared_destination(self):
        destination = "content://com.android.externalstorage.documents/tree/primary%3AMovies"
        await self.bridge.repo.put(SUBSCRIPTIONS, self.source["id"], {"folder": destination})
        fresh = VideoObject(url="https://bellesa.co/videos/123", title="Android fixture", author="", length=1,
            tags=[], thumbnail_url="", video_id="123", publish_date=None, qualities=[720], status="pending")
        with patch("src.backend.creator_dispatcher.IS_ANDROID", True), \
             patch("src.backend.creator_dispatcher.TEMP_DIRECTORY", Path(self.folder.name) / "private-state"), \
             patch("src.backend.creator_bridge.clients.get_video", AsyncMock(return_value=object())), \
             patch("src.backend.creator_bridge.clients.load_video_attributes", AsyncMock(return_value=fresh)):
            await self.bridge.library.queue(self.source["id"], "download")
            async def completed():
                return (await self.bridge.repo.page(VIDEOS, filter='status = "completed"'))["totalItems"] == 1
            await self.wait_for(completed)
            row = (await self.bridge.repo.page(VIDEOS))["items"][0]
            self.assertEqual(row["snapshot"]["export_destination"], destination)
            self.assertTrue(Path(row["output_path"]).is_relative_to(Path(self.folder.name) / "private-state/creator-downloads"))

    async def test_unavailable_resume_quality_keeps_progress_and_reports_failure(self):
        from src.shared.download_recovery import queue_record
        row = (await self.bridge.repo.page(VIDEOS))["items"][0]
        output = Path(self.folder.name) / "retained.mp4"
        output.write_bytes(b"retained-partial-data")
        saved = VideoObject(url=row["url"], title="Saved title", author="", length=10, tags=[], thumbnail_url="", video_id="123",
            publish_date=None, qualities=[720], status="cancelled", identifier="qualityjob", output_path=output, selected_quality="720")
        baseline = {"sha256": "a" * 64, "file_fingerprint": {"size": "21"}, "integrity": "changed",
                    "integrity_checked": "2026-11-17T12:00:00Z"}
        await self.bridge.repo.put(VIDEOS, row["id"], {"status": "pending", "owner": self.source["id"],
            "job": "qualityjob", "snapshot": queue_record(saved), "output_path": str(output), **baseline})
        fresh = VideoObject(url=row["url"], title="New metadata", author="", length=10, tags=[], thumbnail_url="", video_id="123",
            publish_date=None, qualities=[1080], status="pending")
        with patch("src.backend.creator_bridge.clients.get_video", AsyncMock(return_value=object())), patch("src.backend.creator_bridge.clients.load_video_attributes", AsyncMock(return_value=fresh)):
            self.bridge.request_refresh()
            async def failed():
                return (await self.bridge.repo.get(VIDEOS, row["id"]))["status"] == "failed"
            await self.wait_for(failed)
            await asyncio.sleep(.4)  # Delayed progress writes must not erase the failure.
        latest = await self.bridge.repo.get(VIDEOS, row["id"])
        self.assertEqual(latest["status"], "failed")
        self.assertIn("saved quality", latest["error"])
        self.assertEqual({field: latest[field] for field in baseline}, baseline)
        self.assertEqual(output.read_bytes(), b"retained-partial-data")
        self.assertEqual(self.backend.starts, 0)

    async def test_completed_history_matches_stable_id_across_url_variants(self):
        (Path(self.folder.name) / "already-downloaded.mp4").write_bytes(b"completed")
        await self.bridge.repo.create("video_records", {"url": "https://bellesa.co/videos/123/old-title", "video_id": "123", "status": "completed", "output_path": str(Path(self.folder.name) / "already-downloaded.mp4")})
        with patch("src.backend.creator_bridge.clients.get_video", AsyncMock(side_effect=AssertionError("Completed history must not start a transfer"))):
            await self.bridge.library.queue(self.source["id"], "download")
            async def completed():
                return (await self.bridge.repo.page(VIDEOS, filter='status = "completed"'))["totalItems"] == 1
            await self.wait_for(completed)
        self.assertEqual(self.backend.starts, 0)

    async def test_legacy_embed_record_reuses_history_and_queue_before_rescan(self):
        record = {"provider": "youporn", "url": "https://www.youporn.com/embed/123/",
                  "identity": "youporn:video:/embed/123"}
        output = Path(self.folder.name) / "completed.mp4"
        output.write_bytes(b"completed")
        watch = "https://www.youporn.com/watch/123/title/"
        row = await self.bridge.repo.create("video_records", {
            "url": watch, "video_id": "123", "status": "completed", "output_path": str(output),
        })
        dispatcher = self.bridge.dispatcher
        history = await dispatcher._completed_history(record)
        assert history is not None
        self.assertEqual(history["id"], row["id"])
        queued = SimpleNamespace(url=watch, video_id="123")
        with patch.object(self.backend._downloads_model, "job_ids", return_value=["job"]), \
                patch.object(self.backend._downloads_model, "get_video", return_value=queued):
            self.assertIs(dispatcher._existing_video(record), queued)
            self.assertIsNone(dispatcher._existing_video(dict(record, identity="youporn:video:/embed/456")))

    async def test_missing_history_file_does_not_suppress_a_download(self):
        record = (await self.bridge.repo.page(VIDEOS))["items"][0]
        await self.bridge.repo.create("video_records", {"url": record["url"], "video_id": "123",
            "status": "completed", "output_path": str(Path(self.folder.name) / "absent.mp4")})
        self.assertIsNone(await self.bridge.dispatcher._completed_history(record))

    async def test_free_preview_downloads_five_at_720p_and_does_not_expand_after_rescan(self):
        from src.shared.access import bulk_video_requires_premium
        self.backend.premium = False
        await self.bridge.repo.put(SUBSCRIPTIONS, self.source["id"], {"quality": "best"})
        await self.bridge.repo.remember_many(self.source, [
            {"identity": f"bellesa:video:{i}", "provider": "bellesa", "url": f"https://bellesa.co/videos/{i}"}
            for i in range(1, 7)], "2026-11-17")
        async def metadata(url):
            return VideoObject(url=url, title="Free preview", author="", length=1, tags=[], thumbnail_url="",
                video_id=url.rsplit("/", 1)[-1], publish_date=None, qualities=[480, 720, 1080, 2160], status="pending")
        with patch("src.backend.creator_bridge.clients.get_video", AsyncMock(side_effect=lambda url: url)), \
             patch("src.backend.creator_bridge.clients.load_video_attributes", metadata):
            await self.bridge.library.queue(self.source["id"], "download")
            async def completed():
                return (await self.bridge.repo.page(VIDEOS, filter='status = "completed"'))["totalItems"] == 5
            await self.wait_for(completed)
            self.assertEqual(self.backend.starts, 5)
            for row in (await self.bridge.repo.page(VIDEOS, filter='status = "completed"'))["items"]:
                self.assertEqual(row["snapshot"]["selected_quality"], "720")
                self.assertFalse(bulk_video_requires_premium(SimpleNamespace(**row["snapshot"])))
            preview_before = [m["id"] for m in await self.bridge.repo.preview_memberships(self.source["id"])]
            await self.bridge.repo.remember_many(self.source, [
                {"identity": "bellesa:video:999", "provider": "bellesa", "url": "https://bellesa.co/videos/999"}], "2026-11-18")
            self.assertEqual([m["id"] for m in await self.bridge.repo.preview_memberships(self.source["id"])], preview_before)
            await self.bridge.library.queue(self.source["id"], "download")
            outside = (await self.bridge.repo.page(VIDEOS, filter='status = "new"'))["items"][0]
            await self.bridge.repo.put(VIDEOS, outside["id"], {"status": "pending", "owner": self.source["id"]})
            self.bridge.request_refresh()
            async def blocked():
                return (await self.bridge.repo.get(VIDEOS, outside["id"]))["status"] == "paused"
            await self.wait_for(blocked)
            self.assertEqual(self.backend.starts, 5)
            with self.assertRaisesRegex(PermissionError, "Automatic"):
                await self.bridge.library.queue(self.source["id"], "automatic")
            visible = await self.bridge.repo.video_page(self.source["id"], preview=True)
            self.assertEqual(visible["totalItems"], 5)
            counts = (await self.bridge.library.subscriptions())[0]["counts"]
            self.assertEqual((counts["total"], counts["completed"]), (5, 5))
