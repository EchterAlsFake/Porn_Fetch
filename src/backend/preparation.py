"""Resolve a public queue row once, on explicit interest or download."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QCoreApplication

from src.backend import clients
from src.backend.config import app_settings
from src.shared.access import bulk_video_requires_premium
from src.shared.download_options import is_image, title_template, video_file_path, video_output_path
from src.shared.media import VideoObject, select_allowed_quality
from src.shared.media_listing import listing_video
from src.shared.provider_routing import route_url
from src.shared.public_media import check_public_host, listed_value, require_public_media


def update_metadata(video, fresh, source):
    """Preserve the row's identity, selection, queue state and destination."""
    for field in ("title", "author", "length", "tags", "thumbnail_url", "video_id",
                  "publish_date", "qualities", "library_metadata"):
        setattr(video, field, getattr(fresh, field))
    video.source_video = source


def allowed_download_quality(video, premium):
    from src.shared.media_qualities import permitted_quality

    return permitted_quality(video.source_video, video.selected_quality or "best", video.qualities, premium)


@asynccontextmanager
async def optional_metadata(video, settings, logger):
    """Fetch supplementary public fields alongside playback, within the transfer's lifetime."""
    source = video.source_video
    if (not isinstance(source, clients.ph_Video) or video.is_from_account
            or settings.strict_enforcement or "api" in source.loaded_sources
            or not (settings.write_metadata or settings.metadata_export != "off")):
        yield None
        return

    async def enrich():
        from src.shared.provider_metadata import collect_library_metadata
        try:
            async with asyncio.timeout(5):
                await source.load_sources("api")
            require_public_media(source)
            video.library_metadata = collect_library_metadata("pornhub", source, video)
            if source.tags:
                video.tags = list(source.tags)
        except Exception:
            # HTML already provides playback, access checks and basic metadata.
            logger.debug("Supplementary metadata unavailable for %s", video.identifier)

    task = asyncio.create_task(enrich(), name=f"download-metadata-{video.identifier}")
    try:
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


