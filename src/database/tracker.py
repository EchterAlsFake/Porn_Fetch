"""Download tracking orchestration and statistics backed by PocketBase."""
from __future__ import annotations

import asyncio
import logging
import stat
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from src.shared.android_platform import is_android_device
from src.shared.download_statistics import dashboard_stats, status_bucket
from src.shared.error_reporting import redact_log_text
from src.shared.file_integrity import ChecksumMismatch, file_digest, stat_fingerprint
from src.shared.file_io import run_worker, wait_for_writer
from src.shared.media import VideoObject
from src.shared.provider_parsing import parse_publish_date
from src.shared.public_media import guest_account_url, persistence_snapshot

from .client import PocketBaseClient
from .constants import ORIGIN_COLLECTION, VIDEO_COLLECTION
from .errors import PocketBaseError, PocketBaseStartupError
from .legacy import _format_date, import_legacy_sqlite
from .service import PocketBaseService

logger = logging.getLogger(__name__)


def _same_path(saved: str, path: Path) -> bool:
    return bool(saved) and Path(saved).absolute() == path.absolute()


def _verify_file(path, stop, info=None):
    observed = stat_fingerprint(info if info is not None else path.lstat())
    digest, fingerprint = file_digest(path, stop)
    if observed != fingerprint:
        raise InterruptedError("The file changed during the integrity check")
    return digest, fingerprint


