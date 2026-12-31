"""QML adapter for creator subscriptions and their persistent download queue."""

from __future__ import annotations

import asyncio
import logging
from contextlib import aclosing
from pathlib import Path
from urllib.parse import unquote, urlsplit

from base_api import make_iterator_config
from PySide6.QtCore import Property, QObject, Signal, Slot

from src.backend import clients
from src.backend.config import IS_ANDROID, app_settings
from src.backend.creator_dispatcher import CreatorDispatcher
from src.backend.creator_sources import resolve_subscription, scan_subscription
from src.backend.creator_storage import CreatorStorage
from src.database.creators import MEMBERSHIPS, SCANS, VIDEO_PAGE_SIZE, VIDEOS, CreatorRepository, quoted
from src.database.service import PocketBaseService
from src.shared.account_capabilities import ACCOUNT_PROVIDERS
from src.shared.creator_library import ACTIVE, CREATOR_QUALITIES, DOWNLOADABLE, CreatorLibrary, loaded, source_url
from src.shared.error_reporting import redact_log_text
from src.shared.provider_accounts import SessionExpired, verify_account_session
from src.shared.provider_routing import ContentKind, route_url
from src.shared.public_media import guest_account_url

logger = logging.getLogger(__name__)
STATES = ["", "new", "pending", "downloading", "paused", "completed", "failed", "ignored"]


