"""Qt/QML adapter for the Qt-free PocketBase services."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from src.backend.config import IS_ANDROID, app_settings
from src.shared.async_utils import wait_for_completion
from src.shared.error_reporting import redact_log_text
from src.shared.media import VideoObject

from .errors import PocketBaseStartupError
from .service import PocketBaseService
from .tracker import PocketBaseTracker


class DatabaseBridge(QObject):
    """Expose download tracking and dashboard data to QML."""

    iteratorsChanged = Signal()
    statisticsChanged = Signal()
    dashboardReady = Signal("QVariantMap")
    historyReadFailedChanged = Signal()
    downloadSaved = Signal(str)
    initializationFailed = Signal(str)
    busyChanged = Signal()

    def __init__(
        self,
        parent: QObject | None = None,
        tracker: PocketBaseTracker | None = None,
        *,
        tracking_supported: bool = True,
    ):
        super().__init__(parent)
        self._tasks: set[asyncio.Task[Any]] = set()
        self._startup_task: asyncio.Task[None] | None = None
        self._refresh_task: asyncio.Task[None] | None = None
        self._dashboard_task: asyncio.Task[None] | None = None
        self._dashboard_dirty = False
        self._history_read_failed = False
        self._close_task: asyncio.Task[None] | None = None
        # Android history stays disabled; Creators explicitly opens the same tracker.
        self._tracker = tracker or PocketBaseTracker(
            data_path=app_settings.pocketbase_data_path,
            enabled=tracking_supported and not IS_ANDROID and bool(app_settings.track_videos),
            legacy_sqlite_path=app_settings.legacy_database_path,
        )
        self._listeners = {
            "on_download_saved": self.downloadSaved.emit,
            "on_iterators_changed": self.iteratorsChanged.emit,
            "on_statistics_changed": self.statisticsChanged.emit,
            "on_initialization_failed": self._startup_failed,
        }
        for name, listener in self._listeners.items():
            setattr(self._tracker, name, listener)

    @property
    def tracker(self) -> PocketBaseTracker:
        return self._tracker

    @property
    def _enabled(self) -> bool:
        return self._tracker.enabled

    @property
    def _service(self) -> PocketBaseService | None:
        return self._tracker._service

    @Property(bool, notify=busyChanged)
    def busy(self) -> bool:
        return bool(self._tasks)

    @Property(bool, constant=True)
    def trackingEnabled(self) -> bool:
        return self._tracker.enabled

    @Property(bool, notify=historyReadFailedChanged)
    def historyReadFailed(self) -> bool:
        return self._history_read_failed

    def _set_read_failed(self, failed: bool) -> None:
        if self._history_read_failed != failed:
            self._history_read_failed = failed
            self.historyReadFailedChanged.emit()

    def _startup_failed(self, message: str) -> None:
        self._set_read_failed(True)
        self.initializationFailed.emit(message)

    def _track_task(self, task: asyncio.Task[Any]) -> None:
        if task in self._tasks:
            return
        if task.done():
            self._report_error(task)
            if task is self._refresh_task:
                self._refresh_task = None
            return
        was_busy = self.busy
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        if not was_busy:
            self.busyChanged.emit()

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        self._report_error(task)
        if task is self._refresh_task:
            self._refresh_task = None
        if not self._tasks:
            self.busyChanged.emit()

    def _report_error(self, task: asyncio.Task[Any]) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if isinstance(error, PocketBaseStartupError):
            return  # The startup callback covers every waiter on the same failure.
        if task is self._refresh_task:
            self._set_read_failed(error is not None)
        if error is not None:
            if task is self._dashboard_task:
                self._set_read_failed(True)
            self._history_error(error, refresh=task is self._refresh_task or task is self._dashboard_task)

    def _history_error(self, error: BaseException, *, refresh: bool = False) -> None:
        detail = redact_log_text(error, hide_urls=True)
        if self._close_task is not None:
            logging.getLogger(__name__).error("History task failed during shutdown: %s", detail)
            return
        message = (self.tr("Could not refresh download history: %s") if refresh
                   else self.tr("Could not save download history: %s"))
        self.initializationFailed.emit(message % detail)

    def start(self) -> None:
        if self._tracker.enabled and self._close_task is None and self._refresh_task is None:
            startup = self._tracker.schedule_startup()
            if startup is not self._startup_task:
                self._set_read_failed(False)
            self._startup_task = startup
            self._track_task(self._startup_task)

    @Slot()
    def refresh(self) -> None:
        """Reload persisted history without blocking the GUI or duplicating requests."""
        if self._close_task is not None or not self._tracker.enabled or self._refresh_task is not None:
            return
        if self._startup_task in self._tasks:
            return  # The initial load already refreshes both collections.
        self._refresh_task = asyncio.create_task(self._tracker.refresh_cache(), name="history-refresh")
        self._track_task(self._refresh_task)

    @Slot(object)
    def on_video_updated(self, video: VideoObject) -> None:
        # A partial row must not replace a complete history record. The
        # preparation task emits video_updated once it has verified the item.
        if self._tracker.enabled and self._close_task is None and not video.pending_template:
            try:
                # The tracker snapshots mutable metadata synchronously before scheduling.
                task = self._tracker.spawn_save_video(video)
            except Exception as error:
                self._history_error(error)
                return
            self._track_task(task)

    @Slot(result=list)
    def getAvailableIterators(self) -> list[dict[str, Any]]:
        return self._tracker.get_available_iterators()

    @Slot(str, result=list)
    def getFailedVideosForIterator(self, iterator_url: str) -> list[dict[str, Any]]:
        return self._tracker.get_failed_videos(iterator_url)

    @staticmethod
    def _status_bucket(status: str | None) -> str:
        return PocketBaseTracker.status_bucket(status)

    @Slot(result="QVariantMap")
    def getDashboardStats(self) -> dict[str, Any]:
        return self._tracker.get_dashboard_stats()

    @Slot()
    def requestDashboardStats(self) -> None:
        """Coalesce updates while a visible dashboard is counting records."""
        if self._close_task is not None or not self.trackingEnabled:
            return
        if self._dashboard_task is not None and not self._dashboard_task.done():
            self._dashboard_dirty = True
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # QML can be constructed before the application event loop starts.
            self.dashboardReady.emit(self.getDashboardStats())
            return
        self._dashboard_task = loop.create_task(self._update_dashboard(), name="history-statistics")
        self._track_task(self._dashboard_task)

    async def _update_dashboard(self) -> None:
        while self._close_task is None:
            self._dashboard_dirty = False
            stats = await self._tracker.read_dashboard_stats()
            if not self._dashboard_dirty and self._close_task is None:
                self.dashboardReady.emit(stats)
                return

    async def close(self) -> None:
        """Join a single drain even if the application cancels a shutdown waiter."""
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._drain(), name="history-close")
        await wait_for_completion(self._close_task)

    async def _drain(self) -> None:
        # Disconnect only our own callbacks. No late signals into closing QML objects.
        for name, listener in self._listeners.items():
            if getattr(self._tracker, name) is listener:
                setattr(self._tracker, name, None)
        self._listeners.clear()
        if self._refresh_task is not None:
            self._refresh_task.cancel()
        if self._dashboard_task is not None:
            self._dashboard_task.cancel()
        tasks = tuple(self._tasks)
        try:
            if tasks:
                _, pending = await asyncio.wait(tasks, timeout=15)
                if pending:
                    logging.getLogger(__name__).warning("Timed out flushing %d history tasks", len(pending))
                    for task in pending:
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            await self._tracker.close()
