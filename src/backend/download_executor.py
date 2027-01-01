"""One download attempt, from admission through final output and recovery cleanup."""

from __future__ import annotations

import asyncio
import traceback
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from base_api.modules.errors import DownloadCancelled
from eporner_api.modules.errors import SignInRequired as EPornerSignInRequired
from PySide6.QtCore import QCoreApplication

from src.backend import clients
from src.backend.preparation import allowed_download_quality, optional_metadata, update_metadata
from src.shared.access import FREE_COLLECTION_PREVIEW, bulk_video_requires_premium
from src.shared.download_options import video_file_path
from src.shared.download_progress import progress_percentage
from src.shared.download_recovery import (
    check_destination,
    clear_transfer_files,
    partial_marker,
    prepare_public_checkpoint,
    public_checkpoint_marker,
    remember_partial,
)
from src.shared.download_transfer import (
    completed_download,
    may_save_transport_stream,
    nonempty_file,
    original_output,
    successful_report,
    transfer_media,
)
from src.shared.file_io import run_worker
from src.shared.library_export import ExportOptions
from src.shared.media import VideoObject, quality_requires_premium, select_allowed_quality
from src.shared.media_qualities import provider_quality
from src.shared.media_routing import checkpoint_scope
from src.shared.metadata import write_tags
from src.shared.output_targets import finish_unremuxed, record_video, source_key
from src.shared.provider_routing import media_provider
from src.shared.public_media import (
    PublicMediaUnavailableError,
    RestrictedMediaError,
    account_media,
    guest_account_url,
    rejected_public_media,
    require_public_media,
)
from src.shared.version import __version__

if TYPE_CHECKING:
    from src.backend.application import Backend
    from src.backend.config import SettingsManager


class OutputFolderError(OSError):
    """A completed private file could not be copied to the configured folder."""


