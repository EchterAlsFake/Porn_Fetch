"""Schedule one video at a time per creator using the existing download engine."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from src.backend import clients
from src.backend.config import IS_ANDROID, TEMP_DIRECTORY, app_settings
from src.backend.creator_download_state import CreatorDownloadState
from src.database.constants import VIDEO_COLLECTION
from src.database.creators import MEMBERSHIPS, SUBSCRIPTIONS, VIDEOS, quoted
from src.database.errors import PocketBaseError
from src.shared.creator_library import ACTIVE, CreatorLibrary
from src.shared.creator_urls import identity, stored_identity
from src.shared.download_options import filename_component, video_file_path
from src.shared.media import VideoObject, quality_requires_premium, select_allowed_quality
from src.shared.provider_routing import route_url

if TYPE_CHECKING:
    from src.backend.creator_bridge import CreatorBridge


class CreatorDispatcher:
    def __init__(self, bridge: CreatorBridge, library: CreatorLibrary):
        self.bridge = bridge
        self.backend = bridge.backend
        self.library = library
        self.repo = library.repo
        self.state = CreatorDownloadState(
            library, self.backend._downloads_model, bridge._spawn, bridge.request_view, bridge.report_error
        )
        self.workers: dict[str, asyncio.Task] = {}
        self._sources: set[str] = set()
        self.lock = asyncio.Lock()
        self._event = asyncio.Event()
        self._task: asyncio.Task | None = None

    def wake(self):
        if self.bridge._closing:
            return
        self._event.set()
        if self._task is None or self._task.done():
            self._task = self.bridge._spawn(self._dispatch())

    async def stop(self):
        tasks = [task for task in (self._task, *self.workers.values()) if task and not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _dispatch(self):
        delay = 0.25
        while not self.bridge._closing:
            await self._event.wait()
            self._event.clear()
            try:
                async with self.lock:
                    await self._fill_slots()
                delay = 0.25
            except (PocketBaseError, OSError) as exc:
                self.bridge.report_error(exc)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 5)
                self._event.set()

    async def _fill_slots(self):
        limit = max(1, int(app_settings.parallel_downloads)) if self.bridge.premium else 1
        capacity = limit * 2 - len(self.workers)
        if capacity <= 0 or self.bridge.transferBusy:
            return
        async for candidate in self.repo.pending_videos():
            if self.bridge.transferBusy or self.bridge._closing:
                return
            source, video_id = candidate["owner"], candidate["id"]
            if source in self._sources or video_id in self.workers:
                continue
            # The query may have raced a pause, ignore, or ownership change.
            # Serialize the final claim with all changes to download intent.
            async with self.library.write_lock:
                video = await self.repo.get(VIDEOS, video_id)
                if video["status"] != "pending" or video["owner"] != source:
                    continue
                await self.repo.put(VIDEOS, video_id, {"status": "preparing"})
            task = self.bridge._spawn(self._run_video(video))
            self.workers[video_id] = task
            self._sources.add(source)
            task.add_done_callback(lambda _, key=video_id, owner=source: self._worker_done(key, owner))
            capacity -= 1
            if capacity <= 0:
                return

    def _worker_done(self, video_id: str, source: str):
        self.workers.pop(video_id, None)
        self._sources.discard(source)
        self.wake()
        self.bridge.request_view()

    def stop_job(self, job):
        self.backend.stop_download(job)
        task = self.backend._download_tasks.get(job)
        if (task is None or task.done()) and self.backend._downloads_model.get_video(job) is not None:
            self.backend._downloads_model.set_status(job, "cancelled")

    async def pause(self, source_id: str):
        async with self.library.write_lock:
            updates = {}
            async for member in self.repo.all(
                MEMBERSHIPS, filter=f"subscription = {quoted(source_id)} && ignored = false", expand="video"
            ):
                video = member["expand"]["video"]
                if video["status"] in ACTIVE:
                    if video.get("job"):
                        self.stop_job(video["job"])
                    updates[video["id"]] = {"status": "paused"}
                    if len(updates) == 50:
                        await self.repo.update_videos(updates)
                        updates.clear()
            await self.repo.update_videos(updates)

    async def release_owner(self, source: str, video: dict):
        """Keep shared work reachable when the owning membership goes away."""
        if video["owner"] != source:
            return
        other = await self.repo.find(
            MEMBERSHIPS, f"video = {quoted(video['id'])} && subscription != {quoted(source)} && ignored = false"
        )
        data = {"owner": other["subscription"] if other else ""}
        if video["status"] in ACTIVE:
            if not other:
                if job := video.get("job"):
                    self.stop_job(job)
                data["status"] = "paused"
            elif video["status"] == "preparing":
                data["status"] = "pending"
        await self.repo.put(VIDEOS, video["id"], data)

    async def _download_index(self, record):
        try:
            return await self.library.download_index(record.get("owner", ""), record["id"])
        except PermissionError as error:
            if record.get("job"):
                self.stop_job(record["job"])
            await self.repo.put(VIDEOS, record["id"], {"status": "paused", "error": str(error)})
            return None

    async def _completed_history(self, record):
        history = await self.repo.find(VIDEO_COLLECTION, f'url = {quoted(record["url"])} && status = "completed"')

        async def file_present(row):
            return IS_ANDROID or bool(
                row.get("output_path") and await asyncio.to_thread(Path(row["output_path"]).is_file)
            )

        if history and await file_present(history):
            return history
        expected = stored_identity(record["provider"], record["url"], record["identity"])
        key = expected.split(":video:", 1)[-1]
        async for candidate in self.repo.all(
            VIDEO_COLLECTION, filter=f'video_id = {quoted(key)} && status = "completed"'
        ):
            try:
                provider = route_url(candidate["url"]).provider
                if (
                    provider == record["provider"]
                    and identity(provider, candidate["url"], candidate.get("video_id")) == expected
                    and await file_present(candidate)
                ):
                    return candidate
            except ValueError:
                continue
        return None

    def _existing_video(self, record):
        # Reuse an ordinary queue row instead of starting the same transfer twice.
        model = self.backend._downloads_model
        expected = stored_identity(record["provider"], record["url"], record["identity"])
        for key in model.job_ids():
            candidate = model.get_video(key)
            if candidate is None:
                continue
            try:
                provider = route_url(candidate.url).provider
                if identity(provider, candidate.url, candidate.video_id) == expected:
                    return candidate
            except ValueError:
                continue
        return None

    async def _prepare_video(self, record, job, download_index) -> VideoObject:
        snapshot = record.get("snapshot")
        if snapshot:
            return self.state.restore_video(snapshot)
        source = await self.repo.get(SUBSCRIPTIONS, record["owner"])
        if not source.get("folder"):
            raise ValueError(
                QCoreApplication.translate(
                    "CreatorBridge", "Choose a download destination in this subscription's settings."
                )
            )
        native = await clients.get_video(record["url"])
        video = await clients.load_video_attributes(native)
        preference = source.get("quality") or "best"
        offered = video.qualities
        if preference.isdecimal():
            offered = [q for q in offered if str(q).isdecimal() and int(q) <= int(preference)]
            preference = "best"
        quality = select_allowed_quality(preference, offered, self.backend.has_premium_access())
        if not quality:
            raise ValueError(
                QCoreApplication.translate(
                    "CreatorBridge",
                    "This video does not offer a stream at 720p or below for the free preview. Higher resolutions require Premium.",
                )
                if not self.bridge.premium
                else QCoreApplication.translate("CreatorBridge", "This video does not offer the requested quality.")
            )
        video.identifier = job
        video.source_video = native
        video.origin_iterator_url, video.origin_iterator_name = source["url"], source["name"]
        video.index = download_index
        video.selected_quality = quality
        stem = filename_component(video.title) + " [" + filename_component(record["id"]) + "]"
        filename = video_file_path(Path(stem), native).name
        if IS_ANDROID:
            video.output_path = Path(TEMP_DIRECTORY) / "creator-downloads" / filename
            video.export_destination = source["folder"]
        else:
            video.output_path = Path(source["folder"]) / filename
        return video

    async def _refresh_metadata(self, video, job):
        self.backend._downloads_model.set_status(job, "queued")
        native = await clients.get_video(video.url)
        fresh = await clients.load_video_attributes(native)
        selected = str(video.selected_quality)
        for field in (
            "title",
            "author",
            "length",
            "tags",
            "thumbnail_url",
            "video_id",
            "publish_date",
            "qualities",
            "library_metadata",
        ):
            setattr(video, field, getattr(fresh, field))
        video.source_video = native
        self.backend._downloads_model.refresh_metadata(job)
        if selected not in [str(q) for q in fresh.qualities]:
            raise ValueError(
                QCoreApplication.translate(
                    "CreatorBridge",
                    "The saved quality is no longer available. Choose another quality in Downloads; existing progress was kept.",
                )
            )
        self.backend._downloads_model.set_video_quality(job, selected, explicit=False)

    async def _start_transfer(self, record, job):
        async with self.library.write_lock:
            current = await self.repo.get(VIDEOS, record["id"])
            if self.bridge._closing or current["status"] not in ACTIVE or current["owner"] != record["owner"]:
                return
            previous_task = self.backend._download_tasks.get(job)
            if previous_task is None or previous_task.done():
                self.backend._downloads_model.set_status(job, "cancelled")
            self.backend.download_video(job)
        task = self.backend._download_tasks.get(job)
        if task is None:
            raise ValueError(
                QCoreApplication.translate(
                    "CreatorBridge", "The download could not be started. Check the selected quality and destination."
                )
            )
        await asyncio.shield(task)

    async def _run_video(self, record):
        job = record.get("job") or uuid.uuid4().hex
        created = False
        self.state.errors.pop(job, None)
        try:
            download_index = await self._download_index(record)
            if download_index is None:
                return
            snapshot = record.get("snapshot")
            if snapshot and not self.bridge.premium and quality_requires_premium(snapshot.get("selected_quality", "")):
                await self.repo.put(
                    VIDEOS,
                    record["id"],
                    {
                        "status": "paused",
                        "error": "Saved progress uses a Premium quality. Activate Premium to resume it; the free preview supports up to 720p.",
                    },
                )
                return
            video = self._existing_video(record)
            if video is not None:
                job = str(video.identifier)
            self.state.jobs[job] = record["id"]
            await self.repo.put(VIDEOS, record["id"], {"job": job})
            if video is None:
                history = await self._completed_history(record)
                if history:
                    await self.repo.put(
                        VIDEOS,
                        record["id"],
                        {
                            "status": "completed",
                            "progress": 100,
                            "output_path": history.get("output_path", ""),
                            "sha256": history.get("sha256", ""),
                            "file_fingerprint": history.get("file_fingerprint"),
                            "integrity": history.get("integrity", ""),
                            "integrity_checked": history.get("integrity_checked", ""),
                            "job": "",
                            "snapshot": None,
                        },
                    )
                    self.state.jobs.pop(job, None)
                    return
                video = await self._prepare_video(record, job, download_index)
                video.status = "cancelled"
                if not await self.state.prepare(record, video):
                    return
                self.backend.download_manager.add_video(video)
                created = True
                self.backend._downloads_model.set_status(job, "queued")
            download_index = await self._download_index(dict(record, job=job))
            if download_index is None:
                return
            video.index = download_index
            previous_task = self.backend._download_tasks.get(job)
            if video.source_video is None or (
                record.get("snapshot") and (previous_task is None or previous_task.done())
            ):
                await self._refresh_metadata(video, job)
            if self.backend._downloads_model.get_status(job) == "completed":
                await self.repo.put(VIDEOS, record["id"], {"status": "completed", "progress": 100})
                return
            await self._start_transfer(record, job)
            # A failed persistence attempt must not turn a successful download
            # into a failed transfer. The state writer retains the final snapshot.
            try:
                await self.state.flush()
            except (PocketBaseError, OSError) as error:
                self.bridge.report_error(error)
            if created and self.backend._downloads_model.get_status(job) == "completed":
                self.backend.remove_video(job)
        except asyncio.CancelledError:
            async with self.library.write_lock:
                current = await self.repo.get(VIDEOS, record["id"])
                if current["status"] in ACTIVE and current["owner"] == record["owner"]:
                    await self.repo.put(VIDEOS, record["id"], {"status": "paused"})
            raise
        except Exception as exc:
            async with self.library.write_lock:
                current = await self.repo.get(VIDEOS, record["id"])
                if current["status"] in ACTIVE and current["owner"] == record["owner"]:
                    self.state.errors[job] = str(exc)
                    if self.backend._downloads_model.get_video(job) is not None:
                        self.backend._downloads_model.set_error(job, "", str(exc))
                        self.backend._downloads_model.set_status(job, "failed")
                    await self.repo.put(VIDEOS, record["id"], {"status": "failed", "error": str(exc)})
