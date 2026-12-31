"""Creator library transfers and cooperative file verification."""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from src.backend.config import app_settings
from src.database.constants import VIDEO_COLLECTION
from src.database.creators import SUBSCRIPTIONS, VIDEOS
from src.shared.error_reporting import redact_log_text
from src.shared.file_io import run_worker

if TYPE_CHECKING:
    from src.backend.creator_bridge import CreatorBridge

logger = logging.getLogger(__name__)


@dataclass
class ImportPreview:
    tables: dict
    state: dict[str, tuple[int, bytes]]


@dataclass
class MovePreview:
    old_folder: str
    new_folder: str
    mode: str
    plan: dict
    output: Path | None


def _mapped_output(plan):
    from src.database.relocate import mapped_path

    return mapped_path(app_settings.output_path, Path(plan["old"]), Path(plan["new"]))


class CreatorStorage:
    def __init__(self, bridge: CreatorBridge):
        self.bridge = bridge
        self.tracker = bridge.tracker
        self.transfer_busy = False
        self.transfer_progress = -1.0
        self.transfer_stage = ""
        self._pending_transfer: ImportPreview | MovePreview | None = None
        self._preview_cancelled = False
        self.integrity_task: asyncio.Task | None = None
        self._integrity_stop = threading.Event()
        self.integrity_pause = threading.Event()
        self.integrity_busy = False
        self.integrity_message = ""
        self.integrity_done = self.integrity_total = self.integrity_issues = 0

    async def stop(self):
        self._integrity_stop.set()
        if self.integrity_task is not None and not self.integrity_task.done():
            await self.integrity_task

    def _relocation_progress(self, done, total):
        self.transfer_progress = min(1.0, done / total) if total else -1.0
        self.transfer_stage = (
            QCoreApplication.translate("CreatorBridge", "Copying files…")
            if total
            else QCoreApplication.translate("CreatorBridge", "Saving new destinations…")
        )
        self.bridge.transferProgressChanged.emit()

    def update_integrity_pause(self, *_):
        if self.bridge._closing or not self.integrity_busy:
            return
        active = self.transfer_busy or self.bridge.backend._downloads_model.has_active_transfers()
        previous = self.integrity_pause.is_set()
        self.integrity_pause.set() if active else self.integrity_pause.clear()
        if active != previous:
            self.bridge.integrityChanged.emit()

    def start_integrity(self, full):
        if (
            self.bridge._closing
            or self.integrity_busy
            or self.transfer_busy
            or not self.bridge.available
            or not self.bridge.transferSupported
        ):
            return
        self._integrity_stop.clear()
        self.integrity_busy = True
        self.integrity_done = self.integrity_total = self.integrity_issues = 0
        self.update_integrity_pause()
        self.integrity_message = (
            QCoreApplication.translate(
                "CreatorBridge", "Full verification: reading every file and comparing SHA-256 checksums…"
            )
            if full
            else QCoreApplication.translate(
                "CreatorBridge", "Quick check: checking file metadata and hashing only new or changed files…"
            )
        )
        self.bridge.integrityChanged.emit()
        self.integrity_task = self.bridge._spawn(self._verify_integrity(full))

    async def _verify_integrity(self, full=False):
        from src.database.integrity import verify_downloads

        last_report = 0

        def progress(done, total):
            nonlocal last_report
            total_changed = total != self.integrity_total
            self.integrity_done, self.integrity_total = done, total
            stamp = asyncio.get_running_loop().time()
            if total_changed or done == total or stamp - last_report >= 0.1:
                last_report = stamp
                self.bridge.integrityChanged.emit()

        try:
            result = await verify_downloads(
                self.bridge.repo,
                self.bridge.require_library().write_lock,
                self.tracker._save_lock,
                self._integrity_stop,
                full=full,
                pause=self.integrity_pause,
                progress=progress,
                changed=self.bridge.request_view,
            )
            if result is None:
                return
            self.integrity_issues = result["missing"] + result["changed"] + result["unreadable"]
            self.integrity_message = (
                QCoreApplication.translate(
                    "CreatorBridge",
                    "Checked files: %(checked)d. Missing: %(missing)d. Changed: %(changed)d. Unreadable: %(unreadable)d.",
                )
                % result
            )
            self.integrity_message = (
                (
                    QCoreApplication.translate("CreatorBridge", "Full verification: %s files hashed.")
                    % result["hashed"]
                    if full
                    else QCoreApplication.translate(
                        "CreatorBridge",
                        "Quick check. Unchanged since the last checksum check: %(unchanged)d. Hashed: %(hashed)d.",
                    )
                    % result
                )
                + " "
                + self.integrity_message
            )
            if result["baselines"]:
                self.integrity_message += (
                    " "
                    + QCoreApplication.translate(
                        "CreatorBridge",
                        "Saved %s first-time checksums. These establish a baseline; they cannot detect earlier corruption.",
                    )
                    % result["baselines"]
                )
            if result["skipped"]:
                self.integrity_message += (
                    " "
                    + QCoreApplication.translate(
                        "CreatorBridge",
                        "Skipped %s files that changed during the check; check again when transfers and moves have finished.",
                    )
                    % result["skipped"]
                )
            notifications = getattr(self.bridge.backend, "notifications", None)
            if notifications is not None and self.integrity_issues:
                notifications.publish(
                    self.integrity_message,
                    QCoreApplication.translate("CreatorBridge", "Download integrity"),
                    "warning",
                    key="download-integrity",
                )
            if self.tracker.enabled:
                await self.tracker.refresh_cache()
        except Exception as exc:
            self.integrity_message = QCoreApplication.translate(
                "CreatorBridge", "Could not complete the integrity check: %s"
            ) % redact_log_text(exc, hide_urls=True)
        finally:
            self.integrity_busy = False
            self.integrity_pause.clear()
            self.bridge.integrityChanged.emit()
            self.bridge.request_view()

    def _transfer(self, operation):
        if self.bridge._closing or self.transfer_busy:
            return
        # A new request supersedes the last preview, even if preflight fails.
        self._pending_transfer = None
        self._preview_cancelled = False
        self.transfer_busy = True
        self.update_integrity_pause()
        self.bridge._message = ""
        self.transfer_progress = -1.0
        self.transfer_stage = QCoreApplication.translate("CreatorBridge", "Preparing storage operation…")
        self.bridge.transferProgressChanged.emit()
        self.bridge.changed.emit()

        async def run():
            try:
                if not self.bridge.transferSupported:
                    raise ValueError(
                        QCoreApplication.translate(
                            "CreatorBridge",
                            "Library migration and file relocation currently require desktop filesystem access.",
                        )
                    )
                library = await self.bridge.ensure_ready()
                async with self.bridge.dispatcher.lock:
                    if (
                        self.bridge._saving
                        or self.bridge.dispatcher.workers
                        or any(not t.done() for t in library.scan_tasks.values())
                        or any(not t.done() for t in self.bridge.backend._download_tasks.values())
                    ):
                        raise ValueError(
                            QCoreApplication.translate(
                                "CreatorBridge", "Stop scans and pause downloads before managing library storage."
                            )
                        )
                    await self.bridge.dispatcher.state.flush()
                    writes = [t for t in self.tracker._tasks if not t.done()]
                    if writes:
                        await asyncio.gather(*writes)
                    async with library.write_lock, self.tracker._save_lock:
                        await operation()
            except Exception as exc:
                self.bridge._message = redact_log_text(exc, hide_urls=True) or QCoreApplication.translate(
                    "CreatorBridge", "Could not complete the storage operation."
                )
                self.transfer_progress = 0.0
                self.transfer_stage = QCoreApplication.translate("CreatorBridge", "Storage operation stopped")
                self.bridge.transferProgressChanged.emit()
                self.bridge.transferFinished.emit(self.bridge._message)
            finally:
                self.transfer_busy = False
                self.update_integrity_pause()
                self.bridge.request_refresh()
                self.bridge.changed.emit()

        self.bridge._spawn(run())

    def exportLibrary(self, destination):
        async def export():
            from src.database.transfer import export_library

            count = await export_library(self.bridge.repo, self.tracker.data_path, destination)
            self.transfer_progress = 1.0
            self.transfer_stage = QCoreApplication.translate("CreatorBridge", "Storage operation complete")
            self.bridge.transferProgressChanged.emit()
            self.bridge.transferFinished.emit(
                QCoreApplication.translate(
                    "CreatorBridge", "Exported %s library records. Video files are not included."
                )
                % count
            )

        self._transfer(export)

    def previewImport(self, filename):
        async def preview():
            from src.database.transfer import read_library, replacement_state

            self._require_empty_queue()
            tables = await run_worker(read_library, filename)
            state = await replacement_state(self.bridge.repo)
            if self._preview_cancelled:
                return
            self._pending_transfer = ImportPreview(tables, state)
            self.bridge.transferPreview.emit(
                "import",
                {
                    "subscriptions": len(tables[SUBSCRIPTIONS]),
                    "videos": len(tables[VIDEOS]),
                    "incomingHistory": len(tables[VIDEO_COLLECTION]),
                    "existing": state[SUBSCRIPTIONS][0],
                    "existingVideos": state[VIDEOS][0],
                    "history": state[VIDEO_COLLECTION][0],
                    "existingRecords": sum(count for count, _ in state.values()),
                },
            )

        self._transfer(preview)

    def previewRelocation(self, old_folder, new_folder, mode):
        async def preview():
            from src.database.relocate import plan_relocation

            plan = await plan_relocation(self.bridge.repo, old_folder, new_folder, mode)
            if self._preview_cancelled:
                return
            output = _mapped_output(plan)
            self._pending_transfer = MovePreview(old_folder, new_folder, mode, plan, output)
            self.bridge.transferPreview.emit(
                "relocate",
                {"videos": plan["videos"], "folders": plan["folders"], "missing": len(plan["missing"]),
                 "mode": mode, "old": plan["old"], "new": plan["new"], "changesDefault": output is not None},
            )

        self._transfer(preview)

    def _require_empty_queue(self):
        if self.bridge.backend._downloads_model.rowCount():
            raise ValueError(
                QCoreApplication.translate(
                    "CreatorBridge", "Clear the Downloads queue before importing a library. Saved completed files are kept."
                )
            )

    def confirmTransfer(self, mode):
        if self.bridge._closing or self.transfer_busy:
            return
        pending = self._pending_transfer

        async def apply():
            from src.database.transfer import import_library, native_backup

            if (pending is None or (isinstance(pending, ImportPreview) and mode not in {"merge", "replace"})
                    or (isinstance(pending, MovePreview) and mode != "")):
                raise ValueError(QCoreApplication.translate("CreatorBridge", "Preview the operation first."))

            # A committed operation must never be reported as a failed write
            # just because the UI, download state or history cache failed to reload.
            refresh_failed = False

            async def reload(callback):
                nonlocal refresh_failed
                try:
                    await callback()
                except Exception as error:
                    logger.warning("Library reload after storage change failed (%s)", type(error).__name__)
                    refresh_failed = True

            async def paths_updated():
                await reload(self.bridge._refresh)

            if isinstance(pending, ImportPreview):
                self._require_empty_queue()
                backup = await native_backup(self.bridge.repo, self.tracker.data_path)
                await import_library(self.bridge.repo, pending.tables, mode, expected_state=pending.state)
                await reload(self.bridge.dispatcher.state.restore)
                await reload(self.bridge._refresh)
                message = QCoreApplication.translate(
                    "CreatorBridge",
                    "Library imported. Imported subscriptions have startup scans and automatic downloads turned off. Use Locate moved files to update paths on this device.",
                )
            else:
                from src.database.relocate import apply_relocation, plan_relocation

                plan = await plan_relocation(self.bridge.repo, pending.old_folder, pending.new_folder, pending.mode)
                if plan != pending.plan or _mapped_output(plan) != pending.output:
                    raise ValueError(
                        QCoreApplication.translate(
                            "CreatorBridge",
                            "Files or destinations changed since the preview. Review the locations again.",
                        )
                    )
                backup = await native_backup(self.bridge.repo, self.tracker.data_path)
                retained = await apply_relocation(
                    self.bridge.repo, plan, progress=self._relocation_progress, paths_updated=paths_updated
                )
                if pending.output is not None and _mapped_output(plan) == pending.output:
                    app_settings.output_path = str(pending.output)
                message = (
                    QCoreApplication.translate(
                        "CreatorBridge",
                        "Updated completed video records: %(videos)d. Updated subscription destinations: %(folders)d.",
                    )
                    % plan
                )
                if plan["missing"]:
                    message += " " + QCoreApplication.translate(
                        "CreatorBridge",
                        "%s missing files were marked for retry. Choose Download all videos to fetch them into the new destination.",
                    ) % len(plan["missing"])
                if retained:
                    message += " " + QCoreApplication.translate(
                        "CreatorBridge", "Some originals could not be removed; the new copies and paths are saved."
                    )
            if self.tracker.enabled:
                await reload(self.tracker.refresh_cache_locked)
            if refresh_failed:
                message += " " + QCoreApplication.translate(
                    "CreatorBridge", "Changes were saved. Restart the app to reload the library before making further changes."
                )
            self.bridge._message = (
                message
                + " "
                + QCoreApplication.translate(
                    "CreatorBridge", "A safety backup was saved in the PocketBase backups folder: %s"
                )
                % backup.name
            )
            self.transfer_progress = 1.0
            self.transfer_stage = QCoreApplication.translate("CreatorBridge", "Storage operation complete")
            self.bridge.transferProgressChanged.emit()
            self.bridge.transferFinished.emit(self.bridge._message)

        self._transfer(apply)

    def cancelTransfer(self):
        self._preview_cancelled = True
        self._pending_transfer = None
