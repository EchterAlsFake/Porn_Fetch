"""Stream provider results into the GUI download queue."""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from src.backend import clients
from src.backend.config import __version__, app_settings
from src.backend.download_manager import DownloadManager
from src.shared.async_utils import closing_stream
from src.shared.download_options import is_image, title_template, video_file_path, video_output_path
from src.shared.error_reporting import report_exception
from src.shared.logging_setup import configure_app_logging
from src.shared.media import VideoFilters, VideoObject
from src.shared.media_errors import PROVIDER_BLOCKS, media_failure_kind, stops_listing
from src.shared.media_listing import listing_video
from src.shared.provider_routing import media_provider, unwrap_scrape_result
from src.shared.public_media import RestrictedMediaError, account_media, account_video_row

_LOGGER_NAME = "Porn Fetch - [ProcessVideos]"
_YIELD_INTERVAL = 32


class ProcessVideos(QObject):
    """Prepare one lookup in provider order, keeping unfiltered public cards lazy."""

    error_signal = Signal(str)

    def __init__(self, iterator: AsyncIterator, custom_path_options: str, video_filters: VideoFilters,
                 download_manager: DownloadManager, stop_flag: asyncio.Event, *,
                 origin_iterator_url: str | None = None, origin_iterator_name: str | None = None,
                 listing_provider: str | None = None, direct: bool = False, prepare_url=None) -> None:
        super().__init__()
        self.matches = video_filters.matches
        self.needs_metadata = video_filters.needs_metadata
        self.start_index = max(1, video_filters.start_index)
        self.end_index = video_filters.end_index
        self.custom_path_options = title_template(custom_path_options).template
        self.iterator = iterator
        self.download_manager = download_manager
        self.stop_flag = stop_flag
        self.origin_iterator_url = origin_iterator_url
        self.origin_iterator_name = origin_iterator_name
        self.listing_provider = listing_provider
        self.prepare_url = prepare_url
        self.output_path = app_settings.output_path
        # Zero disables collection results. A pasted link is still a single lookup.
        self.result_limit = 1 if direct or prepare_url else app_settings.result_limit
        self.logger = configure_app_logging(logger_name=_LOGGER_NAME, log_file="PornFetch.log",
                                            level=app_settings.log_level_map.get(app_settings.log_level, "INFO"))

    @staticmethod
    async def process_single_video(listed: str | clients.AnyVideoClass) -> tuple[
        clients.AnyVideoClass | None, VideoObject]:
        if not account_media(listed):
            video = await clients.get_video(listed)
            return video, await clients.load_video_attributes(video=video)

        row = account_video_row(listed, media_provider(listed) or "")
        if row.provider_restricted:
            return None, row
        try:
            video = await clients.get_video(row.url)
            prepared = await clients.load_video_attributes(video=video)
        except Exception as error:
            # A failed guest lookup need not hide an account listing. Never log
            # the original account URL, exception text or provider payload.
            kind = media_failure_kind(error)
            if kind in PROVIDER_BLOCKS:
                raise
            row.provider_restricted = kind == "restricted"
            level = logging.WARNING if kind == "unexpected" else logging.DEBUG
            logging.getLogger(_LOGGER_NAME).log(level, "Using account listing after %s", type(error).__name__)
            return None, row
        prepared.is_from_account = True
        return video, prepared

    def create_output_path(self, video_attributes: VideoObject, index: int, user_pattern: str) -> Path:
        path = video_output_path(video_attributes, index, user_pattern, self.output_path)
        return video_file_path(path, video_attributes.source_video) if is_image(video_attributes.source_video) else path

    async def _prepare(self, item, index: int) -> VideoObject | None:
        if self.prepare_url:
            # VideoPreparation owns the direct lookup's placeholder and delay.
            await self.prepare_url(item, self.custom_path_options, self.output_path)
            return None

        if self.listing_provider and not self.needs_metadata and not account_media(item):
            row = listing_video(item, self.listing_provider)
            if row is not None:
                row.pending_template = self.custom_path_options
                row.pending_directory = str(self.output_path)
                return row

        source, row = await self.process_single_video(item)
        if self.needs_metadata and not await asyncio.to_thread(self.matches, row):
            return None
        row.source_video = source
        row.output_path = self.create_output_path(row, index, self.custom_path_options)
        return row

    def _enqueue(self, row: VideoObject, index: int) -> None:
        row.identifier = uuid.uuid4().hex
        row.index = index
        row.origin_iterator_url = self.origin_iterator_url
        row.origin_iterator_name = self.origin_iterator_name
        self.download_manager.add_video(row)

    async def start_processing(self, *, propagate_stream_errors: bool = False) -> None:
        """Cap source positions before anext so a limit never opens the next page."""
        index = examined = 0
        stream = self.iterator
        async with closing_stream(stream):
            while not self.end_index or index < self.end_index:
                if self.result_limit is not None and examined >= self.result_limit:
                    return
                # Buffered providers can return many rows without ever suspending.
                if index and index % _YIELD_INTERVAL == 0:
                    await asyncio.sleep(0)
                if self.stop_flag.is_set():
                    return
                try:
                    item = await anext(stream)
                except StopAsyncIteration:
                    return
                except Exception as error:
                    if propagate_stream_errors:
                        raise
                    await self._report_failure(error)
                    return

                if self.stop_flag.is_set():
                    return
                index += 1
                selected = index >= self.start_index
                if selected:
                    examined += 1
                try:
                    # Unwrap before skipping so provider-wide blocks are still observed.
                    item = unwrap_scrape_result(item)
                    if not selected:
                        continue
                    if not self.prepare_url and app_settings.processing_delay:
                        await asyncio.sleep(float(app_settings.processing_delay))
                        if self.stop_flag.is_set():
                            return
                    row = await self._prepare(item, index)
                except Exception as error:
                    if await self._report_failure(error, selected=selected):
                        return
                    continue
                if row is not None and not self.stop_flag.is_set():
                    self._enqueue(row, index)

    async def _report_failure(self, error: Exception, *, selected: bool = True) -> bool:
        """Report once and indicate whether further requests should stop."""
        kind = media_failure_kind(error)
        stop = stops_listing(error, kind)
        if not selected and not stop:
            return False
        if kind == "restricted":
            self.error_signal.emit(str(RestrictedMediaError()))
            return stop
        if kind == "network":
            message = self.tr("A network error prevented this item from loading. Check your connection and submit the URL again.")
        elif kind == "missing":
            message = self.tr("The item could not be found. Check that the URL is correct and the item is still available.")
        elif kind == "disabled":
            message = self.tr("This item is disabled or awaiting review and cannot be downloaded yet.")
        elif kind == "challenge":
            message = self.tr("The website's verification challenge could not be completed. Try again later or contact support with the error ID.")
        elif kind == "limited":
            message = self.tr("The website is limiting requests. Wait before trying again, or reduce request concurrency in Settings.")
        elif kind == "incomplete":
            message = self.tr("The website returned incomplete information. Try again later or contact support with the error ID.")
        elif kind in {"denied", "blocked"}:
            message = self.tr("The website denied access. Check your account or connection and try again later.")
        else:
            self.logger.warning("Could not prepare a video (%s)", type(error).__name__)
            message = self.tr("The item could not be loaded. Try again or contact support with the error ID.")

        report_id = await report_exception(
            error, operation="prepare scraped video", location="ProcessVideos.start_processing",
            context={"provider": self.listing_provider} if self.listing_provider else {},
            enabled=app_settings.enable_logging,
            include_traceback=app_settings.error_reporting_full_traceback, version=__version__,
        )
        self.error_signal.emit(message + "\n\n" + self.tr("Error ID: %s") % report_id)
        return stop
