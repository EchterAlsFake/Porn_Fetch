"""CLI download dispatch. Both frontends use the same provider and output checks."""
from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from typing import Any

from src.shared.download_options import is_image, is_porntrex_image, video_file_path
from src.shared.download_recovery import check_destination, prepare_public_checkpoint, remember_partial
from src.shared.download_transfer import RAW_VIDEO_MODULES as RAW_VIDEO_MODULES
from src.shared.download_transfer import (
    completed_download,
    may_save_transport_stream,
    nonempty_file,
    original_output,
    successful_report,
    transfer_media,
)
from src.shared.file_io import run_worker, wait_for_writer
from src.shared.library_export import ExportOptions
from src.shared.output_targets import (
    OutputTargets,
    check_owner,
    finish_unremuxed,
    record_video,
    video_destination,
    video_owner_keys,
)
from src.shared.provider_routing import media_provider

from .download_progress import DownloadProgress, ProgressCallback
from .download_progress import progress_percentage as progress_percentage
from .download_state import (
    DownloadController,
    DownloadOutcome,
    DownloadState,
    clear_resume_state,
    get_resume_paths,
    has_resume_state,
    track_failures,
)
from .download_state import PausedStore as PausedStore
from .download_state import valid_paused_job as valid_paused_job
from .gallery import download_gallery as download_gallery
from .output import check_paused
from .settings import CliSettings

logger = logging.getLogger(__name__)


async def _quality(video, requested, available, premium):
    from src.shared.media_qualities import available_qualities, permitted_quality, provider_quality

    provider = media_provider(video)
    if available is None or provider in {"redgifs", "youjizz", "porn", "bellesa"} or is_porntrex_image(video):
        available = await available_qualities(video, provider)
    selected = permitted_quality(video, requested, available, premium)
    if not selected:
        raise ValueError("This item has no verified rendition permitted by the current quality limit")
    return selected, await provider_quality(video, selected)


async def _protected_transfer(operation, settings, event):
    from base_api.modules.errors import DownloadCancelled
    from eporner_api.modules.errors import SignInRequired as EPornerSignInRequired

    from src.shared.public_media import PublicMediaUnavailableError, RestrictedMediaError, rejected_public_media
    from src.shared.route_guard import ProtectedTransfer

    protection = ProtectedTransfer(event)
    while not event.is_set():
        with protection.attempt():
            try:
                result = await operation()
            except DownloadCancelled:
                if not event.is_set():
                    raise
                return None
            except (RestrictedMediaError, EPornerSignInRequired):
                raise
            except Exception as error:
                if not settings.require_protected_connection or not protection.offline or event.is_set():
                    if rejected_public_media(error):
                        raise PublicMediaUnavailableError() from error
                    raise
            else:
                if (successful_report(result) or getattr(result, "status", None) == "cancelled"
                        or not settings.require_protected_connection or not protection.offline):
                    return result
        logger.warning("Download paused until the protected route is available")
        if not await protection.retry():
            break
    return None


async def download_video(
    video: Any,
    path: str | Path,
    quality: str | int,
    settings: CliSettings,
    *,
    has_premium: bool,
    stop_event: asyncio.Event | None = None,
    progress: ProgressCallback | None = None,
    available_qualities: list[str | int] | None = None,
    controller: DownloadController | None = None,
    metadata: Any = None,
    eporner_account: Any = None,
    destination_ready: bool = False,
) -> DownloadOutcome:
    """Dispatch a video and release recovery data only after validating the output."""
    from src.shared.public_media import require_public_media

    if controller is None:
        controller = DownloadController(target=path, url=getattr(video, "url", None))
        event = stop_event or controller.stop_event
    else:
        event = controller.stop_event
    with track_failures(controller):
        require_public_media(video)
        target = Path(path)
        if not destination_ready and is_image(video):
            target = video_file_path(target, video)
        if event.is_set():
            return _stopped(controller, target)
        return await _download(video, target, quality, settings, has_premium, event, DownloadProgress(progress),
                               available_qualities, controller, metadata, eporner_account, destination_ready)


def _stopped(controller, target):
    if not controller.is_paused:
        controller.set_state(DownloadState.CANCELLED)
    return DownloadOutcome(controller.state.value, target)