class CreatorBridge(QObject):
    changed = Signal()
    viewChanged = Signal()
    aboutToChange = Signal()
    saveFinished = Signal(str, str)
    subscriptionImportChanged = Signal()
    transferPreview = Signal(str, "QVariantMap")
    transferFinished = Signal(str)
    transferProgressChanged = Signal()
    integrityChanged = Signal()

    def __init__(self, backend, tracker, *, supported=True, parent=None):
        super().__init__(parent)
        self.backend, self.tracker, self.supported = backend, tracker, supported
        self.library: CreatorLibrary | None = None
        self._dispatcher: CreatorDispatcher | None = None
        self.storage = CreatorStorage(self)
        self._sources: list[dict] = []
        self._rows: list[dict] = []
        self._history: list[dict] = []
        self._total = 0
        self._selection = ("", "", 1)
        self._view_state = "ready"
        self._message = "" if supported else "Creator subscriptions are not available on iOS yet."
        self._availability = "checking" if supported else "unsupported"
        self._availability_error = ""
        self._availability_task: asyncio.Task | None = None
        self._saving = False
        self._import_task: asyncio.Task | None = None
        self._import_state: dict = {}
        self._tasks: set[asyncio.Task] = set()
        self._start_lock = asyncio.Lock()
        self._refresh_lock = asyncio.Lock()
        self._refresh_task: asyncio.Task | None = None
        self._refresh_dirty = False
        self._closing = False
        self._started = False
        app_settings.parallelDownloadsChanged.connect(self.request_dispatch)
        model = backend._downloads_model
        model.dataChanged.connect(self._downloads_changed)
        model.rowsAboutToBeRemoved.connect(self._before_removal)
        model.rowsInserted.connect(self._queue_changed)
        model.rowsRemoved.connect(self._queue_changed)
        model.modelReset.connect(self._queue_changed)
        backend.download_manager.video_updated.connect(self._video_updated)
        app_settings.outputPathChanged.connect(self._defaults_changed)
        app_settings.androidOutputFolderChanged.connect(self._defaults_changed)

    def require_library(self) -> CreatorLibrary:
        if self.library is None:
            raise RuntimeError("Creator library is not initialized")
        return self.library

    @property
    def repo(self) -> CreatorRepository:
        return self.require_library().repo

    @property
    def dispatcher(self) -> CreatorDispatcher:
        if self._dispatcher is None:
            raise RuntimeError("Creator dispatcher is not initialized")
        return self._dispatcher

    def owns_job(self, job: str) -> bool:
        return self._dispatcher is not None and job in self.dispatcher.state.jobs

    @Property(list, notify=changed)
    def sources(self):
        return self._sources

    @Property(list, notify=viewChanged)
    def videos(self):
        return self._rows

    @Property(list, notify=viewChanged)
    def scanHistory(self):
        return self._history

    @Property(int, notify=viewChanged)
    def videoTotal(self):
        return self._total

    @Property(str, notify=viewChanged)
    def viewState(self):
        return self._view_state

    @Property(int, constant=True)
    def videoPageSize(self):
        return VIDEO_PAGE_SIZE

    @Property("QStringList", constant=True)
    def qualityValues(self):
        return list(CREATOR_QUALITIES)

    @Property(str, notify=changed)
    def message(self):
        return self._message

    @Property(bool, notify=changed)
    def available(self):
        return self._availability == "ready"

    @Property(str, notify=changed)
    def availability(self):
        return self._availability

    @Property(str, notify=changed)
    def availabilityError(self):
        return self._availability_error

    @Property(bool, constant=True)
    def canManageComponents(self):
        return self.supported and not IS_ANDROID and bool(getattr(self.backend, "maintenance_available", False))

    @Property(str, constant=True)
    def availabilityHelp(self):
        if not self.supported:
            return self.tr("Creator subscriptions need a native PocketBase runtime. This is not available on iOS yet.")
        if IS_ANDROID:
            return self.tr(
                "1. Install an updated Porn Fetch APK for your device architecture. PocketBase is included in the APK.\n2. Reopen Porn Fetch and choose Check again.\nIf you build from source, use scripts/build_android.py so the PocketBase library is compiled and bundled."
            )
        if self.canManageComponents:
            return self.tr(
                "1. Choose Manage components below.\n2. Select the PocketBase component and finish the installation. Close Porn Fetch if the installer asks.\n3. Return to Creators and choose Check again."
            )
        return self.tr(
            "1. For a source checkout, run this command from the project folder:\nuv run python Porn_Fetch_CLI.py --install-pocketbase\n2. For a portable copy, place the PocketBase executable in third_party beside Porn Fetch, or install it on PATH. You can also set PORN_FETCH_POCKETBASE_BINARY to its full path.\n3. Choose Check again. If PocketBase is already installed, open the error details and check its executable and database folder permissions."
        )

    @Slot()
    def manageComponents(self):
        if self.canManageComponents:
            self.backend.open_maintenance("components")

    @Property(bool, notify=changed)
    def saving(self):
        return self._saving

    @Property(bool, notify=changed)
    def premium(self):
        return self.backend.has_premium_access()

    @Slot()
    def refreshAccess(self):
        self.changed.emit()
        self.request_refresh()

    @Property(bool, notify=changed)
    def activity(self):
        return (
            self._saving
            or self.transferBusy
            or bool(self._dispatcher and self.dispatcher.workers)
            or bool(self.library and any(not task.done() for task in self.library.scan_tasks.values()))
        )

    @Slot()
    def _defaults_changed(self):
        self.changed.emit()

    @Property(str, constant=True)
    def defaultQuality(self):
        return "best"

    @Property(str, notify=changed)
    def defaultFolder(self):
        if IS_ANDROID:
            return app_settings.android_output_folder
        return str(Path(app_settings.output_path).expanduser().resolve())

    @Property(bool, constant=True)
    def mobileStorage(self):
        return IS_ANDROID

    @Property(bool, notify=changed)
    def transferBusy(self):
        return self.storage.transfer_busy

    @Property(float, notify=transferProgressChanged)
    def transferProgress(self):
        return self.storage.transfer_progress

    @Property(str, notify=transferProgressChanged)
    def transferStage(self):
        return self.storage.transfer_stage

    @Property(bool, constant=True)
    def transferSupported(self):
        return self.supported and not IS_ANDROID

    @Property(bool, notify=integrityChanged)
    def integrityBusy(self):
        return self.storage.integrity_busy

    @Property(str, notify=integrityChanged)
    def integrityMessage(self):
        return self.storage.integrity_message

    @Property(int, notify=integrityChanged)
    def integrityDone(self):
        return self.storage.integrity_done

    @Property(int, notify=integrityChanged)
    def integrityTotal(self):
        return self.storage.integrity_total

    @Property(int, notify=integrityChanged)
    def integrityIssues(self):
        return self.storage.integrity_issues

    @Property(bool, notify=integrityChanged)
    def integrityPaused(self):
        return self.storage.integrity_busy and self.storage.integrity_pause.is_set()

    @Slot()
    def checkIntegrity(self):
        self.storage.start_integrity(False)

    @Slot()
    def fullVerification(self):
        self.storage.start_integrity(True)

    @Slot(str)
    def exportLibrary(self, destination):
        self.storage.exportLibrary(destination)

    @Slot(str)
    def previewImport(self, filename):
        self.storage.previewImport(filename)

    @Slot(str, str, str)
    def previewRelocation(self, old_folder, new_folder, mode):
        self.storage.previewRelocation(old_folder, new_folder, mode)

    @Slot(str)
    def confirmTransfer(self, mode):
        self.storage.confirmTransfer(mode)

    @Slot()
    def cancelTransfer(self):
        self.storage.cancelTransfer()

    def _spawn(self, coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task):
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()):
            self.report_error(error)

    def report_error(self, error: BaseException):
        logger.error("Creator operation failed (%s)", type(error).__name__)
        self._message = redact_log_text(error, hide_urls=True) or self.tr("Creator operation failed. Try again.")
        self.changed.emit()

    async def ensure_ready(self) -> CreatorLibrary:
        if not self.supported:
            raise RuntimeError(self._message)
        async with self._start_lock:
            if self.library is not None:
                return self.library
            self._availability = "checking"
            self._availability_error = ""
            self.changed.emit()
            try:
                await asyncio.to_thread(self._check_runtime)
                client = await self.tracker.open_database()
                repo = CreatorRepository(client)
                await repo.enable_batches()
                library = CreatorLibrary(
                    repo,
                    scan_subscription,
                    changed=self.request_view,
                    queued=self.request_dispatch,
                    premium=self.backend.has_premium_access,
                    mobile=IS_ANDROID,
                )
                await library.recover()
                dispatcher = CreatorDispatcher(self, library)
                await dispatcher.state.restore()
                self.library, self._dispatcher = library, dispatcher
                self._availability = "ready"
            except Exception as error:
                self._availability = "unavailable"
                self._availability_error = str(error)
                raise
            finally:
                self.changed.emit()
        return library

    def _check_runtime(self):
        if self.tracker.is_running:
            return
        if IS_ANDROID:
            from src.database.android import AndroidPocketBaseService

            AndroidPocketBaseService(self.tracker.data_path)._load()
        else:
            from src.database.installer import verify_pocketbase_binary

            service = self.tracker._service or PocketBaseService(
                self.tracker.data_path, binary_path=self.tracker.binary_path
            )
            verify_pocketbase_binary(service.find_binary())

    @Slot()
    def checkAvailability(self):
        if not self.supported or self._closing:
            return
        if self._availability_task is None or self._availability_task.done():
            self._availability_task = self._spawn(self._check_availability())

    async def _check_availability(self):
        try:
            await self.ensure_ready()
            self.request_dispatch()
            await self._refresh()
        except Exception as error:
            logger.info("Creator PocketBase check failed: %s", error)

    def start(self):
        if self._started or not self.supported:
            return
        self._started = True
        self._availability_task = self._spawn(self._startup())

    async def _startup(self):
        try:
            library = await self.ensure_ready()
        except Exception:
            logger.info("Creator PocketBase is unavailable: %s", self._availability_error)
            return
        # The initial entitlement check is already started by first-use startup.
        while self.backend._license_bridge is not None and self.backend._license_bridge.busy and not self._closing:
            await asyncio.sleep(0.1)
        await self._refresh()
        self.checkIntegrity()
        for source in self._sources:
            if source.get("startup") and not self._closing and not self.storage.transfer_busy:
                self._watch_scan(library.scan(source["id"], "startup"))

    def request_dispatch(self, *_):
        if self._dispatcher is not None:
            self.dispatcher.wake()

    def request_refresh(self):
        """Reconcile both the view and pending work after external library changes."""
        self.request_dispatch()
        self.request_view()

    def request_view(self):
        self._refresh_dirty = True
        if not self._closing and (self._refresh_task is None or self._refresh_task.done()):
            self._refresh_task = self._spawn(self._refresh_loop())

    async def _refresh_loop(self):
        while self._refresh_dirty and not self._closing:
            await asyncio.sleep(0.15)
            # Include changes made during the debounce interval in this read.
            self._refresh_dirty = False
            selection = self._selection
            try:
                await self._refresh()
            except Exception as error:
                if selection != self._selection:
                    continue
                self._view_state = "error"
                self.viewChanged.emit()
                logger.error("Creator library refresh failed (%s)", type(error).__name__)

    async def _refresh(self):
        async with self._refresh_lock:
            await self._refresh_view()

    async def _refresh_view(self):
        if self.library is None:
            return
        sources = await self.library.subscriptions()
        rows, total, history = [], 0, []
        source_id, status, page = self._selection
        if source_id and any(s["id"] == source_id for s in sources):
            history = (
                await self.repo.page(SCANS, size=10, filter=f"subscription = {quoted(source_id)}", sort="-started,id")
            )["items"]
            result = await self.repo.video_page(source_id, status, page, preview=not self.premium)
            total = result["totalItems"]
            for member in result["items"]:
                video = member.get("expand", {}).get("video", {})
                row = dict(
                    video,
                    id=member["id"],
                    videoId=video["id"],
                    status="ignored" if member["ignored"] else video["status"],
                    duration=video.get("duration", ""),
                    published=video.get("published", ""),
                    quality=video.get("quality") or "",
                    progress=video.get("progress", 0),
                )
                row["title"] = row.get("title") or Path(video["url"].split("?")[0]).name or "Video"
                if row["status"] in {"preparing", "queued"}:
                    row["status"] = "pending"
                rows.append(row)
        if self._selection != (source_id, status, page):
            self.request_view()
            return
        self.aboutToChange.emit()
        self._sources, self._rows, self._total, self._history = sources, rows, total, history
        self._view_state = "ready"
        self.viewChanged.emit()
        self.changed.emit()

    @Slot(str, int, int)
    def select(self, id, filter_index, page):
        selection = (id, STATES[max(0, min(filter_index, len(STATES) - 1))], max(1, page + 1))
        if selection != self._selection or self._view_state == "error":
            # Never display actionable rows under another subscription or filter.
            self._rows = []
            if id != self._selection[0]:
                self._history = []
            if selection[:2] != self._selection[:2]:
                self._total = 0
            self._selection = selection
            self._view_state = "loading" if id else "ready"
            self.viewChanged.emit()
        self.request_view()

    @Slot(str, result=str)
    def providerForUrl(self, url):
        try:
            return route_url(source_url(url)).provider
        except ValueError:
            return ""

    @Property("QVariantMap", notify=subscriptionImportChanged)
    def subscriptionImport(self):
        return dict(self._import_state)

    @Slot(str)
    def importSubscriptions(self, key):
        provider = ACCOUNT_PROVIDERS.get(key)
        if (
            not provider
            or not provider.creator_import
            or not self.available
            or self._closing
            or self._saving
            or self.storage.transfer_busy
            or self.backend.accountStates[key]["phase"] != "connected"
        ):
            return
        self._saving = True
        self._import_state = {"provider": key, "phase": "loading", "added": 0, "existing": 0, "failed": 0}
        self._import_task = self._spawn(self._import_subscriptions(key, clients.account_client(key)))
        self.subscriptionImportChanged.emit()
        self.changed.emit()

    async def _import_subscriptions(self, key, client):
        state = self._import_state

        def session_changed():
            return self.backend.accountStates[key]["phase"] != "connected" or clients.account_client(key) is not client

        task = asyncio.current_task()

        def cancel_on_disconnect():
            if session_changed() and task is not None:
                task.cancel()

        self.backend.accountStateChanged.connect(cancel_on_disconnect)
        try:
            library = self.require_library()
            if session_changed():
                state["phase"] = "stopped"
                return
            folder = self.defaultFolder
            if not folder:
                state["phase"] = "folder"
                return
            await verify_account_session(client, key)
            config = make_iterator_config(load_specific_sources=())
            async with aclosing(client.account.get_subscriptions(pages="all", iterator_config=config)) as stream:
                async for result in stream:
                    if result.error is not None and result.stage == "page":
                        raise result.error
                    try:
                        creator = result.unwrap()
                        url = guest_account_url(creator.url)
                        route = route_url(url)
                        category = key == "tnaflix" and route.kind == ContentKind.COLLECTION
                        if route.provider != key or (route.kind != ContentKind.PROFILE and not category):
                            raise ValueError("Expected a subscription from the connected provider")
                        name = loaded(creator, "name") or unquote(urlsplit(url).path.rstrip("/").split("/")[-1])
                        values = {"url": url, "name": name, "folder": folder, "quality": self.defaultQuality}
                        source_id = await library.save("", values, resolve_subscription, skip_existing=True)
                    except Exception:
                        state["failed"] += 1
                    else:
                        if source_id:
                            state["added"] += 1
                            self._watch_scan(library.scan_tasks.get(source_id))
                        else:
                            state["existing"] += 1
                    self.subscriptionImportChanged.emit()
            state["phase"] = "done"
        except asyncio.CancelledError:
            state["phase"] = "stopped"
            raise
        except SessionExpired:
            state["phase"] = "expired"
        except Exception:
            state["phase"] = "error"
        finally:
            self.backend.accountStateChanged.disconnect(cancel_on_disconnect)
            self._saving = False
            self._import_task = None
            self.subscriptionImportChanged.emit()
            self.changed.emit()
            self.request_view()

    @Slot(str, "QVariantMap")
    def save(self, id, values):
        if self._saving or self._closing or self.storage.transfer_busy:
            return
        self._saving = True
        self.changed.emit()
        self._spawn(self._save(id, values))

    async def _save(self, id, values):
        error = ""
        try:
            library = await self.ensure_ready()
            id = await library.save(id, values, resolve_subscription)
            self._watch_scan(library.scan_tasks.get(id))
        except Exception as exc:
            error = redact_log_text(exc, hide_urls=True) or self.tr("Could not save this subscription. Try again.")
        else:
            # The subscription has already committed. A failed view read
            # should not ask the user to submit the same subscription twice.
            try:
                await self._refresh()
            except Exception as exc:
                self.report_error(exc)
                self.request_view()
        finally:
            self._saving = False
            self.changed.emit()
            self.saveFinished.emit(id, error)

    def _watch_scan(self, task):
        if task is not None:
            task.add_done_callback(self._scan_done)

    def _scan_done(self, task):
        if not task.cancelled() and (error := task.exception()):
            self.report_error(error)
        self.request_view()

    @Slot(str)
    def scan(self, id):
        if self._closing or self.storage.transfer_busy:
            return

        async def action():
            library = await self.ensure_ready()
            active = library.scan_tasks.get(id)
            if active is not None and not active.done():
                await library.cancel_scan(id)
            else:
                self._watch_scan(library.scan(id))

        self._spawn(action())

    @Slot(str, str)
    def bulk(self, id, action):
        if self._closing or self.storage.transfer_busy:
            return

        async def apply():
            library = await self.ensure_ready()
            if action == "pause":
                await self.dispatcher.pause(id)
            else:
                await library.queue(id, action)
            self.request_view()

        self._spawn(apply())

    @Slot(str, str, str)
    def videoAction(self, source_id, member_id, action):
        if self._closing or self.storage.transfer_busy:
            return

        async def apply():
            library = await self.ensure_ready()
            async with library.write_lock:
                member = await self.repo.get(MEMBERSHIPS, member_id)
                if member["subscription"] != source_id:
                    raise ValueError(self.tr("This video belongs to a different subscription."))
                video = await self.repo.get(VIDEOS, member["video"])
                if action in {"ignored", "new"}:
                    if action == "ignored":
                        await self.dispatcher.release_owner(source_id, video)
                    await self.repo.put(MEMBERSHIPS, member_id, {"ignored": action == "ignored"})
                elif action == "paused" and not member["ignored"] and video["status"] in ACTIVE:
                    if video.get("job"):
                        self.dispatcher.stop_job(video["job"])
                    await self.repo.put(VIDEOS, video["id"], {"status": "paused"})
                elif action == "downloading" and not member["ignored"] and video["status"] in DOWNLOADABLE:
                    await library.download_index(source_id, video["id"])
                    await self.repo.put(VIDEOS, video["id"], {"status": "pending", "owner": source_id, "error": ""})
            self.request_refresh()

        self._spawn(apply())

    @Slot(str)
    def remove(self, id):
        if self._closing or self.storage.transfer_busy:
            return

        async def apply():
            library = await self.ensure_ready()
            await library.remove(id, release_owner=self.dispatcher.release_owner)
            self.request_dispatch()

        self._spawn(apply())

    def _queue_changed(self, *_):
        self.storage.update_integrity_pause()

    def _before_removal(self, parent, first, last):
        if self._dispatcher is not None:
            self.dispatcher.state.before_removal(parent, first, last)

    def _downloads_changed(self, first, last, roles):
        model = self.backend._downloads_model
        if not roles or model.StatusRole in roles:
            self.storage.update_integrity_pause()
        if self._dispatcher is None or not self.dispatcher.state.jobs:
            return
        if roles and not any(
            role in roles for role in (model.StatusRole, model.ProgressRole, model.SelectedQualityRole)
        ):
            return
        for row in range(first.row(), last.row() + 1):
            self.dispatcher.state.changed(model.data(model.index(row, 0), model.JobIdRole))

    def _video_updated(self, video):
        if self._dispatcher is not None:
            self.dispatcher.state.changed(video.identifier)

    async def stop(self):
        self._closing = True
        if self._import_task is not None:
            self._import_task.cancel()
            await asyncio.gather(self._import_task, return_exceptions=True)
        await self.storage.stop()
        if self.library:
            await self.library.close()
        if self._dispatcher:
            await self.dispatcher.stop()

    async def close(self):
        await self.stop()
        if self._dispatcher:
            self.dispatcher.state.stop_writer()
        pending = [t for t in self._tasks if t is not asyncio.current_task() and not t.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if self._dispatcher:
            await self.dispatcher.state.flush()
