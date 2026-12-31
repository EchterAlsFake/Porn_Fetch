"""Restore local queue rows and coalesce atomic snapshots outside the GUI thread."""
from __future__ import annotations

import asyncio
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from src.shared.download_recovery import preserve_queue, queue_snapshot, read_queue, resolve_snapshot, write_queue


def _write_snapshot(path: Path, jobs: list[str], previous: dict, changes: dict) -> dict:
    """Only plain detached data crosses into the writer thread."""
    records = {}
    for job in jobs:
        if job in changes:
            snapshot = changes[job]
            records[job] = resolve_snapshot(snapshot) if snapshot is not None else None
        else:
            records[job] = previous[job]
    write_queue(path, [row for row in records.values() if row is not None])
    return records


class DownloadRecovery:
    SAVE_DELAY = 0.2
    PROGRESS_DELAY = 2.0
    RETRY_DELAYS = (0.25, 1.0)

    def __init__(self, backend, path: Path):
        self.backend, self.path = backend, path
        self.task: asyncio.Task | None = None
        self.closing = False
        self.restoring = False
        self._protected = False
        self._records: dict[str, dict | None] = {}
        self._changed_jobs: set[str] = set()
        self._urgent = asyncio.Event()
        self.lock = asyncio.Lock()
        self.model = backend._downloads_model
        self.dirty = bool(self.model.rowCount())
        self.model.rowsInserted.connect(self._inserted)
        self.model.rowsRemoved.connect(self.changed)
        self.model.dataChanged.connect(self._updated)

    def _warn(self, message: str) -> None:
        self.backend.notifications.publish(message, severity="warning", key="queue-recovery")

    def restore(self) -> None:
        rejected: list[int] = []
        self.restoring = True
        try:
            rows = read_queue(self.path, rejected=rejected)
            for video, progress in rows:
                quality = video.selected_quality
                self.backend.download_manager.add_video(video)
                if quality:
                    self.model.restore_quality(video.identifier, quality)
                self.model.update_progress(video.identifier, progress)
            if rejected:
                backup = preserve_queue(self.path)
                self.dirty = bool(rows)  # Rewrite salvaged rows once, after preserving the original.
                self.backend.logger.warning("Skipped %d invalid queue rows. Backup: %s", len(rejected), backup.name)
                self._warn(QCoreApplication.translate(
                    "DownloadRecovery",
                    "Some downloads could not be restored. The original queue was backed up as %s."
                ) % backup.name)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as error:
            # Unknown formats and failed backups must survive shutdown and future changes.
            self._protected = True
            self.backend.logger.warning("Preserving saved download queue (%s)", type(error).__name__)
            self._warn(QCoreApplication.translate(
                "DownloadRecovery",
                "The saved download queue could not be recovered safely. The original file is unchanged. "
                "Queue changes will not be saved this session."
            ))
        finally:
            self.restoring = False

    def _inserted(self, parent, first, last):
        self._updated(self.model.index(first, 0), self.model.index(last, 0), [])

    def _updated(self, first, last, roles):
        if self.restoring or self.closing or self._protected:
            return
        model = self.model
        # A title-only signal renumbers existing rows after removal or undo.
        if roles and not {model.StatusRole, model.ProgressRole, model.SelectedQualityRole,
                          model.AvailableQualitiesRole, model.AuthorRole, model.DurationRole}.intersection(roles):
            return
        for row in range(first.row(), last.row() + 1):
            self._changed_jobs.add(model.data(model.index(row, 0), model.JobIdRole))
        self.changed(progress_only=roles == [model.ProgressRole])

    def changed(self, *_, progress_only: bool = False) -> None:
        if self.closing or self.restoring or self._protected:
            return
        self.dirty = True
        if not progress_only:
            self._urgent.set()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # Early startup. The next change or shutdown will flush the queue.
        if self.task is None or self.task.done():
            self.task = loop.create_task(self._delayed_save(), name="download-queue-save")

    async def _delayed_save(self) -> None:
        while self.dirty and not self.closing:
            if not self._urgent.is_set():
                try:
                    await asyncio.wait_for(self._urgent.wait(), self.PROGRESS_DELAY)
                except TimeoutError:
                    pass
            if self._urgent.is_set() and not self.closing:
                await asyncio.sleep(self.SAVE_DELAY)
            if self.closing or not self.dirty or not await self._flush():
                return

    async def _flush(self) -> bool:
        for attempt in range(len(self.RETRY_DELAYS) + 1):
            try:
                await self.save()
                return True
            except (OSError, ValueError, TypeError, RuntimeError) as error:
                if attempt == len(self.RETRY_DELAYS):
                    self.backend.logger.warning("Could not save download queue (%s)", type(error).__name__)
                    self._warn(QCoreApplication.translate(
                        "DownloadRecovery",
                        "Could not save the download queue. Recent changes may be lost after restarting."
                    ))
                    return False
                await asyncio.sleep(self.RETRY_DELAYS[attempt])
        return False

    async def save(self) -> None:
        if self._protected:
            return
        async with self.lock:
            jobs = self.model.job_ids()
            changes = {}
            for job in jobs:
                if job in self._records and job not in self._changed_jobs:
                    continue
                video, progress, status, override = self.model.recovery_entry(job)
                if status == "completed" or (video.pending_template and not video.video_id):
                    changes[job] = None  # Transient direct lookup without a destination.
                    continue
                record = queue_snapshot(video, progress, status=status)
                # A pending row with no override follows future default changes.
                # Started rows must keep the actual checkpoint resolution.
                if override or status == "pending":
                    record["selected_quality"] = override
                changes[job] = record

            # Events during disk I/O belong to the next snapshot, even for the same job.
            self._changed_jobs.clear()
            self.dirty = False
            self._urgent.clear()
            try:
                self._records = await asyncio.to_thread(_write_snapshot, self.path, jobs, self._records, changes)
            except BaseException:
                self._changed_jobs.update(changes)
                self.dirty = True
                raise

    async def close(self) -> None:
        self.closing = True
        self._urgent.set()
        if self.task is not None:
            await self.task
        if self.dirty:
            await self._flush()