class PocketBaseTracker:
    """Pure-Python asynchronous tracker for PocketBase download records and statistics.

    Shared between the PySide6 GUI and Qt-free CLI frontends.
    """

    def __init__(
        self,
        data_path: str | Path = "./pocketbase_data",
        *,
        enabled: bool = True,
        binary_path: str | Path | None = None,
        legacy_sqlite_path: str | Path | None = None,
    ):
        self.data_path = Path(data_path).expanduser().resolve()
        self.enabled = bool(enabled) and not is_android_device()
        self.binary_path = Path(binary_path).expanduser().resolve() if binary_path else None
        self.legacy_sqlite_path = Path(legacy_sqlite_path).expanduser().resolve() if legacy_sqlite_path else None
        self._service: PocketBaseService | None = (
            PocketBaseService(self.data_path, binary_path=self.binary_path) if self.enabled else None
        )
        self._client: PocketBaseClient | None = None
        self._startup_task: asyncio.Task[None] | None = None
        self._initialization_error = ""
        self._tasks: set[asyncio.Task[Any]] = set()
        self._save_lock = asyncio.Lock()
        self._iterators: dict[str, dict[str, Any]] = {}
        self._videos: dict[str, dict[str, Any]] = {}

        # Callbacks for GUI / external listeners
        self.on_download_saved: Callable[[str], None] | None = None
        self.on_iterators_changed: Callable[[], None] | None = None
        self.on_statistics_changed: Callable[[], None] | None = None
        self.on_initialization_failed: Callable[[str], None] | None = None

    @property
    def is_running(self) -> bool:
        return self._service is not None and self._service.is_running

    def schedule_startup(self) -> asyncio.Task[None]:
        if self._startup_task is None or (self._startup_task.done() and self._client is None):
            self._startup_task = self._spawn(self._initialize(), "pocketbase-startup")
        return self._startup_task

    def _spawn(self, coroutine: Any, name: str) -> asyncio.Task[Any]:
        task = asyncio.create_task(coroutine, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def start(self) -> PocketBaseClient | None:
        if not self.enabled:
            return None
        return await self._ensure_client()

    async def _initialize(self) -> None:
        if self._service is None:
            return  # Automatic history is off and no library was explicitly opened.
        try:
            client = await self._service.start()
            if self.enabled:
                if self.legacy_sqlite_path is not None:
                    await import_legacy_sqlite(client, self.legacy_sqlite_path, self._service.data_directory)
                await self._load_cache(client)
            # Only publish the client after both migration and history are ready.
            self._client = client
            self._initialization_error = ""
        except asyncio.CancelledError:
            await self._service.stop()
            raise
        except Exception as error:
            self._initialization_error = redact_log_text(error, hide_urls=True) or "PocketBase could not be initialized"
            logger.warning("Could not initialize PocketBase download tracking: %s", self._initialization_error)
            await self._service.stop()
            if self.on_initialization_failed:
                self.on_initialization_failed(self._initialization_error)

    async def open_database(self) -> PocketBaseClient:
        """Share persistence with subscriptions even when history recording is off."""
        if self._service is None:
            if is_android_device():
                from .android import AndroidPocketBaseService
                self._service = AndroidPocketBaseService(self.data_path)
            else:
                self._service = PocketBaseService(self.data_path, binary_path=self.binary_path)
        return await self._ensure_client()

    async def _ensure_client(self) -> PocketBaseClient:
        if self._client is not None:
            if self._service and self._service.client is self._client and not self._service.is_running:
                # Explicit start/open calls must also reconnect before returning.
                return await self._service.start()
            return self._client
        # A cancelled caller must not cancel initialization for other consumers.
        await asyncio.shield(self.schedule_startup())
        if self._client is None:
            raise PocketBaseStartupError(self._initialization_error or "PocketBase could not be initialized")
        return self._client

    async def verify_existing(self, url: str, path: Path, stop=None) -> tuple[str, dict] | None:
        """Check a reused file against the original download, without updating history."""
        if not self.enabled:
            return None
        try:
            await self._ensure_client()
        except PocketBaseError:
            # Optional tracking being offline must not prevent local downloads.
            return None
        async with self._save_lock:
            history = self._videos.get(url)
            if not history and "?" in url:
                # Account rows are keyed by the public watch URL in both frontends.
                public = self._videos.get(guest_account_url(url))
                if public and public.get("is_from_account"):
                    history = public
        if not history or not history.get("sha256") or not _same_path(history.get("output_path", ""), path):
            return None
        if stop is None:
            stop = threading.Event()
        actual, fingerprint = await run_worker(_verify_file, path, stop, on_cancel=stop.set)
        if actual != history["sha256"]:
            raise ChecksumMismatch()
        return actual, fingerprint

    def spawn_save_video(self, video: VideoObject) -> asyncio.Task[Any]:
        # GUI queue rows may change state while a previous update awaits I/O.
        return self._spawn(self._save_snapshot(persistence_snapshot(video)),
                           f"pocketbase-save-{video.identifier or video.video_id}")

    async def save_video(self, video: VideoObject) -> dict[str, Any]:
        return await self._save_snapshot(persistence_snapshot(video))

    async def _save_snapshot(self, video: VideoObject) -> dict[str, Any]:
        async with self._save_lock:
            client = await self._ensure_client()
            iterator_record = await self._upsert_iterator(client, video)
            stop = threading.Event()
            payload = await run_worker(self.create_video_payload, video, iterator_record, stop=stop, on_cancel=stop.set)
            existing = await client.find_by_url(VIDEO_COLLECTION, video.url)
            if (existing and existing.get("sha256") and not payload["sha256"]
                    and (not video.output_path or _same_path(existing.get("output_path", ""), video.output_path))):
                # Retries and failed checksum reads must not erase a trusted baseline.
                payload.pop("sha256")
                if video.status != "completed":
                    for field in ("file_fingerprint", "integrity", "integrity_checked"):
                        payload.pop(field)
                if not video.output_path:
                    payload.pop("output_path")
                    payload.pop("file_size_mb")

            async def commit():
                if existing:
                    saved = await client.update_record(VIDEO_COLLECTION, existing["id"], payload)
                else:
                    saved = await client.create_record(VIDEO_COLLECTION, payload)
                self._videos[payload["url"]] = saved
                return saved

            # A cancelled caller must not leave the cache behind a committed write.
            record = await wait_for_writer(commit(), None)

        if self.on_download_saved:
            self.on_download_saved(str(record.get("video_id", video.video_id)))
        if self.on_iterators_changed:
            self.on_iterators_changed()
        if self.on_statistics_changed:
            self.on_statistics_changed()
        return record

    async def record_download(
        self,
        url: str,
        title: str = "",
        *,
        video_id: str = "",
        author: str = "",
        length: int | None = None,
        thumbnail_url: str = "",
        status: str = "completed",
        output_path: str | Path | None = None,
        selected_quality: str = "",
        is_hls: bool = False,
        missing_segments: list[int] | None = None,
        origin_iterator_url: str = "",
        origin_iterator_name: str = "",
        tags: list[str] | None = None,
        qualities: list[int] | None = None,
        publish_date: datetime | str | None = None,
        is_from_account: bool = False,
    ) -> dict[str, Any]:
        """Convenience method to save a download record from primitives."""
        video = VideoObject(
            url=url,
            title=title,
            author=author,
            length=length,
            tags=tags or [],
            thumbnail_url=thumbnail_url,
            video_id=video_id or title or url,
            publish_date=parse_publish_date(publish_date),
            qualities=qualities or [],
            status=status,
            output_path=Path(output_path) if output_path else None,
            selected_quality=selected_quality,
            origin_iterator_url=origin_iterator_url or None,
            origin_iterator_name=origin_iterator_name or None,
            is_hls=is_hls,
            missing_segments=missing_segments,
            is_from_account=is_from_account,
        )
        return await self.save_video(video)

    async def _upsert_iterator(
        self, client: PocketBaseClient, video: VideoObject
    ) -> dict[str, Any] | None:
        if not video.origin_iterator_url:
            return None
        name = (video.origin_iterator_name or "").strip()
        existing = await client.find_by_url(ORIGIN_COLLECTION, video.origin_iterator_url)
        if existing:
            if name and existing.get("name") != name:
                existing = await client.update_record(
                    ORIGIN_COLLECTION, existing["id"], {"name": name}
                )
            record = existing
        else:
            record = await client.create_record(
                ORIGIN_COLLECTION, {"url": video.origin_iterator_url, "name": name or "Unknown Source"}
            )
        self._iterators[video.origin_iterator_url] = record
        return record

    @staticmethod
    def create_video_payload(
        video: VideoObject, iterator_record: dict[str, Any] | None = None, *, stop=None
    ) -> dict[str, Any]:
        size = 0
        checksum = video.sha256 if video.status == "completed" and video.output_path else ""
        fingerprint = None
        if video.output_path:
            try:
                p = Path(video.output_path)
                info = p.lstat()
                if stat.S_ISREG(info.st_mode):
                    size = info.st_size
                    if video.status == "completed":
                        if checksum:
                            if stat_fingerprint(info) == video.file_fingerprint:
                                fingerprint = video.file_fingerprint
                        else:
                            checksum, fingerprint = _verify_file(p, stop, info)
                elif video.status == "completed" and stat.S_ISDIR(info.st_mode):
                    for child in p.rglob("*"):
                        if stop is not None and stop.is_set():
                            break
                        entry = child.lstat()
                        if stat.S_ISREG(entry.st_mode):
                            size += entry.st_size
            except OSError:
                pass  # The next integrity check reports absent/unreadable files.
        return {
            "url": video.url,
            "title": video.title or "",
            "video_id": video.video_id or "",
            "author": video.author or "",
            "length": str(video.length) if video.length is not None else "",
            "thumbnail_url": video.thumbnail_url or "",
            "publish_date": _format_date(video.publish_date),
            "status": video.status or "",
            "tags": video.tags or [],
            "qualities": video.qualities or [],
            "identifier": video.identifier or "",
            "output_path": str(video.output_path) if video.output_path else "",
            "selected_quality": str(video.selected_quality) if video.selected_quality is not None else "",
            "file_size_mb": round(size / (1024 * 1024), 2),
            "downloaded_at": _format_date(datetime.now().astimezone()),
            "is_hls": bool(video.is_hls),
            "missing_segments": video.missing_segments or [],
            "is_from_account": bool(getattr(video, "is_from_account", False)),
            "origin_iterator_url": video.origin_iterator_url or "",
            "origin_iterator": iterator_record["id"] if iterator_record else "",
            "sha256": checksum,
            "file_fingerprint": fingerprint,
            "integrity": "ok" if fingerprint else "",
            "integrity_checked": datetime.now().astimezone().isoformat() if fingerprint else "",
        }

    async def refresh_cache(self) -> None:
        async with self._save_lock:
            await self.refresh_cache_locked()

    async def refresh_cache_locked(self) -> None:
        """Reload while the caller owns the history lock, including after relocation."""
        cold = self._client is None
        client = await self._ensure_client()
        if cold and self.enabled:
            return  # Initialization already loaded both collections.
        await self._load_cache(client)

    async def _load_cache(self, client: PocketBaseClient) -> None:
        iterators, videos = await asyncio.gather(
            client.list_records(ORIGIN_COLLECTION, sort="name,id"),
            client.list_records(VIDEO_COLLECTION, sort="-downloaded_at,id"),
        )
        self._iterators = {record["url"]: record for record in iterators}
        self._videos = {record["url"]: record for record in videos}
        if self.on_iterators_changed:
            self.on_iterators_changed()
        if self.on_statistics_changed:
            self.on_statistics_changed()

    def get_available_iterators(self) -> list[dict[str, Any]]:
        return [
            {"id": record.get("id", ""), "name": record.get("name", ""), "url": record["url"]}
            for record in sorted(self._iterators.values(), key=lambda item: item.get("name", ""))
        ]

    def get_failed_videos(self, iterator_url: str | None = None) -> list[dict[str, Any]]:
        return [
            {
                "title": video.get("title", ""),
                "url": video.get("url", ""),
                "video_id": video.get("video_id", ""),
                "status": video.get("status", ""),
                "origin_iterator_url": video.get("origin_iterator_url", ""),
            }
            for video in self._videos.values()
            if (iterator_url is None or video.get("origin_iterator_url") == iterator_url)
            and self.status_bucket(video.get("status")) == "failed"
        ]

    status_bucket = staticmethod(status_bucket)

    def get_dashboard_stats(self) -> dict[str, Any]:
        return dashboard_stats(self.enabled, self._iterators, self._videos.values())

    async def read_dashboard_stats(self) -> dict[str, Any]:
        # Saves and refreshes replace whole records on the event loop. Snapshot
        # the containers before a worker traverses them while downloads continue.
        return await run_worker(dashboard_stats, self.enabled, self._iterators.copy(), tuple(self._videos.values()))

    async def close(self) -> None:
        tasks = [
            task for task in self._tasks
            if task is not asyncio.current_task() and not task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._startup_task = None
        self._client = None
        if self._service is not None:
            await self._service.stop()