@dataclass
class DownloadExecutor:
    backend: Backend
    settings: SettingsManager
    state_path: Path
    segment_dir: Path
    mobile: bool
    can_remux: bool
    report_error: Callable

    async def run(self, job_id, video: VideoObject, stop_event, cleanup_on_stop, *, resuming):
        backend = self.backend
        try:
            async with AsyncExitStack() as slots:
                await slots.enter_async_context(backend._download_semaphore)
                if not backend.has_premium_access():
                    # Also guard queued tasks using an older semaphore after a license change.
                    if not hasattr(backend, "_free_download_semaphore"):
                        backend._free_download_semaphore = asyncio.Semaphore(1)
                    await slots.enter_async_context(backend._free_download_semaphore)
                if stop_event.is_set():
                    self._publish_status(job_id, video, "cancelled")
                    return

                if bulk_video_requires_premium(video) and not backend.has_premium_access():
                    self._publish_status(job_id, video, "cancelled")
                    backend.notifications.publish(
                        QCoreApplication.translate("Backend", "This public-collection download requires an active premium license. The free preview includes the first %s videos.")
                        % FREE_COLLECTION_PREVIEW,
                        QCoreApplication.translate("Backend", "Bulk downloading"), "info", key="bulk-preview")
                    return

                from_account = await self._prepare(job_id, video, resuming)
                if self.settings.processing_delay:
                    await asyncio.sleep(int(self.settings.processing_delay))
                if stop_event.is_set():
                    self._publish_status(job_id, video, "cancelled")
                    return

                targets = backend.download_manager.output_targets
                slots.push_async_callback(run_worker, targets.release, job_id)
                options = (ExportOptions.from_settings(self.settings)
                           if not self.mobile and backend.has_premium_access() else ExportOptions())
                blocked = backend._downloads_model.blocked_output_paths(job_id)
                output_path, owner, reusable = await run_worker(
                    self._destination, targets, job_id, video, resuming, options, blocked,
                )
                video.output_path = output_path
                if stop_event.is_set():
                    self._publish_status(job_id, video, "cancelled")
                    return
                if reusable and self.settings.skip_existing_files:
                    await self._reuse_existing(job_id, video, output_path, stop_event)
                    return

                if quality_requires_premium(video.selected_quality or "best") and not backend.has_premium_access():
                    # Access may have changed during the processing delay or a file check.
                    self._publish_status(job_id, video, "cancelled")
                    return
                backend._downloads_model.set_status(job_id, "downloading")
                if live := getattr(backend, "live_status", None):
                    slots.enter_context(live.download())
                quality, checkpoint_key = await self._resolve_media(video, output_path, from_account)
                if stop_event.is_set():
                    self._publish_status(job_id, video, "cancelled")
                    return
                enrichment = await slots.enter_async_context(optional_metadata(video, self.settings, backend.logger))
                result = await self._transfer(job_id, video, output_path, stop_event, cleanup_on_stop, quality, checkpoint_key)
                report_status = getattr(result, "status", None)
                video.missing_segments = getattr(result, "missing", None)
                if report_status == "cancelled" or (stop_event.is_set() and not successful_report(result)):
                    self._publish_status(job_id, video, "cancelled")
                    return
                if not successful_report(result):
                    raise RuntimeError(
                        f"Downloader returned failure status: {report_status or 'false result'}; "
                        f"missing segments: {video.missing_segments}"
                    )
                backend._downloads_model.set_status(job_id, "finishing")
                if enrichment is not None:
                    await enrichment
                public_checkpoint_marker(self.state_path).unlink(missing_ok=True)
                partial_marker(self.state_path).unlink(missing_ok=True)
                if not self.mobile and may_save_transport_stream(video.source_video, self.can_remux):
                    output_path = await run_worker(finish_unremuxed, output_path)
                    video.output_path = output_path
                await self._finish(job_id, video, output_path, result, stop_event, options)
                await run_worker(record_video, output_path, owner)
                backend._record_result(job_id, output_path)
                backend._downloads_model.update_progress(job_id, 100)
                self._publish_status(job_id, video, "completed")
                backend.notifications.download_completed()
                backend._downloads_model.remove_video(job_id)
                backend.download_manager.remove_video(job_id)
        except DownloadCancelled:
            self._publish_status(job_id, video, "cancelled")
        except asyncio.CancelledError:
            self._publish_status(job_id, video, "cancelled")
            raise
        except Exception as error:
            if stop_event.is_set():
                self._publish_status(job_id, video, "cancelled")
                return
            await self._failed(job_id, video, stop_event, error)

    def _publish_status(self, job_id: str, video: VideoObject, status: str) -> None:
        """Finish the attempt even if its queue row has already been detached."""
        video.status = status
        if self.backend._downloads_model.get_video(job_id) is video:
            self.backend._downloads_model.set_status(job_id, status)
        if self.backend.download_manager.get_video(job_id) is video:
            self.backend.download_manager.video_updated.emit(video)

    async def _prepare(self, job_id, video, resuming):
        backend = self.backend
        if video.provider_restricted:
            raise RestrictedMediaError()
        from_account = video.is_from_account or account_media(video.source_video)
        if from_account:
            video.url = guest_account_url(video.url)
        pending = bool(video.pending_template)
        if preparation := getattr(backend, "_preparation", None):
            await preparation.ensure(job_id, video)
        if not pending and (resuming or from_account or video.source_video is None):
            # Restored rows contain local metadata only. Resolve a fresh
            # native video/session when the user explicitly resumes.
            source = await clients.get_video(video.url)
            fresh = await clients.load_video_attributes(source)
            fresh.source_video = source
            fresh.selected_quality = video.selected_quality
            quality = allowed_download_quality(fresh, backend.has_premium_access())
            if not quality:
                if from_account and not fresh.qualities:
                    if not backend.has_premium_access():
                        raise PublicMediaUnavailableError()
                    quality = "best"
                else:
                    raise ValueError("The restored video no longer offers a permitted quality")
            update_metadata(video, fresh, source)
            video.selected_quality = quality
            backend._downloads_model.refresh_metadata(job_id)
            backend._downloads_model.set_video_quality(job_id, quality, explicit=False)

        else:
            # Entitlements and available qualities can change while queued.
            quality = allowed_download_quality(video, backend.has_premium_access())
            if not quality or video.source_video is None:
                raise PublicMediaUnavailableError()
            if quality != video.selected_quality:
                video.selected_quality = quality
                backend._downloads_model.set_video_quality(job_id, quality, explicit=False)
        return from_account

    def _destination(self, targets, job_id, video, resuming, options, blocked):
        original = Path(video.output_path or video.title)
        original = video_file_path(original, video.source_video, bounded=False)
        fixed = resuming or self.state_path.exists() or partial_marker(self.state_path).exists()

        def has_state(path: Path) -> bool:
            return fixed or Path(f"{path}.raw-state.json").exists()

        path = targets.reserve_video(original, video, options, has_state, job=job_id, blocked=blocked,
                                     unremuxed=not self.mobile and may_save_transport_stream(video.source_video, self.can_remux),
                                     skip_existing=self.settings.skip_existing_files)
        path.parent.mkdir(parents=True, exist_ok=True)
        check_destination(path, self.state_path, video.url)
        reusable = not has_state(path) and nonempty_file(path)
        return path, source_key(video.url), reusable

    async def _reuse_existing(self, job_id, video, output_path, stop_event):
        backend = self.backend
        database = getattr(backend, "database_bridge", None)
        if not self.mobile and database is not None:
            verified = await database.tracker.verify_existing(video.url, output_path, stop_event)
            if verified:
                video.sha256, video.file_fingerprint = verified
        if self.mobile:
            await backend._save_to_output_folder(output_path, video.export_destination, stop_event=stop_event)
        backend._downloads_model.update_progress(job_id, 100)
        backend._record_result(job_id, output_path, skipped=True)
        self._publish_status(job_id, video, "completed")
        backend.notifications.publish(QCoreApplication.translate("Backend", "An existing file was kept in your output folder."),
                                   QCoreApplication.translate("Backend", "Download skipped"), "info", key="download-skipped")
        backend._downloads_model.remove_video(job_id)
        backend.download_manager.remove_video(job_id)

    async def _transfer(self, job_id, video, output_path, stop_event, cleanup_on_stop, quality, checkpoint_key):
        backend = self.backend
        event_loop = asyncio.get_running_loop()
        last_report = None
        active = True

        def apply_progress(phase, percentage):
            if not active or stop_event.is_set():
                return
            current = backend._downloads_model.get_status(job_id)
            if current == "downloading" and phase == "remuxing":
                backend._downloads_model.update_progress(job_id, 0)
                backend._downloads_model.set_status(job_id, phase)
            elif current != phase:
                return
            backend._downloads_model.update_progress(job_id, percentage)

        def report(phase, position, total):
            nonlocal last_report
            if not active:
                return
            # Only the final, successfully saved file earns 100%.
            # Send the first positive fraction immediately, then keep
            # the existing one-update-per-whole-percent repaint budget.
            if phase == "downloading" and total and 0 < position * 100 < total:
                if last_report and last_report[0] == phase and 0 < last_report[1] < 1:
                    return
                percentage = position * 100 / total
            else:
                percentage = progress_percentage(position, total, allow_complete=False) or 0
            if (phase, percentage) != last_report:
                last_report = phase, percentage
                event_loop.call_soon_threadsafe(apply_progress, phase, percentage)

        def update_progress(position: int, total: int) -> None:
            report("downloading", position, total)

        def remux_progress(position, total):
            report("remuxing", position, total)

        original = await run_worker(original_output, output_path, self.state_path, video.url)
        if stop_event.is_set():
            raise DownloadCancelled("Download stopped")
        partial = True
        try:
            result = await self._download_media(
                video, output_path, stop_event, cleanup_on_stop, quality, checkpoint_key, update_progress, remux_progress,
            )
            # A stop can race the last queued progress callback. The provider has
            # already finished writing by then. Never clean up during finalization.
            partial = not completed_download(result, output_path, original=original)
            if partial and successful_report(result):
                if original is not None:
                    raise RuntimeError("The downloader did not finish replacing the existing file. Retry the download.")
                raise RuntimeError("The downloader reported completion but the output file was not created. Retry the download.")
            if last_report:
                await asyncio.sleep(0)
            return result
        finally:
            active = False
            if partial:
                try:
                    if original is None:
                        await run_worker(remember_partial, output_path, self.state_path, video.url)
                    if cleanup_on_stop and stop_event.is_set() and not getattr(stop_event, "route_change", False):
                        cleared = await run_worker(self._cleanup_partial_files, output_path, video.url)
                        if cleared and backend._downloads_model.get_video(job_id) is video:
                            backend._downloads_model.update_progress(job_id, 0)
                except OSError:
                    backend.logger.warning("Could not save or clean up partial download", exc_info=True)

    async def _resolve_media(self, video, output_path, from_account):
        """Validate public access and resume identity before starting optional metadata requests."""
        backend = self.backend
        quality = video.selected_quality or "best"
        source_video = video.source_video
        if source_video is None:
            raise PublicMediaUnavailableError()
        require_public_media(source_video)
        if isinstance(source_video, clients.pt_Image):
            available = await clients.get_available_qualities(source_video)
            if not select_allowed_quality(quality, available, backend.has_premium_access()):
                raise ValueError(QCoreApplication.translate("Backend", "PornTrex only offers the original image. This resolution requires Premium."))
        quality = await provider_quality(source_video, quality)
        check_destination(output_path, self.state_path, video.url)
        checkpoint_key = await run_worker(
            prepare_public_checkpoint, output_path, self.state_path, self.segment_dir,
            video.url, str(quality), checkpoint_scope(self.settings))
        return quality, "" if from_account else checkpoint_key

    async def _download_media(self, video, output_path, stop_event, cleanup_on_stop, quality, checkpoint_key,
                              update_progress, remux_progress):
        source = video.source_video
        video.is_hls = getattr(source, "is_hls", True) is not False
        account = None
        if (media_provider(source) == "eporner" and self.backend.has_premium_access()
                and self.backend._connection("eporner")["phase"] == "connected"):
            account = clients.account_client("eporner").account
        return await transfer_media(
            source, output_path, quality, checkpoint_key, stop_event,
            state_path=self.state_path, segment_dir=self.segment_dir,
            workers=getattr(self.settings, "download_workers", 1), timeout=getattr(self.settings, "timeout", 30),
            retries=getattr(self.settings, "retries", 1), remux=self.can_remux,
            metadata=video if self.settings.write_metadata else None, progress=lambda unit: update_progress,
            remux_progress=remux_progress, cleanup_on_stop=cleanup_on_stop, eporner_account=account,
            on_raw=lambda: setattr(video, "is_hls", False),
        )

    async def _finish(self, job_id, video, output_path, result, stop_event, options):
        backend = self.backend
        metadata_written = bool(getattr(result, "metadata_written", False))
        if self.mobile:
            if self.settings.write_metadata and self.can_remux and not metadata_written and output_path.exists():
                try:
                    await asyncio.to_thread(write_tags, str(output_path), video)
                except Exception:
                    backend.logger.exception("Could not write metadata for download %s", job_id)
        else:
            from src.backend.library_controller import record_export
            from src.shared.library_export import finalize_video

            finalized = await finalize_video(output_path, video, self.settings, premium=backend.has_premium_access(),
                                             metadata_written=metadata_written, write_embedded=self.can_remux,
                                             options=options)
            retryable = False
            if (options.mode != "off" and self.settings.metadata_export != "off"
                    and video.library_metadata is not None):
                retryable = record_export(backend, output_path, video.library_metadata, options, finalized.export)
            if finalized.warnings:
                backend.notifications.publish("\n".join(finalized.warnings), QCoreApplication.translate("Backend", "Metadata export"), "warning",
                                           key="library-export", action="metadata" if retryable else "")
            database = getattr(backend, "database_bridge", None)
            creators = getattr(backend, "creator_bridge", None)
            if ((database is not None and database.tracker.enabled)
                    or (creators is not None and creators.owns_job(job_id))):
                from src.shared.file_integrity import file_digest
                # Hash the final bytes after metadata tagging, before
                # any consumer records successful completion.
                try:
                    video.sha256, video.file_fingerprint = await asyncio.to_thread(file_digest, output_path, stop_event)
                except InterruptedError:
                    if stop_event.is_set():
                        raise asyncio.CancelledError
                    raise
        if self.mobile:
            await backend._save_to_output_folder(output_path, video.export_destination, stop_event=stop_event)

    async def _failed(self, job_id, video, stop_event, error):
        backend = self.backend
        protection = getattr(stop_event, "protection", None)
        if (protection and protection.offline and self.settings.require_protected_connection
                and backend._downloads_model.get_status(job_id) not in {"remuxing", "finishing"}):
            backend._downloads_model.set_status(job_id, "waiting")
            return
        self._publish_status(job_id, video, "failed")
        if rejected_public_media(error):
            if isinstance(error, EPornerSignInRequired):
                message = QCoreApplication.translate("Backend", "Connect EPorner in Accounts for 1080p and higher, or select 720p or lower.")
            else:
                message = str(error) if isinstance(error, RestrictedMediaError) else str(PublicMediaUnavailableError())
            backend._downloads_model.set_error(job_id, "", message)
            backend.notifications.download_failed("", message)
            return
        backend.logger.exception("Download failed for %s", job_id)
        report_id = await self.report_error(
            error,
            operation="download video",
            location="Backend._download_video",
            context={
                "video_url": getattr(video, "url", None),
                "provider": type(getattr(video, "source_video", None)).__module__,
                "quality": getattr(video, "selected_quality", None),
                "job_id": job_id,
            },
            enabled=self.settings.enable_logging,
            include_traceback=self.settings.error_reporting_full_traceback,
            version=__version__,
        )
        from src.shared.error_reporting import redact_log_text
        details = redact_log_text("".join(traceback.format_exception(error)))
        details += f"\nVideo URL: {redact_log_text(getattr(video, 'url', ''))}\nError ID: {report_id}"
        backend._downloads_model.set_error(job_id, report_id, details)
        message = (QCoreApplication.translate("Backend", "Saving to your output folder failed. Choose the folder again in Settings, then retry. The original file remains in app storage.")
                   if isinstance(error, OutputFolderError) else redact_log_text(f"{type(error).__name__}: {error}"))
        from src.shared.pornhub_download import PornHubSourcesUnavailable
        if isinstance(error, PornHubSourcesUnavailable):
            message = QCoreApplication.translate("Backend", "None of the available PornHub streams worked. Please try again later.")
        backend.notifications.download_failed(report_id, message)

    def _cleanup_partial_files(self, output_path, url) -> bool:
        try:
            if clear_transfer_files(output_path, self.state_path, self.segment_dir, partial_url=url):
                return True
            self.backend.logger.warning("Retained unverified partial download")
        except OSError:
            self.backend.logger.warning("Could not remove download temporary files", exc_info=True)
        return False
