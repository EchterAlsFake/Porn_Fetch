"""Streaming, bounded CLI gallery downloads."""
from __future__ import annotations

import asyncio
import logging
from contextlib import aclosing
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from src.shared.download_options import filename_component
from src.shared.file_io import atomic_write, image_extension, run_worker
from src.shared.output_targets import remember_output, source_key

from .concurrency import run_until_stopped, run_workers, validate_concurrency
from .download_progress import DownloadProgress, ProgressCallback
from .download_state import DownloadController, DownloadOutcome, DownloadState, PausedStore, track_failures
from .output import OutputTargets, check_paused

logger = logging.getLogger(__name__)
KNOWN_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}


def _valid_image(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as stream:
        return image_extension(stream.read(32)) is not None


def _gallery_directory(directory, url, targets, resume, store):
    owner = source_key(url, gallery=True)
    directory = (targets or OutputTargets()).reserve(directory, owner=owner, gallery=True, exact=resume)
    check_paused(store.load(), url, directory, "gallery")
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("The gallery destination must be a regular directory")
    remember_output(directory, owner, gallery=True)
    return directory


async def download_gallery(
    album: Any,
    output_root: str | Path,
    *,
    resume_target: str | Path | None = None,
    targets: OutputTargets | None = None,
    stop_event: asyncio.Event | None = None,
    progress: ProgressCallback | None = None,
    concurrency: int = 5,
    controller: DownloadController | None = None,
) -> DownloadOutcome:
    with track_failures(controller):
        return await _download(album, output_root, resume_target, targets, stop_event, DownloadProgress(progress),
                               concurrency, controller)


async def _download(album, output_root, resume_target, targets, stop_event, progress, concurrency, controller):
    from selectolax.lexbor import LexborHTMLParser
    from xfreehd_api import Album as XFreeHDAlbum

    from src.shared.public_media import require_public_media
    from src.shared.route_guard import ProtectedTransfer

    validate_concurrency(concurrency)
    require_public_media(album)
    event = controller.stop_event if controller is not None else stop_event or asyncio.Event()
    config = getattr(getattr(album, "core", None), "configuration", None)
    protected = getattr(config, "require_protected_connection", False) is True

    async def recover(operation):
        protection = ProtectedTransfer(event)
        while not event.is_set():
            with protection.attempt():
                try:
                    await run_until_stopped(operation, event)
                    return
                except Exception:
                    if not protected or not protection.offline:
                        raise
            logger.warning("Gallery paused until the protected route is available")
            if not await protection.retry():
                return

    await recover(lambda: _load_album(album))
    if event.is_set():
        status = "paused" if controller and controller.is_paused else "cancelled"
        return DownloadOutcome(status, Path(resume_target) if resume_target else None)
    require_public_media(album)
    fallback_title = "album-" + Path(urlparse(getattr(album, "url", "")).path).name
    title = filename_component(getattr(album, "title", None) or fallback_title, fallback="album")
    directory = Path(resume_target) if resume_target else Path(output_root) / title
    url = (controller.url if controller else None) or getattr(album, "url", "") or ""
    store = controller.paused_store if controller else PausedStore()
    directory = await run_worker(_gallery_directory, directory, url, targets, resume_target is not None, store)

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
        if not destination.exists() or not await asyncio.to_thread(_valid_image, destination):
            content = await album.core.fetch_bytes(url)
            if event.is_set():
                return
            if image_extension(content) is None:
                raise ValueError(f"Gallery item {index} did not contain a supported image")
            await run_worker(atomic_write, destination, content)
        completed += 1
        progress.update(completed, discovered if discovery_done else 0)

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

    if controller and controller.is_paused:
        status = "paused"
    elif event.is_set():
        status = "cancelled"
        if controller:
            controller.set_state(DownloadState.CANCELLED)
    else:
        status = "completed"
        if controller:
            controller.set_state(DownloadState.COMPLETED)
        store.remove_job(url, directory, "gallery")
        progress.finish()

    return DownloadOutcome(status, directory)


async def _load_album(album: Any) -> None:
    loaders = getattr(album, "loader_methods", {}) or {}
    if "html" in loaders:
        await album.load_sources("html")
