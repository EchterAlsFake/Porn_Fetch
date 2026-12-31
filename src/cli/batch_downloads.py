"""Bounded headless downloads and tracked-model queues."""
from __future__ import annotations

import asyncio
import sys
from contextlib import aclosing, contextmanager
from pathlib import Path

from src.shared.access import FREE_COLLECTION_PREVIEW, download_parallelism
from src.shared.error_reporting import report_exception
from src.shared.file_integrity import ChecksumMismatch
from src.shared.file_io import run_worker
from src.shared.media_errors import media_failure_kind, stops_listing
from src.shared.media_preparation import prepare_video
from src.shared.media_qualities import permitted_quality
from src.shared.provider_routing import ContentKind, route_url, unwrap_scrape_result

from .download_state import paused_origin
from .downloads import DownloadController, PausedStore, download_gallery, download_video, valid_paused_job
from .listing import collection_items, scan_model, set_position
from .model_store import ModelStore
from .output import OutputTargets
from .providers import ClientPool
from .settings import CliSettings
from .terminal import plain_mode
from .tracker import record_cli_download


@contextmanager
def _pause_on_interrupt(controller: DownloadController):
    try:
        yield
    except (KeyboardInterrupt, asyncio.CancelledError):
        if controller.state == "completed":
            print("\nFile saved. Final processing interrupted.", file=sys.stderr)
        elif controller.pause_on_interrupt():
            print("\nPaused. Use --resume to continue.", file=sys.stderr)
        else:
            print("\nInterrupted. Could not save a resumable download.", file=sys.stderr)
        raise


def _progress(label: str, value: int | None) -> None:
    if plain_mode():
        return  # The batch summary already prints one result per item.
    shown = "…" if value is None else f"{value}%"
    print(f"\r{label}: {shown}", end="", flush=True)


async def _indexed(urls):
    for index, url in enumerate(urls, 1):
        yield index, url