class VideoPreparation:
    def __init__(self, backend):
        self.backend = backend
        self.model = backend._downloads_model
        self.tasks = {}
        # A burst of selections must not compete with the whole download pool.
        self.limit = max(1, min(3, app_settings.videos_concurrency))
        self.slots = asyncio.Semaphore(self.limit)

    def cancel(self, job):
        task = self.tasks.pop(job, None)
        if task is not None:
            task.cancel()
            self.model.set_preparing(job, False)

    def cancel_all(self):
        for job in tuple(self.tasks):
            self.cancel(job)

    def deselect(self, job):
        video = self.model.get_video(job)
        if video and video.origin_iterator_url and job not in self.backend._download_tasks:
            self.cancel(job)

    async def single(self, url, template, directory):
        job = uuid4().hex
        video = VideoObject(
            url=url, title=QCoreApplication.translate("Backend", "Loading…"), author="", thumbnail_url="",
            length=None, tags=None, video_id="", publish_date=None, qualities=[],
            status="pending", identifier=job, index=1,
            pending_directory=str(directory), pending_template=template,
        )
        self.backend.download_manager.add_video(video)
        try:
            await self.ensure(job, video, direct=True)
            self.request(job)
        finally:
            # Failed or cancelled lookups must not leave a placeholder in history.
            if (video.pending_template and job not in self.backend._download_tasks
                    and self.model.get_video(job) is video):
                self.backend.remove_video(job)
                self.backend._prepared_items -= 1
                self.backend.preparationStatusChanged.emit()

    def request(self, job, *, quality_changed=False):
        video = self.model.get_video(job)
        if (video is None or video.provider_restricted or video.is_from_account
                or self.backend._is_shutting_down or job in self.backend._download_tasks
                or self.model.get_status(job) not in {"pending", "failed", "cancelled"}
                or (bulk_video_requires_premium(video) and not self.backend.has_premium_access())):
            return
        if quality_changed and not video.pending_template:
            self.cancel(job)
        if job not in self.tasks and (video.pending_template or self._can_warm(video)):
            self._start(job, video, preview=True)

    def _start(self, job, video, *, preview=False, direct=False):
        task = self.backend._spawn(self._run(job, video, preview, direct), name=f"prepare-video-{job}")
        self.tasks[job] = task
        task.add_done_callback(lambda completed: self._finished(job, completed))
        if video.pending_template:
            self.model.set_preparing(job, True)
        return task

    def _finished(self, job, task):
        if self.tasks.get(job) is task:
            self.tasks.pop(job)
            self.model.set_preparing(job, False)

    async def ensure(self, job, video, *, direct=False):
        task = self.tasks.get(job)
        if task is None and video.pending_template:
            task = self._start(job, video, direct=direct)
        if task is not None:
            error = await task
            if error is not None:
                raise error

    async def _run(self, job, video, preview, direct):
        try:
            async with self.slots:
                if direct and app_settings.processing_delay:
                    await asyncio.sleep(float(app_settings.processing_delay))
                if video.pending_template:
                    await self._resolve(job, video)
                    self.model.set_preparing(job, False)
                if preview and self._can_warm(video):
                    source = video.source_video
                    try:
                        if url := self._raw_url(video):
                            check_public_host(url)
                            await source.core.prepare_raw_download(url)
                        else:
                            await source.core.get_segments(source.m3u8_base_url, video.selected_quality)
                    except Exception:
                        # Speculative requests cannot invalidate a row. The
                        # transfer owns retries and provider fallback.
                        self.backend.logger.debug("Download preparation failed for %s", job)
        except Exception as error:
            if preview and job not in self.backend._download_tasks:
                self.backend.notifications.publish(
                    QCoreApplication.translate("Backend", "Could not load video details. Try again."),
                    QCoreApplication.translate("Backend", "Lookup failed"), "error", key="lookup-failed",
                    quiet=app_settings.supress_errors)
            return error
        return None

    @staticmethod
    def _raw_url(video):
        source = video.source_video
        if isinstance(source, (clients.ef_Video, clients.tf_Video)):
            urls = listed_value(source, "direct_download_urls") or {}
            return urls.get(int(video.selected_quality)) if str(video.selected_quality).isdigit() else None
        return None

    def _can_warm(self, video):
        source = video.source_video
        if not video.selected_quality or video.is_from_account or video.provider_restricted:
            return False
        allowed = select_allowed_quality(video.selected_quality, video.qualities, self.backend.has_premium_access())
        if allowed != video.selected_quality:
            return False
        return bool(self._raw_url(video)) or (
            isinstance(source, (clients.xn_Video, clients.xv_Video, clients.ph_Video, clients.xh_Video))
            and bool(listed_value(source, "m3u8_base_url"))
        )

    async def _resolve(self, job, video):
        # Date and duration may differ between the player and optional API.
        fields = title_template(video.pending_template).get_identifiers()
        source = await clients.get_video(video.url, playback_only=not {"length", "publish_date"}.intersection(fields))
        require_public_media(source)
        if self.model.get_video(job) is not video or self.tasks.get(job) is not asyncio.current_task():
            raise asyncio.CancelledError
        # The watch page often contains all the visible fields. Show those
        # before the master playlist or any provider-specific quality lookup.
        basic = listing_video(source, route_url(video.url).provider)
        if basic:
            video.title = basic.title
            video.author = basic.author or video.author
            video.length = basic.length if basic.length is not None else video.length
            self.model.refresh_metadata(job)
        fresh = await clients.load_video_attributes(source)
        require_public_media(source)
        if self.model.get_video(job) is not video or self.tasks.get(job) is not asyncio.current_task():
            raise asyncio.CancelledError
        path = video_output_path(fresh, video.index or 1, video.pending_template, Path(video.pending_directory))
        if is_image(source):
            path = video_file_path(path, source)
        preferred = str(app_settings.mappings_quality.get(app_settings.quality, "best"))
        quality = select_allowed_quality(preferred, fresh.qualities, self.backend.has_premium_access())
        update_metadata(video, fresh, source)
        video.url = fresh.url
        video.output_path = path
        video.pending_directory = video.pending_template = None
        video.selected_quality = quality or None
        self.model.refresh_metadata(job)
        if quality:
            self.model.set_video_quality(job, quality, explicit=False)
        self.backend.download_manager.video_updated.emit(video)
