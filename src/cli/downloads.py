"""Shared async download dispatch, progress conversion and gallery support."""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import re
import shutil
import sys
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from src.shared.media import select_allowed_quality, xfreehd_quality
from src.shared.paths import data_dir

from .concurrency import run_workers
from .settings import CliSettings

logger = logging.getLogger(__name__)


ProgressCallback = Callable[..., None]
KNOWN_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}
RAW_VIDEO_MODULES = frozenset({"eporner_api", "porntrex_api", "xfreehd_api", "empflix_api", "tnaflix_api", "porndoe_api", "redgifs_api"})


class DownloadState(StrEnum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"


def get_resume_paths(target: str | Path, *, state_directory: Path | None = None) -> tuple[Path, Path]:
    """Return HLS persistence paths, optionally under an isolated state root."""
    key = hashlib.sha256(str(Path(target).resolve()).encode()).hexdigest()[:20]
    resume = (state_directory if state_directory is not None else data_dir()) / "resume"
    state_path = resume / "states" / key
    segment_dir = resume / "segments" / key
    return state_path, segment_dir


def has_resume_state(target: str | Path, *, state_directory: Path | None = None) -> bool:
    """Return whether HLS segments/state or a RAW checkpoint exist for *target*."""
    state_path, segment_dir = get_resume_paths(target, state_directory=state_directory)
    if state_path.exists():
        return True
    if Path(f"{target}.raw-state.json").exists():
        return True
    if segment_dir.exists() and any(segment_dir.iterdir()):
        return True
    return False


def clear_resume_state(target: str | Path, *, state_directory: Path | None = None) -> None:
    """Purge HLS/RAW resume state, segments and assembly temporary files."""
    from src.shared.download_recovery import public_checkpoint_marker

    state_path, segment_dir = get_resume_paths(target, state_directory=state_directory)
    raw_state = Path(f"{target}.raw-state.json")
    for temporary in (state_path, public_checkpoint_marker(state_path), Path(f"{state_path}.tmp"), Path(f"{target}.tmp"),
                      raw_state, raw_state.with_name(raw_state.name + ".tmp")):
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    if segment_dir.exists():
        try:
            shutil.rmtree(segment_dir, ignore_errors=True)
        except OSError:
            pass


class PausedStore:
    """Persist and track paused download jobs to allow later resumption."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (data_dir() / "paused_downloads.json")

    def load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (json.JSONDecodeError, OSError):
            return []

    def save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def add(
        self,
        url: str,
        target: str | Path,
        title: str,
        quality: str | int,
        kind: str = "video",
        provider: str = "",
    ) -> None:
        items = self.load()
        resolved = str(Path(target).resolve())
        items = [
            i for i in items
            if i.get("url") != url and str(Path(i.get("target", "")).resolve()) != resolved
        ]
        items.append({
            "url": url,
            "target": str(target),
            "title": title,
            "quality": str(quality),
            "kind": kind,
            "provider": provider,
            "paused_at": datetime.now(timezone.utc).isoformat(),
        })
        self.save(items)

    def remove(self, url_or_target: str | Path) -> None:
        items = self.load()
        val = str(url_or_target)
        resolved = str(Path(url_or_target).resolve())
        new_items = [
            i for i in items
            if i.get("url") != val and i.get("target") != val and str(Path(i.get("target", "")).resolve()) != resolved
        ]
        if len(new_items) != len(items):
            self.save(new_items)

    def clear(self) -> None:
        if self.path.exists():
            try:
                self.path.unlink()
            except OSError as error:
                logger.debug("Could not remove paused-download state %s: %s", self.path, error)


class DownloadController:
    """Provides thread-safe and async-safe pause, cancel, and resume controls."""

    def __init__(
        self,
        *,
        url: str | None = None,
        target: Path | str | None = None,
        title: str | None = None,
        quality: str | int | None = None,
        kind: str = "video",
        provider: str = "",
        on_state_change: Callable[[DownloadState], None] | None = None,
        state_directory: Path | None = None,
    ) -> None:
        self.url = url
        self.target = Path(target) if target else None
        self.title = title or ""
        self.quality = quality
        self.kind = kind
        self.provider = provider
        self.on_state_change = on_state_change
        self.state_directory = state_directory
        self.paused_store = PausedStore(
            state_directory / "paused_downloads.json" if state_directory is not None else None
        )
        self._download_running = False
        self.cleanup_on_cancel = False

        self._state: DownloadState = DownloadState.PENDING
        self._stop_event: asyncio.Event = asyncio.Event()

    @property
    def stop_event(self) -> asyncio.Event:
        return self._stop_event

    @property
    def state(self) -> DownloadState:
        return self._state

    @property
    def is_paused(self) -> bool:
        return self._state == DownloadState.PAUSED

    @property
    def is_cancelled(self) -> bool:
        return self._state == DownloadState.CANCELLED

    @property
    def is_active(self) -> bool:
        return self._state in (DownloadState.PENDING, DownloadState.DOWNLOADING)

    def set_state(self, new_state: DownloadState) -> None:
        if self._state != new_state:
            self._state = new_state
            if self.on_state_change:
                self.on_state_change(new_state)

    def pause(self) -> None:
        """Pause downloading. The partial segments/data are preserved."""
        self.set_state(DownloadState.PAUSED)
        self._stop_event.set()
        if self.url and self.target:
            self.paused_store.add(
                url=self.url,
                target=self.target,
                title=self.title or self.target.name,
                quality=self.quality or "best",
                kind=self.kind,
                provider=self.provider,
            )

    def cancel(self, cleanup: bool = False) -> None:
        """Cancel downloading. Optionally clean up partially downloaded segments."""
        self.cleanup_on_cancel = cleanup
        self.set_state(DownloadState.CANCELLED)
        self._stop_event.set()
        if self.target:
            # Active writers must finish before their files can be removed.
            if cleanup and not self._download_running:
                clear_resume_state(self.target, state_directory=self.state_directory)
                if self.target.exists() and not self.target.is_dir():
                    try:
                        self.target.unlink()
                    except OSError:
                        pass
            self.paused_store.remove(self.target)
        if self.url:
            self.paused_store.remove(self.url)

    def resume(self) -> None:
        """Reset the stop event to allow downloading to resume."""
        self._stop_event = asyncio.Event()
        self.cleanup_on_cancel = False
        self.set_state(DownloadState.DOWNLOADING)


def _dispatch_progress(
    cb: Callable[..., None] | None,
    position: int,
    total: int,
    unit: str = "items",
) -> None:
    if not cb:
        return
    try:
        sig = inspect.signature(cb)
        params = len(sig.parameters)
    except (ValueError, TypeError):
        params = 1
    if params >= 3:
        cb(position, total, unit)
    elif params >= 2:
        cb(position, total)
    else:
        cb(progress_percentage(position, total))


@dataclass(frozen=True, slots=True)
class DownloadOutcome:
    status: str
    path: Path
    missing_segments: tuple[int, ...] = ()
    skipped: bool = False
    metadata_written: bool = False
    export_warnings: tuple[str, ...] = ()


def progress_percentage(position: int, total: int) -> int | None:
    if total <= 0:
        return None
    return max(0, min(100, int(position * 100 / total)))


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
) -> DownloadOutcome:
    """Dispatch RAW/HLS downloads and enforce licensing at dispatch time."""
    from base_api import DownloadConfigHLS
    from base_api.modules.errors import DownloadCancelled
    from eporner_api.modules.errors import SignInRequired as EPornerSignInRequired

    from src.shared.download_recovery import prepare_public_checkpoint
    from src.shared.media_fallback import can_recover_hls, file_config
    from src.shared.media_routing import checkpoint_scope
    from src.shared.public_media import (
        PublicMediaUnavailableError,
        RestrictedMediaError,
        rejected_public_media,
        require_public_media,
    )
    from src.shared.route_guard import ProtectedTransfer

    require_public_media(video)
    target = Path(path)
    from src.shared.download_options import is_image, is_porntrex_image, porntrex_image_qualities, video_file_path
    if is_image(video):
        target = video_file_path(target, video)
    state_directory = controller.state_directory if controller else None
    paused_store = controller.paused_store if controller else PausedStore()
    resuming = has_resume_state(target, state_directory=state_directory) or any(
        item.get("target") and Path(item["target"]).resolve() == target.resolve()
        for item in paused_store.load()
    )
    if metadata is not None and has_premium and not resuming:
        from src.shared.library_export import ExportOptions, library_video_path
        target = library_video_path(target, metadata, ExportOptions.from_settings(settings))
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and settings.skip_existing and not resuming:
        if progress:
            progress(100)
        return DownloadOutcome("completed", target, skipped=True)

    module = type(video).__module__.split(".", 1)[0]
    available: Any = available_qualities
    if module == "youjizz_api":
        from src.shared.youjizz import available_qualities as youjizz_qualities
        available = await youjizz_qualities(video)
        if not select_allowed_quality(quality, available, has_premium):
            raise ValueError("This YouJizz video has no rendition permitted by the current quality limit")
    if module == "porn_api":
        from src.shared.porn import available_qualities as porn_qualities
        available = await porn_qualities(video)
        if not select_allowed_quality(quality, available, has_premium):
            raise ValueError("This Porn.com video has no rendition permitted by the current quality limit")
    if module == "bellesa_api":
        # Resolve real dimensions even when called without prior row preparation.
        await video.load_fields("available_qualities")
        available = video.available_qualities or []
        if not select_allowed_quality(quality, available, has_premium):
            raise ValueError("This Bellesa video has no rendition permitted by the current quality limit")
    if is_porntrex_image(video):
        available = await porntrex_image_qualities(video)
        if not select_allowed_quality(quality, available, has_premium):
            raise ValueError("PornTrex only offers the original image. This resolution requires Premium.")
    if module == "redgifs_api":
        # Labels such as HD/SD cannot establish the 720p entitlement boundary.
        from src.shared.redgifs import available_qualities as redgifs_qualities
        available = await redgifs_qualities(video)
    if available is None:
        available = getattr(video, "available_qualities", None)
        if callable(available):
            available = available()
        if not available:
            fallback = getattr(video, "video_qualities", [])
            available = fallback() if callable(fallback) else fallback
    available = list(available or [])
    selected = select_allowed_quality(quality, available, has_premium)
    if module == "redgifs_api" and not selected:
        raise ValueError("This RedGIFs video has no rendition permitted by the current quality limit")
    if not selected:
        selected = str(quality) if has_premium else select_allowed_quality("720", available, False)
    if not selected:
        selected = "best" if has_premium else "720"

    configuration_quality: str | int = selected
    if module == "redgifs_api":
        from src.shared.redgifs import quality_label
        configuration_quality = await quality_label(video, selected)
    if module == "youjizz_api":
        from src.shared.youjizz import quality_label
        configuration_quality = await quality_label(video, selected)
    if module == "xfreehd_api":
        configuration_quality = xfreehd_quality(selected)

    if controller is not None:
        controller.target = target
        controller.quality = selected
        event = controller.stop_event
        controller.set_state(DownloadState.DOWNLOADING)
    else:
        event = stop_event or asyncio.Event()

    loop = asyncio.get_running_loop()
    raw = module in RAW_VIDEO_MODULES

    def make_callback(unit: str) -> Callable[[int, int], None]:
        def callback(position: int, total: int) -> None:
            if progress:
                loop.call_soon_threadsafe(_dispatch_progress, progress, position, total, unit)

        return callback

    state_path, segment_dir = get_resume_paths(target, state_directory=state_directory)
    checkpoint_key = await asyncio.to_thread(
        prepare_public_checkpoint, target, state_path, segment_dir,
        str(getattr(video, "url", "")), str(configuration_quality), checkpoint_scope(settings),
    )
    raw_config = file_config(
        video, checkpoint_key,
        quality=configuration_quality, path=target, callback=make_callback("bytes"), no_title=True,
        stop_event=event, max_workers=settings.download_workers,
        read_timeout=float(settings.timeout), max_retries=settings.request_attempts,
    )
    if not raw:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        segment_dir.mkdir(parents=True, exist_ok=True)
        can_remux = _has_av()
        hls_config = DownloadConfigHLS(
            quality=configuration_quality, path=target, callback=make_callback("segments"),
            callback_remux=make_callback("segments"),
            no_title=True, stop_event=event, remux=can_remux,
            metadata=metadata if (settings.write_metadata and can_remux) else None,
            segment_state_path=str(state_path),
            segment_dir=str(segment_dir), return_report=True,
            cleanup_on_stop=False, keep_segment_dir=True,
        )
    async def transfer():
        if raw:
            if module == "eporner_api":
                options = {"account": eporner_account} if has_premium and eporner_account is not None else {}
                result = await video.download(raw_config, mode="h264", **options)
            else:
                result = await video.download(raw_config)
        elif can_recover_hls(video):
            from src.shared.media_fallback import download as download_with_fallback
            result = await download_with_fallback(video, hls_config, raw_config)
        elif module == "youporn_api":
            result = await video.download(hls_config, backup_configuration=raw_config)
        else:
            result = await video.download(hls_config)
        return result

    if controller:
        controller._download_running = True
    protection = ProtectedTransfer(event)
    try:
        while True:
            with protection.attempt():
                try:
                    result = await transfer()
                except Exception:
                    if not settings.require_protected_connection or not protection.offline or event.is_set():
                        raise
                else:
                    failed = result is False or getattr(result, "status", None) in {"failed", "missing"}
                    if not (failed and settings.require_protected_connection and protection.offline):
                        break
            logger.warning("Download paused until the protected route is available")
            if not await protection.retry():
                result = None
                break
    except DownloadCancelled:
        if not event.is_set():
            raise
        # RAW providers raise on cooperative stop; HLS can return a report.
        result = None
    except (RestrictedMediaError, EPornerSignInRequired):
        raise
    except Exception as error:
        if rejected_public_media(error):
            raise PublicMediaUnavailableError() from error
        raise
    finally:
        if controller:
            controller._download_running = False
            if event.is_set() and controller.cleanup_on_cancel:
                clear_resume_state(target, state_directory=state_directory)
                target.unlink(missing_ok=True)

    status_value = getattr(result, "status", None)
    missing = tuple(getattr(result, "missing", None) or ())
    metadata_written = bool(getattr(result, "metadata_written", False))

    if (controller and controller.is_paused) or (event.is_set() and controller and controller.is_paused):
        status = "paused"
        if controller:
            controller.set_state(DownloadState.PAUSED)
    elif event.is_set() or status_value == "cancelled":
        status = "cancelled"
        if controller:
            controller.set_state(DownloadState.CANCELLED)
    elif result is False or status_value in {"missing", "failed"}:
        status = "failed"
        if controller:
            controller.set_state(DownloadState.FAILED)
    else:
        status = "completed"
        if controller:
            controller.set_state(DownloadState.COMPLETED)
        clear_resume_state(target, state_directory=state_directory)
        paused_store.remove(target)

    if status == "completed" and progress:
        _dispatch_progress(progress, 100, 100)
    warnings = ()
    if status == "completed" and metadata is not None:
        from src.shared.library_export import finalize_video
        finalized = await finalize_video(target, metadata, settings, premium=has_premium, metadata_written=metadata_written)
        metadata_written = metadata_written or finalized.embedded_written
        warnings = tuple(finalized.warnings)
        for warning in warnings:
            print(warning, file=sys.stderr)
    return DownloadOutcome(status, target, missing, metadata_written=metadata_written, export_warnings=warnings)


async def download_gallery(
    album: Any,
    output_root: str | Path,
    *,
    stop_event: asyncio.Event | None = None,
    progress: ProgressCallback | None = None,
    concurrency: int = 5,
    controller: DownloadController | None = None,
) -> DownloadOutcome:
    from selectolax.lexbor import LexborHTMLParser
    from xfreehd_api import Album as XFreeHDAlbum

    from src.shared.public_media import require_public_media
    from src.shared.route_guard import ProtectedTransfer

    require_public_media(album)
    event = controller.stop_event if controller is not None else stop_event or asyncio.Event()
    config = getattr(getattr(album, "core", None), "configuration", None)
    protected = getattr(config, "require_protected_connection", False) is True

    async def recover(operation):
        protection = ProtectedTransfer(event)
        while not event.is_set():
            with protection.attempt():
                try:
                    await operation()
                    return
                except Exception:
                    if not protected or not protection.offline:
                        raise
            logger.warning("Gallery paused until the protected route is available")
            if not await protection.retry():
                return

    await recover(lambda: _load_album(album))
    require_public_media(album)
    fallback_title = "album-" + Path(urlparse(getattr(album, "url", "")).path).name
    title = _sanitize(str(getattr(album, "title", None) or fallback_title))
    directory = Path(output_root) / title
    directory.mkdir(parents=True, exist_ok=True)

    if controller is not None:
        controller.target = directory
        controller.kind = "gallery"
        if not event.is_set():
            controller.set_state(DownloadState.DOWNLOADING)

    completed = 0
    discovered = 0
    discovery_done = False

    async def images():
        nonlocal discovered, discovery_done
        if hasattr(album, "get_photos"):
            pages = int(getattr(album, "total_pages", None) or 1)
            async with aclosing(album.get_photos(pages=pages)) as photos:
                async for photo in photos:
                    if event.is_set():
                        break
                    if url := photo.get("download_url"):
                        discovered += 1
                        yield discovered, url
        else:
            urls = await album.get_all_images()
            for index, url in enumerate(urls, 1):
                if event.is_set():
                    break
                discovered = index
                yield index, url
        discovery_done = True

    async def fetch(item: tuple[int, str]) -> None:
        nonlocal completed
        index, url = item
        if event.is_set():
            return
        # XFreeHD's album iterator returns photo pages, not image bytes.
        # Keep its native album discovery and resolve the full image on each page.
        if isinstance(album, XFreeHDAlbum) and urlparse(url).path.startswith("/photo/"):
            html = await album.core.fetch_text(url)
            image = LexborHTMLParser(html).css_first("img.img-responsive-mw[src]")
            if image is None:
                raise ValueError("XFreeHD photo page contains no full-size image")
            url = urljoin(url, image.attributes["src"])
            if urlparse(url).scheme not in {"https", "http"}:
                raise ValueError("XFreeHD photo page contains an invalid image URL")
            if event.is_set():
                return
        suffix = Path(urlparse(url).path).suffix.casefold()
        if suffix not in KNOWN_IMAGE_EXTENSIONS:
            suffix = ".jpg"
        destination = directory / f"{index:04d}{suffix}"
        if not destination.exists():
            content = await album.core.fetch_bytes(url)
            if event.is_set():
                return
            destination.write_bytes(content)
        completed += 1
        if progress:
            _dispatch_progress(progress, completed, discovered if discovery_done else 0)

    async def fetch_all():
        nonlocal discovered, discovery_done, completed
        # The producer and all workers have stopped before a retry. Existing
        # image files are reused, and a fresh iterator renews expiring links.
        discovered = completed = 0
        discovery_done = False
        await run_workers(images(), fetch, concurrency)

    await recover(fetch_all)
    if not discovered and not event.is_set():
        raise ValueError("No downloadable images were found in this album")
    if progress and not event.is_set():
        _dispatch_progress(progress, completed, discovered)

    if (controller and controller.is_paused) or (event.is_set() and controller and controller.is_paused):
        status = "paused"
        if controller:
            controller.set_state(DownloadState.PAUSED)
    elif event.is_set():
        status = "cancelled"
        if controller:
            controller.set_state(DownloadState.CANCELLED)
    else:
        status = "completed"
        if controller:
            controller.set_state(DownloadState.COMPLETED)
        PausedStore().remove(directory)

    return DownloadOutcome(status, directory)


async def _load_album(album: Any) -> None:
    loaders = getattr(album, "loader_methods", {}) or {}
    if "html" in loaders:
        await album.load_sources("html")


def _sanitize(value: str) -> str:
    return re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", value).strip(" .") or "album"


def _has_av() -> bool:
    from src.shared.ffmpeg import has_ffmpeg

    return has_ffmpeg()