def _prepare_destination(controller, target, metadata, options, ready, unremuxed, skip_existing):
    root, url = controller.state_directory, controller.url or ""
    paused = controller.paused_store.load()
    owners = video_owner_keys(getattr(metadata, "url", None) or url)
    if not ready:
        def has_state(path: Path) -> bool:
            return check_paused(paused, url, path, "video") or has_resume_state(path, state_directory=root)

        target, fixed = video_destination(target, metadata, options, has_state)
        if unremuxed and target.suffix.lower() == ".mp4" and target.with_suffix(".ts").exists():
            target = OutputTargets().reserve(target, owner=owners[0], aliases=owners[1:], exact=True,
                                             unremuxed=True, reuse_stream=skip_existing and not fixed)
    check_paused(paused, url, target, "video")
    target.parent.mkdir(parents=True, exist_ok=True)
    state, segments = get_resume_paths(target, state_directory=root)
    check_destination(target, state, url)
    partial = has_resume_state(target, state_directory=root)
    if not partial:
        check_owner(target, *owners)
    return target, state, segments, owners[0], not partial and nonempty_file(target)


async def _download(video, target, quality, settings, premium, event, progress, available, controller,
                    metadata, eporner_account, destination_ready):
    from src.shared.ffmpeg import has_ffmpeg
    from src.shared.media_routing import checkpoint_scope
    from src.shared.public_media import require_public_media

    root = controller.state_directory
    store = controller.paused_store
    source = str(getattr(video, "url", None) or controller.url or "")
    controller.url = controller.url or source
    url = controller.url
    options = ExportOptions.from_settings(settings) if premium else ExportOptions()
    remux = has_ffmpeg()
    unremuxed = may_save_transport_stream(video, remux)
    target, state, segments, owner, reusable = await run_worker(
        _prepare_destination, controller, target, metadata, options, destination_ready, unremuxed, settings.skip_existing,
    )
    controller.target = target
    if event.is_set():
        return _stopped(controller, target)
    if settings.skip_existing and reusable:
        if settings.track_videos:
            from .tracker import ensure_cli_tracker

            tracker = await ensure_cli_tracker(settings)
            if tracker is not None:
                try:
                    await tracker.verify_existing(getattr(metadata, "url", None) or source, target, event)
                except InterruptedError:
                    if not event.is_set():
                        raise
            if event.is_set():
                return _stopped(controller, target)
        controller.set_state(DownloadState.COMPLETED)
        store.remove_job(url, target)
        progress.finish()
        return DownloadOutcome("completed", target, skipped=True)

    selected, configuration_quality = await _quality(video, quality, available, premium)
    require_public_media(video)
    if event.is_set():
        return _stopped(controller, target)
    check_destination(target, state, url)
    controller.quality = selected
    key = await run_worker(prepare_public_checkpoint, target, state, segments,
                           source, str(configuration_quality), checkpoint_scope(settings))
    if event.is_set():
        return _stopped(controller, target)
    original = await run_worker(original_output, target, state, url)
    if event.is_set():
        return _stopped(controller, target)
    controller.set_state(DownloadState.DOWNLOADING)

    async def transfer():
        return await transfer_media(
            video, target, configuration_quality, key, event, state_path=state, segment_dir=segments,
            workers=settings.download_workers, timeout=settings.timeout, retries=settings.request_attempts,
            remux=remux, metadata=metadata if settings.write_metadata else None,
            progress=progress.for_unit, remux_progress=progress.for_unit("remux"),
            keep_segment_dir=True, eporner_account=eporner_account if premium else None,
        )

    async def write_output():
        nonlocal target
        complete = False
        with controller.transferring():
            try:
                result = await _protected_transfer(transfer, settings, event)
                complete = completed_download(result, target, original=original)
            finally:
                progress.closed = True
                if original is None and not complete:
                    await run_worker(remember_partial, target, state, url)
            if complete:
                store.remove_job(url, target)
                await run_worker(clear_resume_state, target, state_directory=root, completed=True)
                if unremuxed:
                    target = await run_worker(finish_unremuxed, target)
                    controller.target = target
                controller.set_state(DownloadState.COMPLETED)
            return result

    # Providers use worker threads for preallocation, assembly and FFmpeg.
    # Let them flush checkpoints and release files before showing the Ctrl+C menu.
    result = await wait_for_writer(write_output(), event.set)
    if controller.state != DownloadState.COMPLETED:
        if event.is_set() or getattr(result, "status", None) == "cancelled":
            return _stopped(controller, target)
        controller.set_state(DownloadState.FAILED)
        return DownloadOutcome("failed", target, tuple(getattr(result, "missing", None) or ()))

    progress.finish()
    metadata_written = bool(getattr(result, "metadata_written", False))
    warnings = ()
    if metadata is not None:
        from src.shared.library_export import finalize_video
        finalized = await finalize_video(target, metadata, settings, premium=premium, metadata_written=metadata_written,
                                         options=options)
        metadata_written = metadata_written or finalized.embedded_written
        warnings = tuple(finalized.warnings)
        for warning in warnings:
            print(warning, file=sys.stderr)
    await run_worker(record_video, target, owner)
    return DownloadOutcome("completed", target, metadata_written=metadata_written, export_warnings=warnings)
