"""PocketBase tracking and statistics integration for the Porn Fetch CLI."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.database import PocketBaseError, PocketBaseTracker
from src.shared.media import VideoObject
from src.shared.provider_metadata import labels, value
from src.shared.provider_parsing import parse_publish_date

from .download_state import DownloadOutcome
from .settings import CliSettings
from .tracker_display import print_dashboard_stats as print_dashboard_stats
from .tracker_display import print_failed_downloads as print_failed_downloads
from .tracker_display import print_origin_iterators as print_origin_iterators

logger = logging.getLogger(__name__)

_CLI_TRACKER: PocketBaseTracker | None = None
_CLI_TRACKER_KEY: tuple[Path, Path | None, Path | None] | None = None
_CLI_TRACKER_LOCK = asyncio.Lock()


async def get_cli_tracker(settings: CliSettings) -> PocketBaseTracker:
    """Share one database session between downloads and explicit history inspection."""
    global _CLI_TRACKER, _CLI_TRACKER_KEY
    key = (
        Path(settings.pocketbase_data_path).expanduser().resolve(),
        Path(settings.pocketbase_binary).expanduser().resolve() if settings.pocketbase_binary else None,
        Path(settings.legacy_database_path).expanduser().resolve() if settings.legacy_database_path else None,
    )
    async with _CLI_TRACKER_LOCK:
        if _CLI_TRACKER is None or _CLI_TRACKER_KEY != key:
            if _CLI_TRACKER is not None:
                await _CLI_TRACKER.close()
            _CLI_TRACKER = PocketBaseTracker(
                data_path=key[0],
                enabled=True,
                binary_path=key[1],
                legacy_sqlite_path=key[2],
            )
            _CLI_TRACKER_KEY = key
        return _CLI_TRACKER


async def load_cli_history(settings: CliSettings) -> PocketBaseTracker:
    """Explicit inspection works even when automatic recording is disabled."""
    tracker = await get_cli_tracker(settings)
    await tracker.refresh_cache()
    return tracker


def dashboard_stats(tracker: PocketBaseTracker, settings: CliSettings) -> dict[str, Any]:
    return {**tracker.get_dashboard_stats(), "enabled": settings.track_videos}


async def ensure_cli_tracker(settings: CliSettings) -> PocketBaseTracker | None:
    """Ensure the tracker is started; return None gracefully if disabled or unavailable."""
    if not settings.track_videos:
        return None
    try:
        tracker = await get_cli_tracker(settings)
        await tracker.start()
        return tracker
    except PocketBaseError as exc:
        logger.warning("PocketBase tracking is enabled but unavailable: %s", exc)
        return None
    except Exception as exc:
        logger.exception("Unexpected error starting PocketBase tracker: %s", exc)
        return None


async def record_cli_download(
    settings: CliSettings,
    video: VideoObject | Any,
    outcome: DownloadOutcome | str,
    *,
    target: str | Path | None = None,
    quality: str | int | None = None,
    origin_url: str = "",
    origin_name: str = "",
) -> dict[str, Any] | None:
    """Record a completed, failed, paused, or cancelled download in PocketBase."""
    if not settings.track_videos or (isinstance(outcome, DownloadOutcome) and outcome.skipped):
        return None

    tracker = await ensure_cli_tracker(settings)
    if tracker is None:
        return None
    try:
        if isinstance(outcome, DownloadOutcome):
            status, path, missing = outcome.status, outcome.path, list(outcome.missing_segments)
        else:
            status, path, missing = outcome, Path(target) if target else None, []

        url = video.url if isinstance(video, VideoObject) else str(value(video, "url") or "")
        if not url.strip():
            return None  # Records are keyed by URL.
        if isinstance(video, VideoObject):
            origin_url = video.origin_iterator_url or origin_url
            origin_name = video.origin_iterator_name or origin_name
        if not origin_url or origin_url == url:
            origin_url = origin_name = ""

        if isinstance(video, VideoObject):
            record = replace(
                video, status=status, output_path=path, missing_segments=missing,
                selected_quality=str(quality) if quality is not None else video.selected_quality,
                origin_iterator_url=origin_url or None, origin_iterator_name=origin_name or None,
                sha256="", file_fingerprint=None,
            )
            return await tracker.save_video(record)

        # Albums have no prepared VideoObject. Use the database's normal record builder.
        return await tracker.record_download(
            url, str(value(video, "title") or "Untitled"),
            video_id=str(value(video, "video_id") or value(video, "album_id") or url),
            author=str(value(video, "author") or ""), length=value(video, "length"),
            tags=labels(value(video, "tags")), thumbnail_url=str(value(video, "thumbnail_url") or ""),
            publish_date=parse_publish_date(value(video, "publish_date")),
            qualities=value(video, "qualities") or [], is_hls=bool(value(video, "is_hls")),
            is_from_account=bool(value(video, "is_from_account")), status=status, output_path=path,
            selected_quality=str(quality) if quality is not None else "", missing_segments=missing,
            origin_iterator_url=origin_url, origin_iterator_name=origin_name,
        )
    except PocketBaseError as exc:
        logger.warning("PocketBase rejected a download record: %s", exc)
        return None
    except Exception:
        logger.exception("Unexpected error while recording a download in PocketBase")
        return None


async def close_cli_tracker() -> None:
    """Close the running CLI PocketBaseTracker child process if active."""
    global _CLI_TRACKER, _CLI_TRACKER_KEY
    async with _CLI_TRACKER_LOCK:
        tracker, _CLI_TRACKER = _CLI_TRACKER, None
        _CLI_TRACKER_KEY = None
        if tracker is not None:
            await tracker.close()
