"""Coalesce Qt download events into durable creator snapshots."""

from __future__ import annotations

import asyncio
from datetime import datetime
from itertools import batched
from pathlib import Path

from src.database.creators import VIDEOS, quoted
from src.database.errors import PocketBaseError
from src.shared.creator_library import CreatorLibrary
from src.shared.download_recovery import queue_record
from src.shared.media import VideoObject


class CreatorDownloadState:
    def __init__(self, library: CreatorLibrary, model, spawn, refresh, report_error):
        self.library = library
        self.repo = library.repo
        self.model = model
        self.spawn = spawn
        self.refresh = refresh
        self.report_error = report_error
        self.jobs: dict[str, str] = {}
        self.errors: dict[str, str] = {}
        self._snapshots: dict[str, dict] = {}
        self._dirty: set[str] = set()
        self._writer: asyncio.Task | None = None
        self._closing = asyncio.Event()

    async def restore(self):
        self.jobs = {
            r["job"]: r["id"] async for r in self.repo.all(VIDEOS, filter='job != "" && status != "completed"')
        }
        self._snapshots.clear()
        self.errors.clear()
        self._dirty.clear()

    def changed(self, job: str):
        if job not in self.jobs:
            return
        # The engine removes successful rows synchronously. Other updates
        # can wait for the next flush, even on very frequent progress signals.
        if self.model.get_status(job) == "completed":
            self._capture(job)
        self._dirty.add(job)
        if not self._closing.is_set() and (self._writer is None or self._writer.done()):
            self._writer = self.spawn(self._write_loop())

    def before_removal(self, _parent, first, last):
        if not self.jobs:
            return
        for row in range(first, last + 1):
            job = self.model.data(self.model.index(row, 0), self.model.JobIdRole)
            if job in self._dirty:
                self._capture(job)

    def _capture(self, job: str):
        if self._snapshots.get(job, {}).get("status") == "completed":
            return
        video = self.model.get_video(job)
        if video is None:
            return
        status = self.model.get_status(job) or video.status
        status = {
            "cancelled": "paused",
            "stopping": "paused",
            "remuxing": "downloading",
            "finishing": "downloading",
        }.get(status, status)
        progress = 100 if status == "completed" else self.model.job_progress(job)
        payload = {
            "status": status,
            "progress": progress,
            "title": video.title,
            "quality": str(video.selected_quality or ""),
            "snapshot": queue_record(video, progress),
            "output_path": str(video.output_path),
            "error": self.errors.get(job, "Download failed. Open Downloads for error details.")
            if status == "failed"
            else "",
        }
        if status == "completed" and video.sha256:
            payload.update(
                sha256=video.sha256,
                file_fingerprint=video.file_fingerprint,
                integrity="ok",
                integrity_checked=datetime.now().astimezone().isoformat(),
            )
        self._snapshots[job] = payload

    async def _write_loop(self):
        delay = 0.25
        while self._dirty:
            try:
                await asyncio.wait_for(self._closing.wait(), delay)
                return
            except TimeoutError:
                pass
            try:
                await self.flush()
                delay = 0.25
            except (PocketBaseError, OSError) as exc:
                self.report_error(exc)
                delay = min(delay * 2, 5)

    async def _write(self, updates: dict[str, dict]):
        # A checksum belongs to a path. Preserve it across retries at that
        # path, but never transfer the baseline to a new destination.
        ids = [key for key, data in updates.items() if "sha256" not in data]
        if ids:
            rows = await self.repo.page(VIDEOS, filter=" || ".join(f"id = {quoted(key)}" for key in ids))
            for row in rows["items"]:
                payload = updates[row["id"]]
                if row["output_path"] != payload["output_path"]:
                    updates[row["id"]] = dict(
                        payload, sha256="", file_fingerprint=None, integrity="", integrity_checked=""
                    )
        await self.repo.update_videos(updates)

    @staticmethod
    def restore_video(snapshot: dict) -> VideoObject:
        values = dict(snapshot)
        values.pop("progress", None)
        values["thumbnail_url"] = ""
        values["publish_date"] = datetime.fromisoformat(values["publish_date"]) if values.get("publish_date") else None
        values["output_path"] = Path(values["output_path"])
        return VideoObject(**values)

    async def prepare(self, record: dict, video: VideoObject) -> bool:
        # Metadata resolution may finish after a pause or ownership change.
        async with self.library.write_lock:
            current = await self.repo.get(VIDEOS, record["id"])
            if current["status"] != "preparing" or current["owner"] != record["owner"]:
                return False
            payload = {
                "title": video.title,
                "quality": str(video.selected_quality),
                "output_path": str(video.output_path),
                "snapshot": queue_record(video),
            }
            if current["output_path"] != payload["output_path"]:
                payload.update(sha256="", file_fingerprint=None, integrity="", integrity_checked="")
            await self.repo.put(VIDEOS, record["id"], payload)
            return True

    async def flush(self):
        """Clear only committed jobs. New events during a write stay dirty."""
        async with self.library.write_lock:
            for batch in batched(tuple(self._dirty), 50):
                updates = {}
                for job in batch:
                    if job in self.jobs:
                        self._capture(job)
                        if job in self._snapshots:
                            updates[self.jobs[job]] = self._snapshots[job]
                self._dirty.difference_update(batch)
                try:
                    await self._write(updates)
                except Exception, asyncio.CancelledError:
                    self._dirty.update(batch)
                    raise
                for job in batch:
                    payload = updates.get(self.jobs.get(job, ""))
                    if payload and payload["status"] == "completed":
                        self.jobs.pop(job, None)
                        self.errors.pop(job, None)
                        self._dirty.discard(job)
                    if job not in self._dirty:
                        self._snapshots.pop(job, None)
                if updates:
                    self.refresh()

    def stop_writer(self):
        """Wake a sleeping writer. The bridge drains tasks before its final flush."""
        self._closing.set()