class BatchDownloads:
    def __init__(self, pool: ClientPool, settings: CliSettings, premium: bool, ignore_errors: bool):
        self.pool = pool
        self.settings = settings
        self.premium = premium
        self.ignore_errors = ignore_errors
        self.parallelism = download_parallelism(settings.parallel_downloads, premium)
        self.targets = OutputTargets()
        self.failed = False

    @property
    def stopped(self) -> bool:
        return self.failed and not self.ignore_errors

    async def failure(self, error: Exception, label: str) -> None:
        self.failed = True
        if isinstance(error, ChecksumMismatch):
            print(f"{label} failed. {error}", file=sys.stderr)
            return
        report_id = await report_exception(
            error, operation="batch download", location="src.cli.batch_downloads",
            enabled=self.settings.reporting_enabled,
            include_traceback=self.settings.error_reporting_full_traceback,
        )
        print(f"{label} failed ({media_failure_kind(error)}) [error {report_id}]", file=sys.stderr)

    async def dispatch(self, items, operation, label: str, *, listing: bool = False) -> None:
        """Pull only when a slot is free. Drain active transfers on a normal failure."""
        stop_source = False

        async def worker(index, item):
            nonlocal stop_source
            try:
                if self.settings.processing_delay:
                    await asyncio.sleep(self.settings.processing_delay)
                if self.stopped or stop_source:
                    return
                if not await operation(index, item):
                    self.failed = True
            except Exception as error:
                if listing and stops_listing(error):
                    stop_source = True
                await self.failure(error, f"{label} item {index}")

        active = set()
        try:
            try:
                async with aclosing(items):
                    while not self.stopped and not stop_source:
                        if len(active) >= self.parallelism:
                            done, active = await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
                            for task in done:
                                task.result()
                            continue
                        entry = await anext(items, None)
                        if entry is None or self.stopped or stop_source:
                            break
                        active.add(asyncio.create_task(worker(*entry)))
            except Exception as error:
                await self.failure(error, label)
            await asyncio.gather(*active)
        finally:
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)

    async def run(self, args, models: ModelStore) -> int:
        if args.resume:
            saved = await run_worker(PausedStore().load)
            if not saved:
                print("No paused downloads found to resume.")
            for index, item in enumerate(saved, 1):
                if self.stopped:
                    break
                if not valid_paused_job(item):
                    print(f"Paused item {index} has an invalid saved entry.", file=sys.stderr)
                    self.failed = True
                    continue
                try:
                    if not await self.download_url(index, item["url"], resume=item):
                        self.failed = True
                except Exception as error:
                    await self.failure(error, f"Paused item {index}")

        if args.update_pending_urls and not self.stopped:
            for number, (url, state) in enumerate(await run_worker(models.models), 1):
                async def failed_item(error, index):
                    await self.failure(error, f"Model {number} item {index}")

                try:
                    await scan_model(self.pool, models, url, self.premium, self.settings.result_limit,
                                     failed_item if self.ignore_errors else None, profile_mode=state.get("mode"))
                except Exception as error:
                    await self.failure(error, f"Model scan {number}")
                if self.stopped:
                    break

        if args.update_models and not self.stopped:
            if not self.premium:
                print("Downloading tracked queues requires Premium. Use --model for a free preview.", file=sys.stderr)
                self.failed = True
            else:
                for number, (url, state) in enumerate(await run_worker(models.models), 1):
                    await self.pending(models, number, url, state["pending"])
                    if self.stopped:
                        break

        if args.url and not self.stopped:
            await self.dispatch(_indexed(args.url), self.download_url, "Direct download")
        for number, url in enumerate([*args.model, *args.playlist], 1):
            if self.stopped:
                break
            try:
                await self.collection(number, url)
            except Exception as error:
                await self.failure(error, f"Collection {number}")
        return int(self.failed)

    async def pending(self, models, number, origin, urls):
        completed = set()

        async def transfer(index, url):
            if await self.download_url(index, url, origin=origin):
                completed.add(url)
                return True
            return False

        try:
            await self.dispatch(_indexed(urls), transfer, f"Tracked model {number}", listing=True)
        finally:
            await run_worker(models.mark_downloaded_many, origin, [url for url in urls if url in completed])

    async def collection(self, number: int, url: str) -> None:
        provider = route_url(url).provider
        if not self.premium:
            print(f"Free bulk preview: loading only the first {FREE_COLLECTION_PREVIEW} videos.")

        async def transfer(index, result):
            source = unwrap_scrape_result(result)
            media = await prepare_video(source, provider)
            set_position(media, index, url)
            return await self.download_prepared(media)

        items = collection_items(self.pool, url, self.premium, self.settings.result_limit)
        await self.dispatch(items, transfer, f"Collection {number}", listing=True)

    async def download_url(self, index: int, url: str, *, resume=None, origin: str = "") -> bool:
        route, source = await self.pool.resolve(url)
        gallery = route.kind == ContentKind.GALLERY
        if resume and (resume.get("kind") == "gallery") != gallery:
            raise ValueError("Saved download type changed")
        if resume:
            origin = paused_origin(resume.get("origin_url"))
        if gallery:
            target = resume["target"] if resume else None
            controller = DownloadController(
                url=url, target=target, kind="gallery", provider=route.provider,
                origin_url=origin if self.settings.track_videos else "",
            )
            label = f"{route.provider} gallery {index}"
            with _pause_on_interrupt(controller):
                result = await download_gallery(
                    source, self.settings.output_path, resume_target=target, targets=self.targets,
                    concurrency=self.settings.videos_concurrency, controller=controller,
                    progress=lambda value: _progress(label, value),
                )
            await record_cli_download(self.settings, video=source, outcome=result, origin_url=origin)
            return await self.completed(result, label)
        media = await prepare_video(source, route.provider)
        set_position(media, index, origin)
        return await self.download_prepared(media, resume)

    async def download_prepared(self, media, resume=None) -> bool:
        preferred = (resume or {}).get("quality") or self.settings.quality
        quality = permitted_quality(media.source_video, preferred, media.qualities, self.premium)
        label = f"Video {media.index}"
        if not quality:
            print(f"{label} has no permitted quality.", file=sys.stderr)
            return False
        target = await run_worker(self.targets.video, media, self.settings, self.premium,
                                  resume=Path(resume["target"]) if resume else None,
                                  job_url=resume["url"] if resume else None)
        controller = DownloadController(
            url=(resume or {}).get("url") or media.url, target=target, title=media.title, quality=quality,
            origin_url=(media.origin_iterator_url or "") if self.settings.track_videos else "",
        )
        with _pause_on_interrupt(controller):
            result = await download_video(
                media.source_video, target, quality, self.settings, has_premium=self.premium,
                available_qualities=media.qualities, controller=controller, metadata=media, destination_ready=True,
                progress=lambda value: _progress(label, value),
            )
        await record_cli_download(self.settings, video=media, outcome=result, quality=quality)
        return await self.completed(result, label)

    async def completed(self, result, label: str) -> bool:
        if result.status == "completed":
            print(f"\n{label} skipped (existing file)" if result.skipped else f"\n{label} completed")
            return True
        if result.status in {"paused", "cancelled"}:
            print(f"\n{label} {result.status}", file=sys.stderr)
        else:
            await self.failure(RuntimeError("Incomplete download"), label)
        return False
